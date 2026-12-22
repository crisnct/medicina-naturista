"""Rate limit and retries of the study sources' clients, one limiter per source.

Every request, retries included, passes the limiter, and only status codes and numbers are logged.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

import httpx

logger = logging.getLogger("naturist.studies")

RETRIES = 2
MAX_RETRY_AFTER_SECONDS = 30.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024

# Raises to abandon the request (the user skipped the check, or there is no time left).
Checkpoint = Callable[[], None]

_hidden_hosts: set[str] = set()


class _HideAddresses(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not any(f"//{host}/" in message for host in _hidden_hosts)


_hide_addresses = _HideAddresses()


def hide_address(url: str) -> None:
    """httpx logs each request's address at INFO, and a GET search carries the product and
    condition names: requests to this URL's host stay out of that log."""
    _hidden_hosts.add(httpx.URL(url).host)
    logging.getLogger("httpx").addFilter(_hide_addresses)


class RateLimiter:
    """Spaces the requests of every thread evenly, so that no second holds more than `rate`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self, rate: int, checkpoint: Checkpoint | None = None) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + 1.0 / rate
        # A long queue (one request a second) is left as soon as the check is abandoned.
        while (left := slot - time.monotonic()) > 0:
            if checkpoint is not None:
                checkpoint()
            time.sleep(min(left, 0.2))


# 429, 5xx and network failures are retried; None answers a 404. `error` is raised with a code
# that carries nothing of the request.
def request_bytes(
    send: Callable[[], httpx.Response],
    *,
    limiter: RateLimiter,
    rate: int,
    checkpoint: Checkpoint,
    error: type[Exception],
    source: str,
) -> bytes | None:
    failure = ""
    for attempt in range(RETRIES + 1):
        checkpoint()
        limiter.wait(rate, checkpoint)
        delay = 1.0 + 2.0 * attempt
        try:
            response = send()
        except httpx.HTTPError as exc:
            failure = type(exc).__name__
        else:
            if response.status_code == 404:
                return None
            if response.status_code < 400:
                if len(response.content) > MAX_RESPONSE_BYTES:
                    raise error("response_too_large")
                return response.content
            failure = f"http_{response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                raise error(failure)
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                delay = min(float(retry_after), MAX_RETRY_AFTER_SECONDS)
        logger.warning("%s_request_failed attempt=%s reason=%s", source, attempt + 1, failure)
        if attempt < RETRIES:
            until = time.monotonic() + delay
            while time.monotonic() < until:
                checkpoint()
                time.sleep(0.2)
    raise error(failure)
