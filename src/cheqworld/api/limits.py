"""App-wide request limits (11 Dec 2026; idea from TraQint's security/limits.py, credit
A. Chakraborty): a token bucket per client (HTTP 429 + Retry-After) and a request body cap
(HTTP 413). /health is never limited. Single-process state: with several API processes each
has its own buckets (fine for the MVP). The report intake keeps its own per-sender limits.
"""

import ipaddress
import time
from collections import OrderedDict
from collections.abc import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

EXEMPT_PREFIXES = ("/health",)


class TokenBucket:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic,
                 max_keys: int = 50_000) -> None:
        self.rate = per_minute / 60.0
        self.capacity = float(per_minute)
        self._clock, self._max_keys = clock, max_keys
        self._state: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def allow(self, key: str) -> bool:
        now = self._clock()
        tokens, last = self._state.get(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.rate)
        if len(self._state) >= self._max_keys and key not in self._state:
            self._state.popitem(last=False)   # forget the least recently seen client
        allowed = tokens >= 1.0
        self._state[key] = (tokens - 1.0 if allowed else tokens, now)
        self._state.move_to_end(key)
        return allowed


def client_key(request) -> str:
    """The peer address (forwarded headers are client-controlled, so never trusted here). IPv6
    clients are keyed by their /64: one subscriber owns a whole /64."""
    raw = request.client.host if request.client else "unknown"
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, per_minute: int) -> None:
        super().__init__(app)
        self.bucket = TokenBucket(per_minute)

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith(EXEMPT_PREFIXES) or self.bucket.allow(client_key(request)):
            return await call_next(request)
        return JSONResponse({"detail": "Too many requests. Please wait a moment and try again."},
                            status_code=429, headers={"Retry-After": "30"})


class BodyLimitMiddleware(BaseHTTPMiddleware):
    """Refuses a declared body over the cap before reading it (uploads send Content-Length)."""

    def __init__(self, app, max_bytes: int) -> None:
        super().__init__(app)
        self.max_bytes = max_bytes

    async def dispatch(self, request: Request, call_next):
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                too_big = int(declared) > self.max_bytes
            except ValueError:
                return JSONResponse({"detail": "Bad Content-Length header."}, status_code=400)
            if too_big:
                return JSONResponse({"detail": "Request too large."}, status_code=413)
        return await call_next(request)
