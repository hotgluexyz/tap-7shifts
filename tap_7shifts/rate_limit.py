"""Thread-safe request pacing for the 7shifts API token limit."""

from __future__ import annotations

import threading
import time

# 7shifts documents 10 requests/second per access token; stay under for headroom
DEFAULT_MAX_REQUESTS_PER_SECOND = 9
DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = 60


class PerSecondRateLimiter:
    """Serialize request starts and share 429 cooldowns across tap threads."""

    def __init__(self, max_requests_per_second: int = DEFAULT_MAX_REQUESTS_PER_SECOND) -> None:
        self._minimum_interval = 1.0 / max_requests_per_second
        self._condition = threading.Condition()
        self._next_request_at = 0.0
        self._blocked_until = 0.0

    def wait_turn(self) -> None:
        """Wait until the request can start without exceeding the shared limit."""
        with self._condition:
            while True:
                now = time.monotonic()
                next_request_at = max(self._next_request_at, self._blocked_until)
                if now >= next_request_at:
                    self._next_request_at = now + self._minimum_interval
                    return
                self._condition.wait(timeout=next_request_at - now)

    def rate_limited(self) -> None:
        """Extend the shared cooldown after a 429 response."""
        with self._condition:
            self._blocked_until = max(
                self._blocked_until,
                time.monotonic() + DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS,
            )
            self._condition.notify_all()
