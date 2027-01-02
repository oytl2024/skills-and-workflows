import time
import os
import math
from contextlib import nullcontext
from typing import Any
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from wqb.auth import load_credentials
from wqb.request_metrics import record_request
from wqb.simulation_request_policy import MAX_RETRY_SECONDS, retry_after_seconds
from wqb.runtime_control import CONTROL_ENV, check_submission_allowed, cooperative_sleep


BASE_URL = "https://api.worldquantbrain.com"
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Connection": "close",
}


def wqb_api_url(path: str) -> str:
    """Resolve only direct API-origin paths without echoing untrusted values."""
    # Progress URLs can come from a server Location header. Never send the
    # authenticated WQB session to another origin, even for a read.
    try:
        if any(ord(char) < 32 or ord(char) == 127 for char in path) or '\\' in path:
            raise ValueError()
        target = urlsplit(path)
        base = urlsplit(BASE_URL)
        if target.scheme or target.netloc:
            if (target.scheme != base.scheme or target.hostname != base.hostname
                    or target.port not in (None, 443) or target.username is not None
                    or target.password is not None):
                raise ValueError()
            return path
        else:
            if path.startswith('//'):
                raise ValueError()
            return f"{BASE_URL}/{path.lstrip('/')}"
    except ValueError:
        # Do not echo an untrusted URL that might contain credential material.
        raise ValueError("request must use the WQB API origin") from None


def usable_simulation_location(response) -> str:
    """Retain only a nonempty, API-origin progress link; do not echo dubious locations."""
    location = response.headers.get("Location")
    if not isinstance(location, str) or not location or location.strip() != location:
        return ""
    try:
        wqb_api_url(location)
    except ValueError:
        return ""
    return location


def simulation_response_unknown(response) -> bool:
    """An accepted status needs a usable Location; contradictory replies never authorize replay."""
    status = response.status_code
    if 200 <= status < 300:
        return not usable_simulation_location(response)
    return not 400 <= status < 500 or bool(response.headers.get("Location"))


class WQBClient:
    def __init__(
        self,
        timeout_seconds: int = 30,
        max_retries: int = 4,
        base_backoff_seconds: int = 3,
        session: requests.Session | None = None,
        metrics_run_dir: Path | None = None,
        before_read=None,
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0")
        if type(max_retries) is not int or max_retries < 0:
            raise ValueError("max_retries must be greater than or equal to 0")
        if not 0 <= base_backoff_seconds <= MAX_RETRY_SECONDS / max(1, max_retries):
            raise ValueError("base_backoff_seconds must be greater than or equal to 0")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.base_backoff_seconds = base_backoff_seconds
        self.session = session or requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self.before_simulation_reservation = None
        self.authenticated = False
        self.metrics_run_dir = metrics_run_dir
        if before_read is not None and not callable(before_read):
            raise ValueError('before_read must be callable')
        self.before_read = before_read

    def _dispatch(self, method: str, url: str, *, authentication: bool = False,
                  simulation_identities=None, **kwargs: Any):
        """Input: method/URL and request kwargs. Output: response. Measure one actual attempt without changing outcomes."""
        if method.upper() in ("GET", "OPTIONS") and self.before_read is not None:
            self.before_read()
        started = time.monotonic()
        response = None
        payload = kwargs.get("json")
        try:
            from wqb.owned_network_deadline import owned_request
            with owned_request(method, url, self.timeout_seconds, simulation_identities,
                               stream=kwargs.get('stream', False)) as receipt:
                if authentication:
                    response = self.session.post(url, **kwargs)
                else:
                    response = self.session.request(method, url, **kwargs)
                if receipt is not None and simulation_identities:
                    from wqb.research_group import record_payload_outcome
                    # Preserve accepted Location evidence before completion can race termination.
                    record_payload_outcome(Path(os.environ[CONTROL_ENV]), simulation_identities, response)
            return response
        finally:
            root = self.metrics_run_dir or os.environ.get(CONTROL_ENV)
            if root:
                try:
                    record_request(Path(root), {"method": method, "path": url,
                        "status": response.status_code if response is not None else 0,
                        "headers": response.headers if response is not None else {},
                        "duration_seconds": time.monotonic() - started,
                        "payload_count": len(payload) if isinstance(payload, list) else int(isinstance(payload, dict)),
                        "transport_error": response is None})
                except (OSError, ValueError, TypeError):
                    # Diagnostic failure must not turn an accepted POST into a retry.
                    pass

    def authenticate(self) -> None:
        """Input: env credentials. Output: authenticated session. Authenticate against WorldQuant Brain."""
        from wqb.research_group import account_cooldown_source, check_account_cooldown, record_account_429
        run = Path(os.environ[CONTROL_ENV]) if os.environ.get(CONTROL_ENV) else None
        shared_source = account_cooldown_source(run) if run else None
        if shared_source:
            check_submission_allowed()
            check_account_cooldown(shared_source)
        username, password = load_credentials()
        self.session.auth = (username, password)
        for attempt in range(self.max_retries + 1):
            if shared_source:
                check_submission_allowed()
                check_account_cooldown(shared_source)
            try:
                response = self._dispatch("POST", f"{BASE_URL}/authentication", authentication=True,
                                          timeout=self.timeout_seconds, allow_redirects=False)
            except requests.exceptions.RequestException:
                if attempt < self.max_retries:
                    cooperative_sleep(self.base_backoff_seconds * (attempt + 1))
                    continue
                raise
            if 300 <= response.status_code < 400:
                raise RuntimeError("authentication redirect refused")
            if shared_source and response.status_code == 429:
                from wqb.rate_limit_state import RateLimitRecoveryRequired, read_rate_limit_state
                record_account_429(run, response, 'authentication')
                error = RateLimitRecoveryRequired(shared_source, read_rate_limit_state(shared_source / 'rate_limit_state.json'))
                error.simulation_submit = False
                raise error
            retry_after = response.headers.get("Retry-After")
            if retry_after is not None and attempt < self.max_retries:
                cooperative_sleep(retry_after_seconds(retry_after))
                continue
            if response.status_code == 429 and attempt < self.max_retries:
                cooperative_sleep(self.base_backoff_seconds * (attempt + 1))
                continue
            if 500 <= response.status_code < 600 and attempt < self.max_retries:
                cooperative_sleep(self.base_backoff_seconds * (attempt + 1))
                continue
            break
        response.raise_for_status()
        self.authenticated = True

    def request(self, method: str, path: str, *, respect_retry_after: bool = True,
                max_attempts: int | None = None, request_timeout_seconds: float | None = None,
                **kwargs: Any) -> requests.Response:
        """Input: HTTP method/path. Output: response. Retry transient failures and respect platform pacing."""
        if (max_attempts is not None or request_timeout_seconds is not None) and method.upper() not in {'GET', 'OPTIONS'}:
            raise ValueError('per-request reductions apply only to reads')
        if max_attempts is not None and (type(max_attempts) is not int or not 1 <= max_attempts <= self.max_retries + 1):
            raise ValueError('read attempts must reduce the configured limit')
        timeout = self.timeout_seconds
        if request_timeout_seconds is not None:
            if (type(request_timeout_seconds) not in (int, float) or not math.isfinite(request_timeout_seconds)
                    or not 0 < request_timeout_seconds <= self.timeout_seconds):
                raise ValueError('read timeout must reduce the configured limit')
            timeout = request_timeout_seconds
        url = wqb_api_url(path)
        managed = bool(os.environ.get(CONTROL_ENV))
        # Simulation POST has no idempotency guarantee; let the durable driver own retries.
        simulation_submit = method.upper() == "POST" and urlsplit(url).path.rstrip('/').endswith('/simulations')
        if simulation_submit:
            from wqb.simulation_settings_contract import validate_present_request_settings
            payload = kwargs.get('json')
            rows = payload if isinstance(payload, list) else [payload]
            for row in rows:
                if isinstance(row, dict) and row.get('type') == 'REGULAR' and 'settings' in row:
                    validate_present_request_settings(row['settings'])
        # Keep every redirect inside the same owned request and retry budget.
        # A non-read request may never be automatically redirected.
        follow_redirects = method.upper() in {'GET', 'OPTIONS'} and kwargs.get('allow_redirects', True)
        kwargs["allow_redirects"] = False
        managed_submit = managed and simulation_submit
        from wqb.research_group import (account_cooldown_source, reserve_payloads,
            record_payload_outcome, record_account_429, check_account_cooldown,
            record_account_progress)
        run = Path(os.environ[CONTROL_ENV]) if managed else None
        shared_source = account_cooldown_source(run) if run else None
        if simulation_submit and self.before_simulation_reservation is not None and not shared_source:
            raise ValueError('guarded simulation requires grouped accounting')
        if shared_source:
            check_submission_allowed()
            check_account_cooldown(shared_source, submission=simulation_submit)
        if not self.authenticated:
            self.authenticate()
        retry_limit = 0 if method.upper() == "POST" else self.max_retries
        if max_attempts is not None:
            retry_limit = min(retry_limit, max_attempts - 1)
        for attempt in range(retry_limit + 1):
            from wqb.owned_network_deadline import owned_submission_gate
            gate = owned_submission_gate(Path(os.environ[CONTROL_ENV])) if managed_submit else nullcontext()
            with gate:
                if managed:
                    check_submission_allowed()
                if shared_source:
                    check_account_cooldown(shared_source, submission=simulation_submit)
                identities = []
                prior_rate = {}
                if shared_source:
                    from wqb.rate_limit_state import read_rate_limit_state
                    prior_rate = read_rate_limit_state(shared_source / 'rate_limit_state.json')
                if managed_submit:
                    from wqb.original_batch_recovery import validate_original_payloads
                    validate_original_payloads(kwargs.get('json'))
                    from wqb.runtime_control import read_runtime_control
                    from wqb.rate_limit_state import check_source_retry_authorization
                    source = read_runtime_control(os.environ[CONTROL_ENV]).get("recovery_rate_limit_source", "")
                    if source:
                        check_source_retry_authorization(Path(source))
                    if shared_source:
                        if self.before_simulation_reservation is not None:
                            self.before_simulation_reservation(run, kwargs.get('json'))
                        identities = reserve_payloads(run, kwargs.get('json'))
                        try:
                            check_submission_allowed(len(identities))
                        except Exception:
                            # No dispatch entered: keep evidence, but do not strand a daily-budget wait.
                            record_payload_outcome(run, identities, None)
                            raise
                try:
                    response = self._dispatch(method, url, simulation_identities=identities,
                                              timeout=timeout, **kwargs)
                except requests.exceptions.RequestException:
                    if simulation_submit:
                        raise RuntimeError("simulation submission outcome unknown; reconcile before retry") from None
                    if attempt < retry_limit:
                        cooperative_sleep(self.base_backoff_seconds * (attempt + 1))
                        continue
                    raise
                if shared_source and response.status_code == 429:
                    record_account_429(run, response, method)
                if identities:
                    record_payload_outcome(run, identities, response)
                    if 200 <= response.status_code < 300 and usable_simulation_location(response):
                        record_account_progress(run, prior_rate, 'group_simulation_submission_accepted')
            if simulation_submit:
                if simulation_response_unknown(response):
                    raise RuntimeError("simulation submission outcome unknown; reconcile before retry")
                return response
            if shared_source and response.status_code == 429:
                # Surface the real response once; driver owns GET recovery and its finite lease.
                from wqb.rate_limit_state import RateLimitRecoveryRequired, read_rate_limit_state
                error = RateLimitRecoveryRequired(shared_source, read_rate_limit_state(shared_source / 'rate_limit_state.json'))
                error.simulation_submit = False
                raise error
            retry_after = response.headers.get("Retry-After")
            if follow_redirects and response.status_code in (301, 302, 303, 307, 308):
                if method.upper() == 'OPTIONS' and response.status_code not in (307, 308):
                    raise RuntimeError("WQB redirect may change the OPTIONS method")
                location = usable_simulation_location(response)
                if not location:
                    raise ValueError("redirect must use the WQB API origin")
                redirected = wqb_api_url(urljoin(url, location))
                if retry_after is not None and not respect_retry_after:
                    # The simulation poller owns pacing when it explicitly opts out.
                    return response
                if attempt >= retry_limit:
                    raise RuntimeError("WQB redirect exceeds request attempt budget")
                if retry_after is not None:
                    cooperative_sleep(retry_after_seconds(retry_after))
                close = getattr(response, 'close', None)
                if callable(close):
                    close()
                url = redirected
                kwargs.pop('params', None)
                continue
            if respect_retry_after and retry_after is not None and attempt < retry_limit:
                cooperative_sleep(retry_after_seconds(retry_after))
                continue
            if response.status_code == 401 and attempt < retry_limit:
                self.authenticated = False
                self.authenticate()
                continue
            if respect_retry_after and response.status_code == 429 and attempt < retry_limit:
                cooperative_sleep(self.base_backoff_seconds * (attempt + 1))
                continue
            if 500 <= response.status_code < 600 and attempt < retry_limit:
                cooperative_sleep(self.base_backoff_seconds * (attempt + 1))
                continue
            return response
        return response

    def get_json(self, path: str) -> Any:
        """Input: API path. Output: parsed JSON. Fetch JSON with retry handling."""
        from wqb.research_group import account_cooldown_source, record_account_progress
        from wqb.rate_limit_state import read_rate_limit_state
        run = Path(os.environ[CONTROL_ENV]) if os.environ.get(CONTROL_ENV) else None
        source = account_cooldown_source(run) if run else None
        prior = read_rate_limit_state(source / 'rate_limit_state.json') if source else {}
        response = self.request("GET", path)
        response.raise_for_status()
        data = response.json()
        if source and 200 <= response.status_code < 300 and not response.headers.get('Retry-After'):
            record_account_progress(run, prior, 'group_get_json_progress')
        return data

    def post_json(self, path: str, payload: Any) -> requests.Response:
        """Input: API path and JSON payload. Output: response. POST JSON with retry handling."""
        response = self.request("POST", path, json=payload)
        response.raise_for_status()
        return response

    def options_json(self, path: str) -> Any:
        """Input: API path. Output: parsed OPTIONS JSON. Read API metadata for allowed filters."""
        response = self.request("OPTIONS", path)
        response.raise_for_status()
        return response.json()
