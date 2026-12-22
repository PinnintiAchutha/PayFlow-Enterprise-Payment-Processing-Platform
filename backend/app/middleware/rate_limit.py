"""Sliding-window rate-limiting middleware for API and authentication protection."""

import threading
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

from app.core.config import Settings, get_settings
from app.schemas.common import ErrorDetail, ErrorResponse

_EXEMPT_PREFIXES = ("/static", "/docs", "/redoc", "/openapi.json")
_EXEMPT_EXACT = ("/health", "/ready", "/api/v1/health", "/api/v1/ready")


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window request rate limiter."""

    def __init__(self, *, window_seconds: int = 60) -> None:
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, *, limit: int, now: float | None = None) -> tuple[bool, int]:
        """Check and consume a request slot returning ``(allowed, remaining)``."""
        ts = now if now is not None else time.monotonic()
        cutoff = ts - self.window_seconds
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False, 0
            dq.append(ts)
            remaining = max(0, limit - len(dq))
            return True, remaining


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Enforces configurable per-minute limits with stricter auth endpoint quotas."""

    def __init__(self, app: ASGIApp, *, settings: Settings | None = None) -> None:
        super().__init__(app)
        self.settings = settings or get_settings()
        self.limiter = SlidingWindowRateLimiter(window_seconds=60)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Apply sliding-window rate checks on API routes when enabled."""
        path = request.url.path
        if (
            not self.settings.rate_limit_enabled
            or path in _EXEMPT_EXACT
            or path.startswith(_EXEMPT_PREFIXES)
            or not path.startswith("/api/")
        ):
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        is_auth_route = path.startswith(f"{self.settings.api_v1_prefix}/auth")
        limit = (
            self.settings.auth_rate_limit_per_minute
            if is_auth_route
            else self.settings.rate_limit_requests_per_minute
        )
        scope = "auth" if is_auth_route else "api"
        bucket_key = f"{scope}:{client_ip}"

        allowed, remaining = self.limiter.allow(bucket_key, limit=limit)
        if not allowed:
            req_id = getattr(request.state, "request_id", None)
            err = ErrorResponse(
                error=ErrorDetail(
                    error_code="RATE_LIMIT_EXCEEDED",
                    message="Rate limit exceeded. Please retry later.",
                    details={"limit_per_minute": limit, "scope": scope},
                    request_id=req_id,
                )
            )
            return JSONResponse(
                status_code=429,
                content=err.model_dump(mode="json"),
                headers={
                    "Retry-After": "60",
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response
