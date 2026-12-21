"""Shared conservative request sizing independent of research stage counts."""
import math
import time
from email.utils import parsedate_to_datetime

import requests


CONSERVATIVE_BATCH_CEILING = 5
MIN_POLL_SECONDS = 1.0
MAX_POLL_SECONDS = 60.0
MAX_RETRY_SECONDS = 900.0


def retry_after_seconds(value: str, limit: float = MAX_RETRY_SECONDS) -> float:
    """Input: header str and limit float. Output: bounded seconds float or InvalidHeader."""
    try:
        try:
            seconds = float(value)
        except ValueError:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                raise ValueError
            seconds = max(0.0, date.timestamp() - time.time())
    except (ValueError, TypeError, OverflowError, OSError, IndexError):
        raise requests.exceptions.InvalidHeader("invalid Retry-After") from None
    if not math.isfinite(seconds) or not 0 <= seconds <= limit:
        raise requests.exceptions.InvalidHeader("Retry-After outside wait budget")
    return seconds


def choose_batch_size(policy: dict, remaining_candidates: int, remaining_budget: int,
                      remaining_quota: int | None) -> int:
    """Input: policy dict and remaining counts ints. Output: int. Bound each HTTP batch without claiming platform capability."""
    requested = int(policy.get("requested_size", CONSERVATIVE_BATCH_CEILING))
    if requested <= 0:
        raise ValueError("requested_size must be positive")
    limits = [requested, CONSERVATIVE_BATCH_CEILING, max(0, int(remaining_candidates)),
              max(0, int(remaining_budget))]
    if remaining_quota is not None:
        limits.append(max(0, int(remaining_quota)))
    return min(limits)


def next_poll_delay(policy: dict, attempt: int, retry_after: float | None, jitter: float) -> float:
    """Input: policy dict, attempt int, optional server seconds and jitter float. Output: float. Pace bounded polling."""
    minimum = max(MIN_POLL_SECONDS, float(policy.get("min_poll_seconds", MIN_POLL_SECONDS)))
    maximum = max(minimum, float(policy.get("max_poll_seconds", MAX_POLL_SECONDS)))
    if not math.isfinite(maximum) or maximum > MAX_RETRY_SECONDS:
        raise ValueError("invalid poll delay bounds")
    if retry_after is not None:
        return max(minimum, retry_after_seconds(str(retry_after)))
    backoff = minimum * (2 ** min(10, max(0, int(attempt))))
    return min(maximum, backoff + max(0.0, min(1.0, float(jitter))))
