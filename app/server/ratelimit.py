"""In-process sliding-window rate limiter (no extra service needed).

Limits are kept per key (IP address, account, IP + account, user). One server process keeps them in memory; when
several server processes run behind a load balancer, put a shared limiter (e.g. Redis) or the edge firewall in front -
see docs/OPERATIONS.md.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException


class RateLimiter:
    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()
        self.enabled = True

    def _prune(self, q: deque, window: float, now: float):
        while q and q[0] <= now - window:
            q.popleft()

    def retry_after(self, key: str, limit: int, window: float) -> float | None:
        """Seconds until the next attempt is allowed if `key` already used `limit` attempts in `window`, else None."""
        if not self.enabled:
            return None
        now = time.monotonic()
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return None
            self._prune(q, window, now)
            if len(q) >= limit:
                return max(1.0, q[0] + window - now)
        return None

    def add(self, key: str):
        if not self.enabled:
            return
        with self._lock:
            self._hits[key].append(time.monotonic())
            if len(self._hits) > 200_000:          # memory guard: drop the oldest keys
                for k in list(self._hits)[:50_000]:
                    del self._hits[k]

    def hit(self, key: str, limit: int, window: float) -> float | None:
        """Count an attempt and return retry-after seconds if it is over the limit (the attempt is then not counted)."""
        ra = self.retry_after(key, limit, window)
        if ra is None:
            self.add(key)
        return ra

    def check(self, key: str, limit: int, window: float, message: str = "Too many requests - please wait a moment."):
        """Count an attempt; raise HTTP 429 when over the limit."""
        ra = self.hit(key, limit, window)
        if ra is not None:
            raise HTTPException(429, message, headers={"Retry-After": str(int(ra) + 1)})

    def blocked(self, keys: list[tuple[str, int, float]], message: str):
        """Raise 429 if any (key, limit, window) is exhausted - without counting (failures are added separately)."""
        ra = max((self.retry_after(k, n, w) or 0) for k, n, w in keys)
        if ra:
            minutes = max(1, round(ra / 60))
            raise HTTPException(429, message.format(minutes=minutes), headers={"Retry-After": str(int(ra) + 1)})

    def reset(self):
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()
