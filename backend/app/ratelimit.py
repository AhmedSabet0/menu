"""Small in-memory rate limiter (enough for the single-worker setup)."""
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

_hits: dict[str, deque] = defaultdict(deque)


def ensure(key: str, limit: int, seconds: int) -> None:
    """Raise 429 when `key` already reached `limit` hits in the window."""
    q, now = _hits.get(key), time.monotonic()
    while q and now - q[0] > seconds:
        q.popleft()
    if q and len(q) >= limit:
        raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")


def hit(key: str) -> None:
    now = time.monotonic()
    _hits[key].append(now)
    if len(_hits) > 20000:  # keep memory bounded
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > 3600]:
            _hits.pop(k, None)


def check(key: str, limit: int, seconds: int) -> None:
    ensure(key, limit, seconds)
    hit(key)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"
