"""Audit log, hash-chain verification, login history, retention, and API telemetry endpoints."""

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.audit.service import AuditService
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.audit import (
    APIUsageLogResponse,
    APIUsageSummaryResponse,
    AuditChainVerifyResponse,
    AuditLogResponse,
    RetentionPolicyResult,
)
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.security.dependencies import (
    AuthPrincipal,
    get_current_principal,
    require_permissions,
)
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/audit", tags=["Security & Audit Management"])


@router.get("/logs", response_model=PaginatedResponse[AuditLogResponse])
def list_audit_logs(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    actor_user_id: str | None = Query(default=None),
    action: str | None = Query(default=None),
    resource_type: str | None = Query(default=None),
    resource_id: str | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.AUDIT_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[AuditLogResponse]:
    """List hash-chained administrative and security audit trail records."""
    pagination = PaginationParams(page=page, page_size=page_size)
    items, total = AuditService(db, settings=settings).list_logs(
        offset=pagination.offset,
        limit=pagination.page_size,
        actor_user_id=actor_user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
    )
    return PaginatedResponse(
        items=items,
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/verify-chain", response_model=SuccessResponse[AuditChainVerifyResponse])
def verify_audit_chain(
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.AUDIT_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AuditChainVerifyResponse]:
    """Verify SHA-256 hash chaining across all persisted audit trail rows."""
    result = AuditService(db, settings=settings).verify_hash_chain()
    return SuccessResponse(
        message="Audit log integrity verification completed.",
        data=result,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/login-history", response_model=PaginatedResponse[AuditLogResponse])
def get_login_history(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[AuditLogResponse]:
    """Return login/logout history (auditors see all; callers see their own history)."""
    scoped_user = (
        user_id
        if principal.has_permission(PermissionCode.AUDIT_READ)
        else principal.user.id
    )
    pagination = PaginationParams(page=page, page_size=page_size)
    items, total = AuditService(db, settings=settings).list_login_history(
        offset=pagination.offset,
        limit=pagination.page_size,
        actor_user_id=scoped_user,
    )
    return PaginatedResponse(
        items=items,
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/permission-changes", response_model=PaginatedResponse[AuditLogResponse])
def get_permission_changes(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.AUDIT_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[AuditLogResponse]:
    """List RBAC role assignments and credential rotation audit records."""
    pagination = PaginationParams(page=page, page_size=page_size)
    items, total = AuditService(db, settings=settings).list_permission_changes(
        offset=pagination.offset,
        limit=pagination.page_size,
    )
    return PaginatedResponse(
        items=items,
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/retention/purge", response_model=SuccessResponse[RetentionPolicyResult])
def purge_expired_audit_logs(
    request: Request,
    as_of: datetime | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[RetentionPolicyResult]:
    """Execute data retention cleanup for expired audit records."""
    result = AuditService(db, settings=settings).purge_expired_logs(
        as_of=as_of,
        actor_user_id=principal.user.id,
        commit=True,
    )
    return SuccessResponse(
        message="Audit retention purge completed.",
        data=result,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/api-usage", response_model=PaginatedResponse[APIUsageLogResponse])
def list_api_usage_logs(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    user_id: str | None = Query(default=None),
    method: str | None = Query(default=None),
    path_prefix: str | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.AUDIT_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[APIUsageLogResponse]:
    """List HTTP endpoint usage telemetry logs."""
    pagination = PaginationParams(page=page, page_size=page_size)
    items, total = AuditService(db, settings=settings).list_api_usage(
        offset=pagination.offset,
        limit=pagination.page_size,
        user_id=user_id,
        method=method,
        path_prefix=path_prefix,
    )
    return PaginatedResponse(
        items=items,
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/api-usage/summary", response_model=SuccessResponse[APIUsageSummaryResponse])
def get_api_usage_summary(
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.AUDIT_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[APIUsageSummaryResponse]:
    """Aggregate API usage totals, error ratio, and average latency."""
    summary = AuditService(db, settings=settings).get_api_usage_summary()
    return SuccessResponse(
        message="API usage telemetry summary retrieved.",
        data=summary,
        request_id=getattr(request.state, "request_id", None),
    )
