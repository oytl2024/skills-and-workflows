import math
import time
import re
import os
from pathlib import Path
from typing import Any

import requests

from wqb.runtime_control import CONTROL_ENV, check_submission_allowed, cooperative_sleep
from wqb.simulation_request_policy import next_poll_delay, retry_after_seconds


MAX_SIMULATION_POLL_RETRY_AFTER_POLLS = 120
MAX_SIMULATION_POLL_RETRY_AFTER_WAIT_SECONDS = 900.0
PENDING = {"PENDING", "RUNNING", "QUEUED", "IN_PROGRESS", "INPROGRESS", "PROCESSING",
           "SUBMITTED", "WAITING", "STARTED", "SIMULATING"}
FAILED = {"ERROR", "FAIL", "FAILED", "FAILURE", "CANCELLED", "CANCELED", "ABORTED"}


class SimulationResultError(RuntimeError):
    """Terminal failure or inconsistent result; never permission to resubmit."""


def _check_simulation_budget(count: int) -> None:
    """Input: payload count int. Output: None; grouped accounting occurs inside the actual client POST fence."""
    from wqb.research_group import group_for_run
    run = os.environ.get(CONTROL_ENV)
    grouped = run and group_for_run(Path(run)) is not None
    check_submission_allowed(0 if grouped else count)


class SimulationPollTimeout(requests.exceptions.Timeout):
    """Input: poll metadata. Output: recoverable timeout exception. Signal bounded simulation polling expiry."""

    def __init__(
        self,
        message: str,
        *,
        progress_url: str = "",
        retry_after_polls: int | None = None,
        wait_seconds: float | None = None,
        max_polls: int | None = None,
        max_wait_seconds: float | None = None,
        response=None,
    ) -> None:
        super().__init__(message, response=response)
        self.simulation_poll_timeout = True
        self.progress_url = progress_url
        self.retry_after_polls = retry_after_polls
        self.wait_seconds = wait_seconds
        self.max_polls = max_polls
        self.max_wait_seconds = max_wait_seconds


def submit_simulation(client, payload: dict[str, Any]) -> str:
    """Input: WQB client and simulation payload. Output: progress URL. Submit one simulation."""
    from wqb.original_batch_recovery import validate_original_payloads
    validate_original_payloads(payload)
    _check_simulation_budget(1)
    response = client.post_json("/simulations", payload)
    location = response.headers.get("Location")
    if not location:
        raise RuntimeError("simulation response missing Location header")
    return location


def submit_multisimulation(client, payloads: list[dict[str, Any]]) -> str:
    """Input: WQB client and payload list. Output: progress URL. Submit a multisimulation batch."""
    if not payloads:
        raise ValueError("multisimulation requires at least one payload")
    from wqb.original_batch_recovery import validate_original_payloads
    validate_original_payloads(payloads)
    _check_simulation_budget(len(payloads))
    response = client.post_json("/simulations", payloads)
    location = response.headers.get("Location")
    if not location:
        raise RuntimeError("multisimulation response missing Location header")
    return location


def _pending(data: dict) -> bool:
    """Input: progress dict. Output: bool indicating known unfinished work."""
    status = str(data.get("status", "")).strip().upper().replace("-", "_").replace(" ", "_")
    if status in FAILED or status in {"COMPLETE", "COMPLETED", "DONE", "SUCCESS", "WARNING"}:
        return False
    if status in PENDING:
        return True
    try:
        return 0 <= float(data.get("progress")) < 1
    except (TypeError, ValueError, OverflowError):
        return False


def _request_progress(client, progress_url: str):
    """Input: WQB-compatible client and URL. Output: response. Request progress without client Retry-After sleep."""
    try:
        return client.request("GET", progress_url, respect_retry_after=False)
    except TypeError as err:
        if "respect_retry_after" not in str(err):
            raise
        return client.request("GET", progress_url)


def poll_simulation(
    client,
    progress_url: str,
    max_retry_after_polls: int = MAX_SIMULATION_POLL_RETRY_AFTER_POLLS,
    max_retry_after_wait_seconds: float = MAX_SIMULATION_POLL_RETRY_AFTER_WAIT_SECONDS,
) -> dict[str, Any]:
    """Input: WQB client, progress URL, bounds. Output: final progress JSON. Poll with bounded platform pacing."""
    if type(max_retry_after_polls) is not int or max_retry_after_polls < 0:
        raise ValueError("max_retry_after_polls must be greater than or equal to 0")
    if not math.isfinite(max_retry_after_wait_seconds) or max_retry_after_wait_seconds < 0:
        raise ValueError("max_retry_after_wait_seconds must be greater than or equal to 0")
    retry_after_polls = 0
    retry_after_wait_seconds = 0.0
    while True:
        check_submission_allowed()
        response = _request_progress(client, progress_url)
        retry_after = response.headers.get("Retry-After")
        if retry_after is None:
            response.raise_for_status()
            if getattr(response, "status_code", 200) != 202:
                data = response.json()
                if not isinstance(data, dict):
                    raise SimulationResultError("invalid simulation progress object")
                if not _pending(data):
                    return data
        retry_after_polls += 1
        try:
            hint = retry_after_seconds(str(retry_after)) if retry_after is not None else None
            sleep_seconds = next_poll_delay({}, retry_after_polls - 1, hint, 0.0)
        except requests.exceptions.InvalidHeader as err:
            raise SimulationPollTimeout(
                str(err), progress_url=progress_url, retry_after_polls=retry_after_polls,
                wait_seconds=retry_after_wait_seconds, max_polls=max_retry_after_polls,
                max_wait_seconds=max_retry_after_wait_seconds, response=response,
            ) from err
        projected_wait = retry_after_wait_seconds + sleep_seconds
        if retry_after_polls > max_retry_after_polls or projected_wait > max_retry_after_wait_seconds:
            raise SimulationPollTimeout(
                (
                    "simulation poll exceeded Retry-After limit "
                    f"for {progress_url}: polls={retry_after_polls}, "
                    f"wait_seconds={projected_wait:.1f}, "
                    f"max_polls={max_retry_after_polls}, "
                    f"max_wait_seconds={max_retry_after_wait_seconds:.1f}"
                ),
                progress_url=progress_url,
                retry_after_polls=retry_after_polls,
                wait_seconds=projected_wait,
                max_polls=max_retry_after_polls,
                max_wait_seconds=max_retry_after_wait_seconds,
                response=response,
            )
        retry_after_wait_seconds = projected_wait
        cooperative_sleep(sleep_seconds)


def extract_alpha_id(progress: dict[str, Any]) -> str:
    """Input: simulation progress JSON. Output: alpha id. Normalize platform result variants."""
    if str(progress.get("status", "")).strip().upper() in FAILED:
        raise SimulationResultError("simulation failed: missing alpha id")
    alpha_id = progress.get("alpha")
    if isinstance(alpha_id, dict):
        alpha_id = alpha_id.get("id")
    if isinstance(alpha_id, str) and alpha_id.strip() and not _pending(progress):
        return alpha_id
    raise SimulationResultError("simulation progress missing alpha id")


def alpha_ids_from_value(value: Any) -> list[str]:
    """Input: alpha value variant. Output: alpha ids. Normalize strings, dicts, and lists."""
    if isinstance(value, str) and value.strip():
        return [value]
    if isinstance(value, dict):
        if "alpha" in value:
            return alpha_ids_from_value(value["alpha"])
        if isinstance(value.get("id"), str) and value["id"].strip():
            return [value["id"]]
    if isinstance(value, list):
        alpha_ids: list[str] = []
        for item in value:
            ids = alpha_ids_from_value(item)
            if len(ids) != 1:
                raise SimulationResultError("ambiguous batch alpha slot")
            alpha_ids.extend(ids)
        return alpha_ids
    return []


def extract_alpha_ids(progress: dict[str, Any]) -> list[str]:
    """Input: multisimulation progress JSON. Output: alpha ids. Normalize batch result variants."""
    return resolve_multisimulation_alpha_ids(None, progress)


def resolve_multisimulation_alpha_ids(client, progress: dict[str, Any],
                                      expected_count: int | None = None) -> list[str]:
    """Input: WQB client and parent progress. Output: alpha ids. Resolve child simulations if needed."""
    if _pending(progress) or str(progress.get("status", "")).strip().upper() in FAILED:
        raise SimulationResultError("multisimulation not successful")
    direct = alpha_ids_from_value(progress.get("alpha"))
    children = progress.get("children", [])
    if children is None:
        children = []
    if not isinstance(children, list) or (direct and children and len(direct) != len(children)):
        raise SimulationResultError("inconsistent multisimulation children")
    count = len(children) or len(direct)
    if not count or (expected_count is not None and count != expected_count):
        raise SimulationResultError("multisimulation progress missing alpha ids or count mismatch")
    if not children:
        return direct
    alpha_ids: list[str] = []
    seen = set()
    for child in children:
        child_id = child.get("id") if isinstance(child, dict) else child
        if child_id is not None:
            if not isinstance(child_id, str) or child_id in seen:
                raise SimulationResultError("invalid or duplicate child simulation identity")
            seen.add(child_id)
        if isinstance(child, dict):
            if str(child.get("status", "")).strip().upper() in FAILED:
                raise SimulationResultError("child simulation failed")
            if child.get("alpha") and not _pending(child):
                alpha_ids.append(extract_alpha_id(child))
                continue
        if client is None or not isinstance(child_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", child_id):
            raise SimulationResultError("multisimulation progress missing alpha ids or invalid child")
        child_progress = poll_simulation(client, f"/simulations/{child_id}")
        if child_progress.get("id", child_id) != child_id:
            raise SimulationResultError("child simulation identity mismatch")
        alpha_ids.append(extract_alpha_id(child_progress))
    if direct and direct != alpha_ids:
        raise SimulationResultError("conflicting parent and child alpha ids")
    return alpha_ids
