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


def client_key(request, settings) -> str:
    """The sender's address as the report intake sees it (intake.client_ip: X-Forwarded-For
    only behind our own proxy, TRUST_PROXY_HEADERS). IPv6 clients are keyed by their /64: one
    subscriber owns a whole /64."""
    from cheqworld.intake import client_ip
    raw = client_ip(request, settings)
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, per_minute: int, settings) -> None:
        super().__init__(app)
        self.bucket = TokenBucket(per_minute)
        self.settings = settings

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith(EXEMPT_PREFIXES) or self.bucket.allow(
                client_key(request, self.settings)):
            return await call_next(request)
        return JSONResponse({"detail": "Too many requests. Please wait a moment and try again."},
                            status_code=429, headers={"Retry-After": "30"})


class _TooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """Refuses a body over the cap: a declared Content-Length at once, a chunked body as soon as
    the bytes read pass the cap (review 11 Dec 2026). Plain ASGI, so the count sees every chunk."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > self.max_bytes
            except ValueError:
                return await JSONResponse({"detail": "Bad Content-Length header."},
                                          status_code=400)(scope, receive, send)
            if too_big:
                return await self._refuse(scope, receive, send)
            return await self.app(scope, receive, send)
        seen, over, started = 0, False, False

        async def counting_receive():
            nonlocal seen, over
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    over = True
                    raise _TooLarge
            return message

        async def guarded_send(message):
            # Once the cap is passed, whatever the app answers (FastAPI turns the read error into
            # a 400) is replaced by our 413.
            nonlocal started
            if over:
                if message["type"] == "http.response.start" and not started:
                    started = True
                    await self._refuse(scope, receive, send)
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except _TooLarge:
            if not started:
                started = True
                await self._refuse(scope, receive, send)

    @staticmethod
    async def _refuse(scope, receive, send):
        await JSONResponse({"detail": "Request too large."}, status_code=413)(scope, receive, send)
