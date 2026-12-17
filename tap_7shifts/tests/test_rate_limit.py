"""Tests for per-second API pacing."""

import threading
import time
from unittest.mock import patch

from tap_7shifts.rate_limit import PerSecondRateLimiter


def test_per_second_limiter_blocks_third_start_when_cap_is_two():
    """A cap of 2 should space a third request by at least one request interval."""
    limiter = PerSecondRateLimiter(max_requests_per_second=2)
    limiter.wait_turn()
    limiter.wait_turn()
    start = time.monotonic()
    limiter.wait_turn()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.4


def test_per_second_limiter_shared_across_threads():
    """Concurrent callers should share one pacing schedule."""
    limiter = PerSecondRateLimiter(max_requests_per_second=3)
    barrier = threading.Barrier(4)

    def burst() -> None:
        barrier.wait()
        limiter.wait_turn()

    start = time.monotonic()
    threads = [threading.Thread(target=burst) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.9


def test_per_second_limiter_honors_a_rate_limit_block_from_another_thread():
    """A 429 in one worker should delay requests started by another worker."""
    limiter = PerSecondRateLimiter()
    blocked = threading.Event()

    def report_rate_limit() -> None:
        with patch("tap_7shifts.rate_limit.DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS", 0.1):
            limiter.rate_limited()
        blocked.set()

    thread = threading.Thread(target=report_rate_limit)
    thread.start()
    assert blocked.wait(timeout=1)
    start = time.monotonic()
    limiter.wait_turn()
    thread.join()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.09


def test_per_second_limiter_spaces_workers_after_a_cooldown():
    """Workers released from a cooldown should still start one at a time."""
    limiter = PerSecondRateLimiter(max_requests_per_second=10)
    starts = []
    barrier = threading.Barrier(4)

    with patch("tap_7shifts.rate_limit.DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS", 0.1):
        limiter.rate_limited()

    def wait_for_turn() -> None:
        barrier.wait()
        limiter.wait_turn()
        starts.append(time.monotonic())

    threads = [threading.Thread(target=wait_for_turn) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert max(starts) - min(starts) >= 0.25


def test_repeated_rate_limits_keep_the_longest_shared_cooldown():
    """Repeated 429s use a fixed cooldown and never shorten an active block."""
    limiter = PerSecondRateLimiter()
    with patch("tap_7shifts.rate_limit.time.monotonic", return_value=100):
        limiter.rate_limited()
        first_deadline = limiter._blocked_until
    with patch("tap_7shifts.rate_limit.time.monotonic", return_value=120):
        limiter.rate_limited()

    assert first_deadline == 160
    assert limiter._blocked_until == 180


def test_concurrent_rate_limits_do_not_shorten_the_shared_cooldown():
    """Concurrent 429s share one lock and retain the furthest deadline."""
    limiter = PerSecondRateLimiter()
    barrier = threading.Barrier(3)
    started_at = time.monotonic()

    def report_rate_limit() -> None:
        barrier.wait()
        limiter.rate_limited()

    threads = [threading.Thread(target=report_rate_limit) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    assert limiter._blocked_until >= started_at + 60
