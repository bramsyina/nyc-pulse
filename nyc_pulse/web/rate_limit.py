"""A simple rate limiter: at most N requests per minute per visitor.

It counts requests in fixed one-minute windows, in memory. That's enough for
one server running one copy of the website (the Dockerfile starts one
gunicorn worker with several threads, so all requests share these counters).
With several servers you'd keep the counts somewhere shared, like Redis.
"""

import threading
import time

MAX_TRACKED_VISITORS = 10_000  # beyond this, forget visitors from older windows


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int = 60, clock=time.monotonic):
        self.limit = limit
        self.window_seconds = window_seconds
        self.clock = clock
        self._counts: dict[str, tuple[int, int]] = {}  # visitor -> (window number, requests)
        self._lock = threading.Lock()  # requests arrive on several threads at once

    def hit(self, visitor: str) -> int | None:
        """Count one request. Returns None if it's allowed, otherwise the
        number of seconds until the visitor may try again."""
        now = self.clock()
        window = int(now // self.window_seconds)
        with self._lock:
            if len(self._counts) >= MAX_TRACKED_VISITORS:
                self._counts = {key: value for key, value in self._counts.items() if value[0] == window}
            seen_window, count = self._counts.get(visitor, (window, 0))
            count = count + 1 if seen_window == window else 1
            self._counts[visitor] = (window, count)
        if count <= self.limit:
            return None
        return max(1, int(self.window_seconds - now % self.window_seconds))
