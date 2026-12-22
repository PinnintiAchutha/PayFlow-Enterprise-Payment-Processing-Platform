"""Operational controls for cache management, background sweep jobs, and webhooks."""

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.cache import get_cache_manager
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.diagnostics import SystemDiagnosticsRunner
from app.core.exceptions import AuthorizationError
from app.notifications.webhook_dispatcher import WebhookPayloadSigner
from app.schemas.common import SuccessResponse
from app.security.api_key_auth import APIKeyPrincipal, get_api_key_principal
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.services.job_runner import (
    get_job_runner,
    run_audit_retention_sweep,
    run_reconciliation_sweep,
    run_settlement_sweep,
)

router = APIRouter(prefix="/ops", tags=["Platform Operations"])


class WebhookSignTestRequest(BaseModel):
    """Request to compute a sample HMAC webhook signature header."""

    secret: str = Field(min_length=8, max_length=128)
    event_type: str = Field(default="payment.captured", max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


@router.get("/cache/stats", response_model=SuccessResponse[dict[str, Any]])
def cache_stats(
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[dict[str, Any]]:
    """Return runtime cache telemetry and hit/miss statistics."""
    stats = get_cache_manager(settings).stats()
    return SuccessResponse(
        message="Cache telemetry retrieved.",
        data={
            "backend": stats.backend,
            "enabled": stats.enabled,
            "hits": stats.hits,
            "misses": stats.misses,
            "writes": stats.writes,
            "evictions": stats.evictions,
            "size": stats.size,
            "hit_rate_percent": stats.hit_rate_percent,
        },
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/cache/invalidate", response_model=SuccessResponse[dict[str, int]])
def invalidate_cache(
    request: Request,
    prefix: str = Query(default="", max_length=64),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[dict[str, int]]:
    """Invalidate cached entries matching a prefix."""
    cleared = get_cache_manager(settings).invalidate_prefix(prefix)
    return SuccessResponse(
        message="Cache entries invalidated.",
        data={"cleared_entries": cleared},
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/jobs/settlement-sweep", response_model=SuccessResponse[dict[str, Any]])
def trigger_settlement_sweep(
    request: Request,
    execute_immediately: bool = Query(default=False),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[dict[str, Any]]:
    """Run an on-demand settlement batching sweep across verified merchants."""
    runner = get_job_runner()
    rec = runner.run_job(
        "settlement_sweep",
        lambda: run_settlement_sweep(db, execute_immediately=execute_immediately),
    )
    return SuccessResponse(
        message="Settlement sweep job completed.",
        data={
            "job_id": rec.job_id,
            "status": rec.status.value,
            "result": rec.result,
            "error_message": rec.error_message,
        },
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/jobs/reconciliation-sweep", response_model=SuccessResponse[dict[str, Any]])
def trigger_reconciliation_sweep(
    request: Request,
    lookback_hours: int = Query(default=24, ge=1, le=720),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_RESOLVE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[dict[str, Any]]:
    """Run an automated simulated gateway reconciliation sweep."""
    runner = get_job_runner()
    rec = runner.run_job(
        "reconciliation_sweep",
        lambda: run_reconciliation_sweep(
            db,
            lookback_hours=lookback_hours,
            actor_user_id=principal.user.id,
        ),
    )
    return SuccessResponse(
        message="Reconciliation sweep job completed.",
        data={
            "job_id": rec.job_id,
            "status": rec.status.value,
            "result": rec.result,
            "error_message": rec.error_message,
        },
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/jobs/retention-sweep", response_model=SuccessResponse[dict[str, Any]])
def trigger_retention_sweep(
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
    db: Session = Depends(get_db),
) -> SuccessResponse[dict[str, Any]]:
    """Purge expired audit log entries under the configured retention schedule."""
    runner = get_job_runner()
    rec = runner.run_job(
        "audit_retention_sweep",
        lambda: run_audit_retention_sweep(db, actor_user_id=principal.user.id),
    )
    return SuccessResponse(
        message="Audit retention sweep job completed.",
        data={
            "job_id": rec.job_id,
            "status": rec.status.value,
            "result": rec.result,
        },
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/jobs/history", response_model=SuccessResponse[list[dict[str, Any]]])
def list_job_history(
    request: Request,
    limit: int = Query(default=25, ge=1, le=200),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[list[dict[str, Any]]]:
    """List recent background sweep executions."""
    records = [
        {
            "job_id": item.job_id,
            "job_name": item.job_name,
            "status": item.status.value,
            "attempts": item.attempts,
            "started_at": item.started_at.isoformat(),
            "finished_at": item.finished_at.isoformat() if item.finished_at else None,
            "result": item.result,
            "error_message": item.error_message,
        }
        for item in get_job_runner().list_history(limit=limit)
    ]
    return SuccessResponse(
        message="Job execution history retrieved.",
        data=records,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/webhooks/test-sign", response_model=SuccessResponse[dict[str, Any]])
def test_sign_webhook(
    payload: WebhookSignTestRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
) -> SuccessResponse[dict[str, Any]]:
    """Generate a verifiable HMAC webhook signature for developer integration testing."""
    signed = WebhookPayloadSigner.sign_payload(
        secret=payload.secret,
        payload={"event_type": payload.event_type, "data": payload.payload},
    )
    return SuccessResponse(
        message="Webhook test signature generated.",
        data={
            "event_id": signed.event_id,
            "timestamp": signed.timestamp,
            "signature_header": signed.signature_header,
            "payload_json": signed.payload_json,
        },
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/diagnostics", response_model=SuccessResponse[dict[str, Any]])
def get_system_diagnostics(
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[dict[str, Any]]:
    """Run deep diagnostic probes across DB, schema, ledger invariants, audit chain, and cache."""
    report = SystemDiagnosticsRunner(db, settings=settings).run_all()
    return SuccessResponse(
        message="System diagnostics completed.",
        data={
            "overall_healthy": report.overall_healthy,
            "environment": report.environment,
            "checked_at": report.checked_at.isoformat(),
            "components": [
                {
                    "component": comp.component,
                    "healthy": comp.healthy,
                    "latency_ms": comp.latency_ms,
                    "details": comp.details,
                }
                for comp in report.components
            ],
        },
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/programmatic/ping", response_model=SuccessResponse[dict[str, Any]])
def programmatic_api_key_ping(
    request: Request,
    api_principal: APIKeyPrincipal = Depends(get_api_key_principal),
) -> SuccessResponse[dict[str, Any]]:
    """Verify programmatic X-API-Key authentication and minimum telemetry scope."""
    if not api_principal.has_scope("reports:read"):
        raise AuthorizationError(
            "API key lacks required 'reports:read' or wildcard '*' scope.",
            details={"client_prefix": api_principal.api_client.key_prefix},
        )
    return SuccessResponse(
        message="Programmatic API key verified.",
        data={
            "client_name": api_principal.api_client.client_name,
            "key_prefix": api_principal.api_client.key_prefix,
            "owner_user_id": api_principal.owner_user.id,
            "scopes": sorted(api_principal.scopes),
        },
        request_id=getattr(request.state, "request_id", None),
    )
