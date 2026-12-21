"""Durable evidence for simulation submissions whose outcome may be uncertain."""

from __future__ import annotations

from typing import Any
from uuid import uuid4


def platform_validation_rejection(error: Exception) -> str | None:
    """Input: single-simulation HTTP error. Output: allowlisted rejection category or None."""
    response = getattr(error, 'response', None)
    if getattr(response, 'status_code', None) != 400 or response.headers.get('Location'):
        return None
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return None
    if not isinstance(body, dict):
        return None
    settings = body.get('settings')
    if isinstance(settings, dict) and settings:
        if any(settings.get(key) for key in ('region', 'delay', 'universe', 'instrumentType')):
            return 'scope'
        return 'settings'
    return 'expression' if body.get('regular') else None


def terminal_submission_event(event: dict) -> bool:
    """Input: durable submission event dict. Output: bool; do not replay resolved identities."""
    kind = event.get('event')
    return kind in ('SUBMITTED', 'CHECKED', 'ERROR') or (
        kind == 'SUBMISSION_REJECTED' and event.get('platform_validation') in ('scope', 'settings', 'expression'))


def unresolved_submissions(events: list[dict]) -> list[dict]:
    """Input: chronological source events. Output: unsettled requests, separating children of the same batch."""
    pending = {}
    names = ('expression_hash', 'progress_url', 'simulation_id')
    for row in events:
        kind = row.get('event')
        if kind not in ('SUBMITTED', 'CHECKED', 'ERROR'):
            continue
        key = tuple(str(row.get(name) or '').strip() for name in names)
        if not any(key):
            continue
        if kind == 'SUBMITTED':
            pending[key] = row
            continue
        # Legacy terminal rows can omit the URL. A URL shared by many children
        # or a hash reused at different URLs is insufficient on its own.
        matches = [prior for prior in pending if any(x and x == y for x, y in zip(key, prior))
                   and not any(x and y and x != y for x, y in zip(key, prior))]
        if len(matches) == 1:
            pending.pop(matches[0])
    return list(pending.values())


def start_submission_attempt(recorder: Any, items: list[dict[str, Any]], stage: str) -> str:
    """Input: recorder, candidate rows and stage. Output: attempt ID. Persist intent before the platform POST."""
    attempt_id = uuid4().hex
    for item in items:
        recorder.append_jsonl("simulation_events.jsonl", {
            "event": "SUBMISSION_STARTED", "attempt_id": attempt_id, "stage": stage, **item,
        })
    return attempt_id


def finish_submission_attempt(
    recorder: Any, items: list[dict[str, Any]], attempt_id: str, event: str, **details: Any,
) -> None:
    """Input: recorder, items, attempt ID and definitive event. Output: None. Close one platform POST attempt."""
    if event not in {"SUBMITTED", "SUBMISSION_REJECTED"}:
        raise ValueError("submission event must be definitive")
    for item in items:
        recorder.append_jsonl("simulation_events.jsonl", {
            "event": event, "attempt_id": attempt_id, **details, **item,
        })


def uncertain_submission_hashes(events: list[dict[str, Any]]) -> set[str]:
    """Input: simulation event rows. Output: expression hashes. Find attempts without a definitive outcome."""
    started: dict[str, set[str]] = {}
    finished: set[tuple[str, str]] = set()
    for row in events:
        attempt_id = str(row.get("attempt_id", ""))
        expr_hash = str(row.get("expression_hash", ""))
        if attempt_id and expr_hash and row.get("event") == "SUBMISSION_STARTED":
            started.setdefault(attempt_id, set()).add(expr_hash)
        if attempt_id and expr_hash and row.get("event") in {"SUBMITTED", "SUBMISSION_REJECTED"}:
            finished.add((attempt_id, expr_hash))
    return {expr_hash for attempt_id, hashes in started.items() for expr_hash in hashes
            if (attempt_id, expr_hash) not in finished}
