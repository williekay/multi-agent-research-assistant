"""Retry with exponential backoff for transient failures only."""

from __future__ import annotations

import time
from typing import Callable, TypeVar

T = TypeVar("T")


class TransientError(Exception):
    """A failure that may succeed on retry (network blip, timeout, 5xx)."""


def retry_call(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.25,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, Exception], None] | None = None,
) -> T:
    """Call ``fn``; retry TransientError with backoff base, 2*base, 4*base...

    Permanent errors propagate immediately. After ``max_attempts`` transient
    failures the last TransientError propagates.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except TransientError as exc:
            if attempt >= max_attempts:
                raise
            if on_retry is not None:
                on_retry(attempt, exc)
            sleep(base_delay * (2 ** (attempt - 1)))
