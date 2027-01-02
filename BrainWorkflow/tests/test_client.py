import unittest
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import requests

from wqb.client import BASE_URL, WQBClient
from wqb.runtime_control import CONTROL_ENV, RuntimePaused, read_runtime_control, request_runtime_state, update_runtime_status


class MeasurementWindowClientModeTests(unittest.TestCase):
    def test_read_rejects_unsafe_delays(self):
        for hint in ("NaN", "inf", "bad", "-1", "999999"):
            session = FakeSession([FakeResponse(429, {"Retry-After": hint}), FakeResponse()])
            client = WQBClient(session=session)
            client.authenticated = True
            with self.subTest(hint=hint), patch("wqb.client.cooperative_sleep") as sleep:
                with self.assertRaises(requests.exceptions.InvalidHeader):
                    client.request("GET", "/p")
                sleep.assert_not_called()

    def test_known_invalid_settings_block_entire_batch_before_auth_or_dispatch(self):
        client = WQBClient(session=FakeSession())
        good = dict(type='REGULAR', regular='rank(x)', settings=dict(
            region='USA', visualization=False, simulationMode='FULL'))
        bad = dict(good, settings=good['settings'] | {'maxTrade': True})
        with patch.object(client, 'authenticate') as auth:
            with self.assertRaisesRegex(ValueError, 'maxTrade'):
                client.post_json('/simulations', [good, bad])
            self.assertEqual(client.session.requests, [])
            auth.assert_not_called()

    def test_post_redirect_and_query_never_replay(self):
        for code in (307, 503):
            session = FakeSession([FakeResponse(code, {"Retry-After": "1"}), FakeResponse()])
            client = WQBClient(session=session)
            client.authenticated = True
            with patch("wqb.client.cooperative_sleep"), self.assertRaisesRegex(RuntimeError, "outcome unknown"):
                client.post_json("/simulations/?x=1", {})
            self.assertEqual(len(session.requests), 1)
            self.assertFalse(session.requests[0][2]["allow_redirects"])

    def test_ambiguous_submission_location_is_not_retryable_rejection(self):
        for status, headers in ((201, {}), (201, {'Location': 'https://other.example/simulations/one'}),
                                (429, {'Location': '/simulations/one'})):
            session = FakeSession([FakeResponse(status, headers), FakeResponse(201)])
            client = WQBClient(session=session)
            client.authenticated = True
            with self.subTest(status=status, headers=headers), self.assertRaisesRegex(RuntimeError, 'outcome unknown'):
                client.post_json('/simulations', {})
            self.assertEqual(len(session.requests), 1)

    def test_only_matching_frozen_catalog_or_live_tree_requests_window_evidence(self):
        from wqb.cli import build_client

        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / 'mission'
            run.mkdir()
            base = dict(request_timeout_seconds=30, max_retries=2, base_backoff_seconds=1)
            for policy, admission, expected in (({}, None, False),
                    ({'preplanned_tree_version': 1}, None, False),
                    ({'preplanned_tree_version': 1}, 'knowledge_catalog_v1', True),
                    ({'live_mcp_version': 1}, None, False),
                    ({'preplanned_tree_version': 1, 'live_mcp_version': True}, None, False),
                    ({'preplanned_tree_version': 1, 'live_mcp_version': 1}, None, True)):
                snapshot = dict(research_policy=policy)
                if admission:
                    snapshot['resource_admission_policy'] = admission
                (run / 'run_manifest.json').write_text(json.dumps(dict(
                    run_id=run.name, start_snapshot=snapshot)), encoding='utf-8')
                client = build_client({**base, 'active_workflow_run_dir': str(run)})
                self.assertIs(getattr(client, 'measurement_window_required', False), expected)
            self.assertFalse(getattr(build_client(base), 'measurement_window_required', False))


class FakeResponse:
    def __init__(self, status_code: int = 200, headers: dict | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}

    def raise_for_status(self):
        return None


class FakeSession:
    def __init__(self, results: list | None = None) -> None:
        self.results = list(results or [FakeResponse()])
        self.auth = None
        self.headers = {}
        self.posts = []
        self.requests = []

    def post(self, url: str, **kwargs):
        self.posts.append((url, kwargs))
        return FakeResponse(status_code=201)

    def request(self, method: str, url: str, **kwargs):
        self.requests.append((method, url, kwargs))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class AuthenticatingClient(WQBClient):
    def __init__(self) -> None:
        super().__init__(session=FakeSession())
        self.authenticate_calls = 0

    def authenticate(self) -> None:
        self.authenticate_calls += 1
        self.authenticated = True


class WQBClientRequestTest(unittest.TestCase):
    def test_start_rate_limit_still_surfaces_without_replay(self):
        session = FakeSession([FakeResponse(429, {'Retry-After': '1'}), FakeResponse()])
        seen = []
        client = WQBClient(session=session, max_retries=0, before_read=lambda: seen.append(1))
        client.authenticated = True
        response = client.request('GET', '/data-fields')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(seen, [1])
        self.assertEqual(len(session.requests), 1)

    def test_start_read_gate_wraps_physical_reads_not_posts(self):
        session = FakeSession([FakeResponse(), FakeResponse(), FakeResponse(201, {'Location': '/simulations/one'})])
        seen = []
        client = WQBClient(session=session, max_retries=0, before_read=lambda: seen.append(len(session.requests)))
        client.authenticated = True
        client.request('GET', '/operators')
        client.request('OPTIONS', '/simulations')
        client.request('POST', '/simulations', json={})
        self.assertEqual(seen, [0, 1])
        self.assertEqual(len(session.requests), 3)

    def test_expired_rate_retry_is_rechecked_after_authentication_before_post(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run"
            source = Path(directory) / "source"
            source.mkdir()
            (source / "rate_limit_state.json").write_text(json.dumps({"status": "cooldown",
                "consecutive_429_count": 3, "retry_at": "2000-01-01T00:00:00+00:00"}))
            request_runtime_state(run, "running", enable_live_api=True)
            update_runtime_status(run, recovery_rate_limit_source=str(source))
            client = AuthenticatingClient()
            with patch.dict(os.environ, {CONTROL_ENV: str(run)}):
                with self.assertRaises(RuntimePaused):
                    client.post_json("/simulations", [{}])
            self.assertEqual(client.authenticate_calls, 1)
            self.assertEqual(client.session.requests, [])

    def test_standalone_simulation_post_never_retries_unknown_outcome(self):
        session = FakeSession([requests.exceptions.Timeout("response lost"), FakeResponse(status_code=201)])
        client = WQBClient(session=session, max_retries=1, base_backoff_seconds=0)
        client.authenticated = True
        with patch.dict(os.environ):
            os.environ.pop(CONTROL_ENV, None)
            with self.assertRaisesRegex(RuntimeError, "outcome unknown"):
                client.request("POST", "/simulations", json={})

        self.assertEqual(len(session.requests), 1)

    def test_managed_pause_ack_waits_for_actual_simulation_post(self):
        entered = threading.Event()
        release = threading.Event()
        pause_done = threading.Event()

        class BlockingSession(FakeSession):
            def request(self, method, url, **kwargs):
                self.requests.append((method, url, kwargs))
                entered.set()
                if not release.wait(3):
                    raise AssertionError("test POST was not released")
                return FakeResponse(status_code=201, headers={"Location": "/simulations/one"})

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            request_runtime_state(run, "running", enable_live_api=True)
            session = BlockingSession()
            client = WQBClient(session=session)
            client.authenticated = True
            with patch.dict(os.environ, {CONTROL_ENV: str(run)}):
                worker = threading.Thread(target=lambda: client.request("POST", "/simulations", json={}))
                worker.start()
                try:
                    self.assertTrue(entered.wait(2))
                    pause = threading.Thread(target=lambda: (request_runtime_state(run, "paused"), pause_done.set()))
                    pause.start()
                    deadline = time.monotonic() + 2
                    while read_runtime_control(run).get("desired_state") != "paused" and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(read_runtime_control(run)["desired_state"], "paused")
                    self.assertFalse(pause_done.is_set())
                finally:
                    release.set()
                    worker.join(timeout=3)
                    pause.join(timeout=3)
                self.assertTrue(pause_done.is_set())
                with self.assertRaises(RuntimePaused):
                    client.request("POST", "/simulations", json={})
                self.assertEqual(len(session.requests), 1)

    def test_constructor_rejects_negative_max_retries(self):
        with self.assertRaises(ValueError):
            WQBClient(max_retries=-1)

    def test_constructor_rejects_non_positive_timeout(self):
        with self.assertRaises(ValueError):
            WQBClient(timeout_seconds=0)

    def test_constructor_rejects_negative_base_backoff(self):
        with self.assertRaises(ValueError):
            WQBClient(base_backoff_seconds=-1)

    def test_constructor_sets_proxy_compatible_headers(self):
        fake_session = FakeSession()

        WQBClient(session=fake_session)

        self.assertEqual("Mozilla/5.0", fake_session.headers["User-Agent"])
        self.assertEqual("close", fake_session.headers["Connection"])

    def test_request_adds_slash_for_relative_path_without_leading_slash(self):
        fake_session = FakeSession()
        client = WQBClient(session=fake_session)
        client.authenticated = True

        client.request("GET", "users/self")

        self.assertEqual(f"{BASE_URL}/users/self", fake_session.requests[0][1])

    def test_request_keeps_relative_path_with_leading_slash(self):
        fake_session = FakeSession()
        client = WQBClient(session=fake_session)
        client.authenticated = True

        client.request("GET", "/users/self")

        self.assertEqual(f"{BASE_URL}/users/self", fake_session.requests[0][1])

    def test_request_keeps_absolute_url(self):
        fake_session = FakeSession()
        client = WQBClient(session=fake_session)
        client.authenticated = True
        url = f"{BASE_URL}/users/self"

        client.request("GET", url)

        self.assertEqual(url, fake_session.requests[0][1])

    def test_rejects_off_origin_before_authentication_or_dispatch(self):
        for url in ('https://example.com/simulations/one',
                    'http://api.worldquantbrain.com/simulations/one',
                    'https://api.worldquantbrain.com.evil.test/operators',
                    'https://user:pass@api.worldquantbrain.com/operators',
                    'https://api.worldquantbrain.com:444/operators',
                    '//example.com/operators'):
            with self.subTest(url=url):
                client = AuthenticatingClient()
                with self.assertRaisesRegex(ValueError, 'WQB API origin'):
                    client.request('GET', url)
                self.assertEqual(client.authenticate_calls, 0)
                self.assertEqual(client.session.requests, [])

    def test_read_redirect_counts_each_attempt_and_rechecks_origin(self):
        session = FakeSession([FakeResponse(302, {'Location': '/users/self'}), FakeResponse(200)])
        client = WQBClient(session=session, max_retries=1)
        client.authenticated = True
        result = client.request('GET', '/users')
        self.assertEqual(result.status_code, 200)
        self.assertEqual([url for _, url, _ in session.requests],
                         [f'{BASE_URL}/users', f'{BASE_URL}/users/self'])
        self.assertTrue(all(kw.get('allow_redirects') is False for _, _, kw in session.requests))

        for location in ('https://other.example/users/self', '//other.example/users/self'):
            session = FakeSession([FakeResponse(302, {'Location': location}), FakeResponse(200)])
            client = WQBClient(session=session)
            client.authenticated = True
            with self.subTest(location=location), self.assertRaisesRegex(ValueError, 'WQB API origin'):
                client.request('GET', '/users')
            self.assertEqual(len(session.requests), 1)

        session = FakeSession([FakeResponse(302, {'Location': '/users/self'}), FakeResponse(200)])
        client = WQBClient(session=session)
        client.authenticated = True
        with self.assertRaisesRegex(RuntimeError, 'redirect.*attempt'):
            client.request('GET', '/users', max_attempts=1)
        self.assertEqual(len(session.requests), 1)

    def test_options_redirect_preserves_method_or_stops(self):
        for status in (302, 307):
            session = FakeSession([FakeResponse(status, {'Location': '/simulations/'}), FakeResponse(200)])
            client = WQBClient(session=session, max_retries=1)
            client.authenticated = True
            if status == 302:
                with self.assertRaisesRegex(RuntimeError, 'OPTIONS method'):
                    client.request('OPTIONS', '/simulations')
                self.assertEqual(len(session.requests), 1)
            else:
                self.assertEqual(client.request('OPTIONS', '/simulations').status_code, 200)
                self.assertEqual([method for method, _, _ in session.requests], ['OPTIONS', 'OPTIONS'])

    def test_authentication_redirect_not_followed_or_accepted(self):
        class RedirectSession(FakeSession):
            def post(self, url, **kwargs):
                self.posts.append((url, kwargs))
                return FakeResponse(307, {'Location': 'https://other.example/authentication'})
        session = RedirectSession()
        client = WQBClient(session=session)
        with patch('wqb.client.load_credentials', return_value=('synthetic', 'synthetic')):
            with self.assertRaisesRegex(RuntimeError, 'authentication.*redirect'):
                client.authenticate()
        self.assertFalse(client.authenticated)
        self.assertEqual(len(session.posts), 1)
        self.assertFalse(session.posts[0][1]['allow_redirects'])

    def test_retry_after_sleeps_before_final_attempt_only(self):
        fake_session = FakeSession(
            [
                FakeResponse(status_code=429, headers={"Retry-After": "2"}),
                FakeResponse(status_code=429, headers={"Retry-After": "2"}),
            ]
        )
        client = WQBClient(max_retries=1, session=fake_session)
        client.authenticated = True

        with patch("wqb.client.time.sleep") as sleep_mock:
            response = client.request("GET", "users/self")

        self.assertEqual(429, response.status_code)
        self.assertEqual(2, len(fake_session.requests))
        sleep_mock.assert_called_once_with(2.0)

    def test_429_retries_with_backoff(self):
        fake_session = FakeSession([FakeResponse(status_code=429), FakeResponse(status_code=200)])
        client = WQBClient(max_retries=1, base_backoff_seconds=3, session=fake_session)
        client.authenticated = True

        with patch("wqb.client.time.sleep") as sleep_mock:
            response = client.request("GET", "users/self")

        self.assertEqual(200, response.status_code)
        self.assertEqual(2, len(fake_session.requests))
        sleep_mock.assert_called_once_with(3)

    def test_5xx_retries_with_backoff(self):
        fake_session = FakeSession([FakeResponse(status_code=503), FakeResponse(status_code=200)])
        client = WQBClient(max_retries=1, base_backoff_seconds=4, session=fake_session)
        client.authenticated = True

        with patch("wqb.client.time.sleep") as sleep_mock:
            response = client.request("GET", "users/self")

        self.assertEqual(200, response.status_code)
        self.assertEqual(2, len(fake_session.requests))
        sleep_mock.assert_called_once_with(4)

    def test_401_reauthenticates_and_retries(self):
        client = AuthenticatingClient()
        client.session.results = [FakeResponse(status_code=401), FakeResponse(status_code=200)]
        client.max_retries = 1
        client.authenticated = True

        response = client.request("GET", "users/self")

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, client.authenticate_calls)
        self.assertEqual(2, len(client.session.requests))

    def test_timeout_exception_retries_and_succeeds(self):
        fake_session = FakeSession([requests.exceptions.Timeout("slow"), FakeResponse(status_code=200)])
        client = WQBClient(max_retries=1, base_backoff_seconds=5, session=fake_session)
        client.authenticated = True

        with patch("wqb.client.time.sleep") as sleep_mock:
            response = client.request("GET", "users/self")

        self.assertEqual(200, response.status_code)
        self.assertEqual(2, len(fake_session.requests))
        sleep_mock.assert_called_once_with(5)

    def test_final_transient_exception_is_reraised(self):
        fake_session = FakeSession(
            [
                requests.exceptions.Timeout("first"),
                requests.exceptions.Timeout("final"),
            ]
        )
        client = WQBClient(max_retries=1, base_backoff_seconds=5, session=fake_session)
        client.authenticated = True

        with patch("wqb.client.time.sleep") as sleep_mock:
            with self.assertRaises(requests.exceptions.Timeout):
                client.request("GET", "users/self")

        self.assertEqual(2, len(fake_session.requests))
        sleep_mock.assert_called_once_with(5)

    def test_authenticate_retries_transient_exception(self):
        class LoginSession(FakeSession):
            def __init__(self):
                super().__init__()
                self.post_results = [requests.exceptions.ConnectionError("reset"), FakeResponse(status_code=201)]

            def post(self, url: str, **kwargs):
                self.posts.append((url, kwargs))
                result = self.post_results.pop(0)
                if isinstance(result, Exception):
                    raise result
                return result

        fake_session = LoginSession()
        client = WQBClient(max_retries=1, base_backoff_seconds=2, session=fake_session)

        with patch("wqb.client.load_credentials", return_value=("user", "pass")):
            with patch("wqb.client.time.sleep") as sleep_mock:
                client.authenticate()

        self.assertTrue(client.authenticated)
        self.assertEqual(2, len(fake_session.posts))
        sleep_mock.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
