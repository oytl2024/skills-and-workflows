import unittest
from unittest.mock import patch

from wqb.client import WQBClient
from wqb.simulator import (
    SimulationPollTimeout,
    extract_alpha_id,
    extract_alpha_ids,
    poll_simulation,
    resolve_multisimulation_alpha_ids,
    submit_multisimulation,
    submit_simulation,
)


class FakeResponse:
    def __init__(self, headers=None, payload=None):
        self.headers = headers or {}
        self.payload = payload or {}
        self.raise_for_status_called = False

    def raise_for_status(self):
        self.raise_for_status_called = True

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.posted = []
        self.requested = []

    def post_json(self, path, payload):
        self.posted.append((path, payload))
        return self.responses.pop(0)

    def request(self, method, path):
        self.requested.append((method, path))
        return self.responses.pop(0)


class FakeClientSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.requests = []

    def request(self, method, url, **kwargs):
        self.requests.append((method, url, kwargs))
        return self.responses.pop(0)


class FakeClientResponse(FakeResponse):
    def __init__(self, headers=None, payload=None, status_code=200):
        super().__init__(headers=headers, payload=payload)
        self.status_code = status_code


class SimulatorTests(unittest.TestCase):
    def test_platform_fail_status_is_not_a_success_or_pending_result(self):
        from wqb.simulator import SimulationResultError
        payload = {'id':'fixture-existing-simulation', 'type':'REGULAR', 'status':'FAIL'}
        self.assertEqual(poll_simulation(FakeClient([FakeResponse(payload=payload)]), '/p'), payload)
        with self.assertRaisesRegex(SimulationResultError, 'simulation failed'):
            extract_alpha_id(payload)
        with self.assertRaisesRegex(SimulationResultError, 'simulation failed'):
            extract_alpha_id(dict(payload, alpha='not-success'))

    def test_date_and_accepted_are_paced(self):
        client = FakeClient([FakeResponse({"Retry-After": "Thu, 01 Jan 1970 00:00:03 GMT"}),
                             FakeClientResponse(status_code=202), FakeResponse(payload={"alpha": "A"})])
        with patch("wqb.simulation_request_policy.time.time", return_value=0), patch(
                "wqb.simulator.cooperative_sleep") as sleep:
            self.assertEqual(poll_simulation(client, "/p"), {"alpha": "A"})
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [3, 2])

    def test_batch_count_and_child_identity(self):
        with self.assertRaises(RuntimeError):
            resolve_multisimulation_alpha_ids(None, {"alpha": ["A"]}, expected_count=2)
        client = FakeClient([FakeResponse(payload={"id": "other", "alpha": "B"})])
        with self.assertRaises(RuntimeError):
            resolve_multisimulation_alpha_ids(client, {"children": ["sim1"]})

    def test_pending_child_and_duplicate_simulation_are_not_terminal_results(self):
        with self.assertRaises(SimulationPollTimeout):
            poll_simulation(FakeClient([FakeResponse(payload={"status": "IN_PROGRESS"})]),
                            "/p", max_retry_after_polls=0)
        with self.assertRaises(RuntimeError):
            extract_alpha_ids({"children": [{"id": "same", "alpha": "A"}, {"id": "same", "alpha": "B"}]})

    def test_pending_without_header_and_terminal_failure(self):
        client = FakeClient([FakeResponse(payload={"status": "RUNNING"}),
                             FakeResponse(payload={"progress": 0.5}),
                             FakeResponse(payload={"status": "ERROR"})])
        with patch("wqb.simulator.cooperative_sleep") as sleep:
            self.assertEqual(poll_simulation(client, "/p"), {"status": "ERROR"})
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2])

    def test_invalid_pacing_preserves_pending_identity(self):
        for hint in ("", "nan", "inf", "-2", "bad", "1e99", "Tue, 01 Jan 2080 00:00:00 GMT"):
            with self.subTest(hint=hint), patch("wqb.simulator.cooperative_sleep") as sleep:
                with self.assertRaises(SimulationPollTimeout) as caught:
                    poll_simulation(FakeClient([FakeResponse({"Retry-After": hint})]), "/p")
                self.assertEqual(caught.exception.progress_url, "/p")
                sleep.assert_not_called()

    def test_mixed_children_keep_positions(self):
        data = {"children": [{"alpha": "A"}, {"id": "sim2"}, "sim3"]}
        client = FakeClient([FakeResponse(payload={"alpha": "B"}), FakeResponse(payload={"alpha": "C"})])
        with self.assertRaises(RuntimeError):
            extract_alpha_ids(data)
        self.assertEqual(resolve_multisimulation_alpha_ids(client, data), ["A", "B", "C"])
        self.assertEqual(client.requested, [("GET", "/simulations/sim2"), ("GET", "/simulations/sim3")])

    def test_partial_or_conflicting_results_never_compact(self):
        for data in ({"children": [{"alpha": "A"}, {}]}, {"alpha": ["A", None]},
                     {"alpha": ["A"], "children": [{"alpha": "B"}]}):
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                resolve_multisimulation_alpha_ids(FakeClient(), data)

    def test_zero_retry_after_is_paced_not_busy_looped(self):
        client = FakeClient([FakeResponse(headers={"Retry-After": "0"}), FakeResponse(payload={"alpha": "a"})])
        with patch("wqb.simulator.cooperative_sleep") as sleep:
            self.assertEqual(poll_simulation(client, "/simulations/a"), {"alpha": "a"})
        sleep.assert_called_once_with(1.0)

    def test_submit_simulation_returns_location_header(self):
        client = FakeClient([FakeResponse(headers={"Location": "/simulations/abc"})])

        location = submit_simulation(client, {"regular": "rank(close)"})

        self.assertEqual(location, "/simulations/abc")
        self.assertEqual(client.posted, [("/simulations", {"regular": "rank(close)"})])

    def test_submit_simulation_rejects_missing_location(self):
        client = FakeClient([FakeResponse()])

        with self.assertRaisesRegex(RuntimeError, "missing Location"):
            submit_simulation(client, {})

    def test_submit_multisimulation_posts_payload_list(self):
        client = FakeClient([FakeResponse(headers={"Location": "/simulations/multi1"})])

        location = submit_multisimulation(client, [{"regular": "a"}, {"regular": "b"}])

        self.assertEqual(location, "/simulations/multi1")
        self.assertEqual(client.posted, [("/simulations", [{"regular": "a"}, {"regular": "b"}])])

    def test_submit_multisimulation_rejects_empty_payloads(self):
        client = FakeClient([])

        with self.assertRaisesRegex(ValueError, "at least one"):
            submit_multisimulation(client, [])

    def test_poll_simulation_waits_for_retry_after_then_returns_json(self):
        client = FakeClient(
            [
                FakeResponse(headers={"Retry-After": "1"}),
                FakeResponse(payload={"alpha": "alpha123"}),
            ]
        )

        with patch("wqb.simulator.time.sleep") as sleep_mock:
            progress = poll_simulation(client, "/simulations/abc")

        self.assertEqual(progress, {"alpha": "alpha123"})
        self.assertEqual(client.requested, [("GET", "/simulations/abc"), ("GET", "/simulations/abc")])
        sleep_mock.assert_called_once_with(1.0)

    def test_poll_simulation_stops_after_retry_after_poll_limit(self):
        client = FakeClient(
            [
                FakeResponse(headers={"Retry-After": "1"}),
                FakeResponse(headers={"Retry-After": "1"}),
                FakeResponse(headers={"Retry-After": "1"}),
            ]
        )

        with patch("wqb.simulator.time.sleep") as sleep_mock:
            with self.assertRaisesRegex(SimulationPollTimeout, "exceeded Retry-After limit"):
                poll_simulation(
                    client,
                    "/simulations/stuck",
                    max_retry_after_polls=2,
                    max_retry_after_wait_seconds=60,
                )

        self.assertEqual(
            client.requested,
            [
                ("GET", "/simulations/stuck"),
                ("GET", "/simulations/stuck"),
                ("GET", "/simulations/stuck"),
            ],
        )
        self.assertEqual(sleep_mock.call_count, 2)

    def test_poll_simulation_stops_before_sleep_when_wait_budget_exceeded(self):
        client = FakeClient([FakeResponse(headers={"Retry-After": "11"})])

        with patch("wqb.simulator.time.sleep") as sleep_mock:
            with self.assertRaisesRegex(SimulationPollTimeout, "wait_seconds=11.0"):
                poll_simulation(
                    client,
                    "/simulations/slow",
                    max_retry_after_polls=10,
                    max_retry_after_wait_seconds=10,
                )

        sleep_mock.assert_not_called()

    def test_poll_simulation_prevents_client_layer_retry_after_sleep(self):
        session = FakeClientSession([FakeClientResponse(headers={"Retry-After": "3"}, status_code=429)])
        client = WQBClient(max_retries=4, session=session)
        client.authenticated = True

        with patch("wqb.client.time.sleep") as client_sleep:
            with patch("wqb.simulator.time.sleep") as poll_sleep:
                with self.assertRaisesRegex(SimulationPollTimeout, "polls=1"):
                    poll_simulation(
                        client,
                        "/simulations/stuck",
                        max_retry_after_polls=0,
                        max_retry_after_wait_seconds=60,
                    )

        self.assertEqual(len(session.requests), 1)
        client_sleep.assert_not_called()
        poll_sleep.assert_not_called()

    def test_extract_alpha_id_accepts_string(self):
        self.assertEqual(extract_alpha_id({"alpha": "alpha123"}), "alpha123")

    def test_extract_alpha_id_accepts_dict(self):
        self.assertEqual(extract_alpha_id({"alpha": {"id": "alpha123"}}), "alpha123")

    def test_extract_alpha_id_rejects_missing_alpha(self):
        with self.assertRaisesRegex(RuntimeError, "missing alpha id"):
            extract_alpha_id({"status": "COMPLETE"})

    def test_extract_alpha_ids_accepts_alpha_list_and_children(self):
        self.assertEqual(extract_alpha_ids({"alpha": ["a1", {"id": "a2"}]}), ["a1", "a2"])
        self.assertEqual(extract_alpha_ids({"children": [{"alpha": "a3"}, {"alpha": {"id": "a4"}}]}), ["a3", "a4"])

    def test_extract_alpha_ids_rejects_missing_ids(self):
        with self.assertRaisesRegex(RuntimeError, "missing alpha ids"):
            extract_alpha_ids({"status": "COMPLETE"})

    def test_resolve_multisimulation_alpha_ids_polls_child_simulations(self):
        client = FakeClient(
            [
                FakeResponse(payload={"alpha": "alpha1"}),
                FakeResponse(payload={"alpha": {"id": "alpha2"}}),
            ]
        )

        alpha_ids = resolve_multisimulation_alpha_ids(client, {"children": ["child1", "child2"]})

        self.assertEqual(alpha_ids, ["alpha1", "alpha2"])
        self.assertEqual(client.requested, [("GET", "/simulations/child1"), ("GET", "/simulations/child2")])


if __name__ == "__main__":
    unittest.main()
