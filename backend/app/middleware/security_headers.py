"""HTTP security headers and cookie-CSRF validation middleware."""

import secrets

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.schemas.common import ErrorDetail, ErrorResponse

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_COOKIE_NAME = "payflow_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach standard enterprise HTTP hardening headers on all responses."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Apply defense-in-depth security response headers."""
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-XSS-Protection", "1; mode=block")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "geolocation=(), microphone=(), camera=()",
        )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


class CSRFProtectionMiddleware(BaseHTTPMiddleware):
    """Double-submit CSRF guard for cookie-bearing browser requests.

    Bearer-authenticated API requests are exempt cleanly, while requests carrying
    session/CSRF cookies performing state mutations must present a matching
    ``X-CSRF-Token`` header.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Validate CSRF header when session cookies accompany mutating calls."""
        has_auth_header = bool(request.headers.get("Authorization"))
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)

        if (
            request.method in _STATE_CHANGING_METHODS
            and not has_auth_header
            and csrf_cookie
        ):
            csrf_header = request.headers.get(CSRF_HEADER_NAME, "")
            if not csrf_header or not secrets.compare_digest(csrf_cookie, csrf_header):
                req_id = getattr(request.state, "request_id", None)
                err = ErrorResponse(
                    error=ErrorDetail(
                        error_code="CSRF_VALIDATION_FAILED",
                        message="Missing or invalid CSRF protection token.",
                        request_id=req_id,
                    )
                )
                return JSONResponse(status_code=403, content=err.model_dump(mode="json"))

        return await call_next(request)
