"""API usage logging middleware capturing endpoint method, status code, and latency."""

import time

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.core.database import get_db, get_session_factory
from app.core.logging import get_logger
from app.models.finance_compliance import APIUsageLog

logger = get_logger(__name__)


class APIUsageTelemetryMiddleware(BaseHTTPMiddleware):
    """Persists endpoint request telemetry into ``api_usage_logs`` safely."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Time API requests and record non-blocking telemetry."""
        start = time.perf_counter()
        response = await call_next(request)
        path = request.url.path

        if not path.startswith("/api/") or path in {"/api/v1/health", "/api/v1/ready"}:
            return response

        latency_ms = max(0, int((time.perf_counter() - start) * 1000))
        request_id = getattr(request.state, "request_id", None)
        client_ip = request.client.host if request.client else None

        self._record_log(
            request=request,
            method=request.method,
            path=path[:255],
            status_code=response.status_code,
            latency_ms=latency_ms,
            request_id=request_id,
            ip_address=client_ip,
        )
        return response

    @staticmethod
    def _record_log(
        *,
        request: Request,
        method: str,
        path: str,
        status_code: int,
        latency_ms: int,
        request_id: str | None,
        ip_address: str | None,
    ) -> None:
        session: Session | None = None
        try:
            override = request.app.dependency_overrides.get(get_db)
            if override is not None:
                gen = override()
                dep_session = next(gen)
                session = Session(bind=dep_session.get_bind(), autoflush=False, autocommit=False)
                try:
                    gen.close()
                except Exception:
                    pass
            else:
                session = get_session_factory()()

            session.add(
                APIUsageLog(
                    request_id=request_id,
                    method=method,
                    path=path,
                    status_code=status_code,
                    latency_ms=latency_ms,
                    ip_address=ip_address,
                )
            )
            session.commit()
        except Exception as exc:
            logger.debug("Skipped API usage telemetry record: %s", exc)
            if session is not None:
                session.rollback()
        finally:
            if session is not None:
                session.close()
