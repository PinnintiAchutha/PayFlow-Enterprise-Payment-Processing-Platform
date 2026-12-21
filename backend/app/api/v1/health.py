"""System health and readiness endpoints."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import check_database_health, get_db
from app.schemas.common import HealthCheckResponse, SuccessResponse

router = APIRouter(tags=["System Health"])


@router.get("/health", response_model=SuccessResponse[HealthCheckResponse])
def health_check(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[HealthCheckResponse]:
    """Return service liveness and database connectivity status."""
    db_ok = check_database_health(db)
    payload = HealthCheckResponse(
        status="healthy" if db_ok else "degraded",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment.value,
        database="connected" if db_ok else "unavailable",
    )
    return SuccessResponse(
        message="Health check completed",
        data=payload,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/ready", response_model=SuccessResponse[dict[str, str]])
def readiness_check(
    request: Request,
    db: Session = Depends(get_db),
) -> SuccessResponse[dict[str, str]]:
    """Readiness probe verifying database query execution."""
    db_ok = check_database_health(db)
    return SuccessResponse(
        message="Readiness probe completed",
        data={"ready": "true" if db_ok else "false"},
        request_id=getattr(request.state, "request_id", None),
    )
