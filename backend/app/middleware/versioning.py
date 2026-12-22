"""API version negotiation and RFC 8594 deprecation/sunset response headers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

_PATH_VERSION_RE = re.compile(r"^/api/(v\d+)(?:/|$)")
_VENDOR_ACCEPT_RE = re.compile(r"application/vnd\.payflow\.(v\d+)\+json")


@dataclass(frozen=True, slots=True)
class APIVersionSpec:
    """Lifecycle metadata for an API major version."""

    version: str
    status: Literal["active", "deprecated", "sunset"] = "active"
    sunset_http_date: str | None = None
    successor_path: str | None = None


@dataclass
class APIVersionRegistry:
    """Resolves negotiated API versions and attaches lifecycle headers."""

    default_version: str = "v1"
    versions: dict[str, APIVersionSpec] = field(
        default_factory=lambda: {
            "v1": APIVersionSpec(version="v1", status="active"),
        }
    )

    def register(self, spec: APIVersionSpec) -> None:
        """Register or update lifecycle policy for a version label."""
        self.versions[spec.version] = spec

    def resolve_version(self, request: Request) -> APIVersionSpec:
        """Extract version from path prefix, X-API-Version, or Accept header."""
        path_match = _PATH_VERSION_RE.match(request.url.path)
        candidate: str | None = path_match.group(1) if path_match else None

        if candidate is None:
            header_ver = request.headers.get("X-API-Version", "").strip().lower()
            if header_ver:
                candidate = header_ver if header_ver.startswith("v") else f"v{header_ver}"

        if candidate is None:
            accept_hdr = request.headers.get("Accept", "")
            vendor_match = _VENDOR_ACCEPT_RE.search(accept_hdr)
            if vendor_match:
                candidate = vendor_match.group(1)

        chosen = candidate or self.default_version
        return self.versions.get(chosen, APIVersionSpec(version=chosen, status="active"))


class APIVersioningMiddleware(BaseHTTPMiddleware):
    """Emit standardized API version and RFC 8594 deprecation headers on API responses."""

    def __init__(self, app: ASGIApp, registry: APIVersionRegistry | None = None) -> None:
        super().__init__(app)
        self.registry = registry or APIVersionRegistry()

    async def dispatch(self, request: Request, call_next) -> Response:  # type: ignore[override]
        """Attach version metadata headers to ``/api/*`` responses."""
        spec = self.registry.resolve_version(request)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["X-PayFlow-API-Version"] = spec.version
            response.headers["X-PayFlow-API-Status"] = spec.status
            if spec.status in ("deprecated", "sunset"):
                response.headers["Deprecation"] = "true"
                if spec.sunset_http_date:
                    response.headers["Sunset"] = spec.sunset_http_date
                if spec.successor_path:
                    response.headers["Link"] = f'<{spec.successor_path}>; rel="successor-version"'
        return response
