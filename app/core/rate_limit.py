import threading
import time
from collections import defaultdict, deque

from fastapi import Request

from app.core.config import settings
from app.core.exceptions import AppError


class SlidingWindowLimiter:
    """In-process limiter. Single-instance only; swap for a Redis-backed one when running several API replicas."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: int) -> int | None:
        """Record a hit. Return None if allowed, else seconds until retry."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return max(1, int(window - (now - q[0])))
            q.append(now)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def rate_limit(scope: str, limit: int | None = None):
    def dependency(request: Request) -> None:
        if not settings.rate_limit_enabled:
            return
        ip = request.client.host if request.client else "unknown"
        retry = limiter.hit(f"{scope}:{ip}", limit or settings.login_rate_limit, settings.rate_limit_window_seconds)
        if retry is not None:
            raise AppError(
                "RATE_LIMITED", "Too many requests. Try again later.", 429, headers={"Retry-After": str(retry)}
            )

    return dependency
