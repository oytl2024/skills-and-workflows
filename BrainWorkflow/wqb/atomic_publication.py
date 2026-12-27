"""One bounded retry policy for atomic publication of already-staged local files."""
import os
import time

REPLACE_ATTEMPTS = 10
REPLACE_DELAY = .02


def replace_staged(source, target, *, replace=None):
    """Retry only a failed Windows atomic rename, never the producer or external work.

    Callers retain their existing ownership/transition locks, path checks, staging
    and cleanup. Other errors and persistent sharing denial propagate unchanged.
    """
    operation = replace if replace is not None else os.replace
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            return operation(source, target)
        except PermissionError as error:
            if getattr(error, 'winerror', None) not in (5, 32, 33) or attempt + 1 == REPLACE_ATTEMPTS:
                raise
            time.sleep(REPLACE_DELAY)


def replace_staged_path(source, target):
    """Preserve Path.replace semantics for existing staged-path publishers."""
    return replace_staged(source, target, replace=lambda src,dst: src.replace(dst))
