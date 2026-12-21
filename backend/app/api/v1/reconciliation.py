"""Reconciliation batch run, discrepancy query, resolution, and summary endpoints."""

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.constants import ReconciliationStatus
from app.core.database import get_db
from app.reconciliation.service import ReconciliationService
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.reconciliation import (
    ReconciliationBatchDetailResponse,
    ReconciliationBatchResponse,
    ReconciliationRecordResponse,
    ReconciliationResolveRequest,
    ReconciliationRunRequest,
    ReconciliationSummaryResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/reconciliation", tags=["Reconciliation Engine"])


@router.post(
    "/run",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[ReconciliationBatchDetailResponse],
)
def run_reconciliation(
    payload: ReconciliationRunRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_RESOLVE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[ReconciliationBatchDetailResponse]:
    """Execute a reconciliation run comparing internal and simulated gateway logs."""
    detail = ReconciliationService(db).run_reconciliation(
        payload,
        actor_user_id=principal.user.id,
        commit=True,
    )
    return SuccessResponse(
        message="Reconciliation batch completed.",
        data=detail,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/batches", response_model=PaginatedResponse[ReconciliationBatchResponse])
def list_reconciliation_batches(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: ReconciliationStatus | None = Query(default=None, alias="status"),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ReconciliationBatchResponse]:
    """List paginated reconciliation batches."""
    pagination = PaginationParams(page=page, page_size=page_size)
    rows, total = ReconciliationService(db).list_batches(
        offset=pagination.offset,
        limit=pagination.page_size,
        status=status_filter,
    )
    return PaginatedResponse(
        items=[ReconciliationBatchResponse.model_validate(row) for row in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/summary", response_model=SuccessResponse[ReconciliationSummaryResponse])
def get_reconciliation_summary(
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[ReconciliationSummaryResponse]:
    """Return aggregate reconciliation batch and match rate statistics."""
    summary = ReconciliationService(db).get_summary()
    return SuccessResponse(
        message="Reconciliation summary generated.",
        data=summary,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/batches/{batch_id}",
    response_model=SuccessResponse[ReconciliationBatchDetailResponse],
)
def get_reconciliation_batch(
    batch_id: str,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[ReconciliationBatchDetailResponse]:
    """Retrieve a single reconciliation batch with full comparison records."""
    detail = ReconciliationService(db).get_batch(batch_id)
    return SuccessResponse(
        message="Reconciliation batch retrieved.",
        data=detail,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/records", response_model=PaginatedResponse[ReconciliationRecordResponse])
def list_reconciliation_records(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    batch_id: str | None = Query(default=None),
    status_filter: ReconciliationStatus | None = Query(default=None, alias="status"),
    discrepancy_type: str | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ReconciliationRecordResponse]:
    """List paginated reconciliation records with optional filters."""
    pagination = PaginationParams(page=page, page_size=page_size)
    rows, total = ReconciliationService(db).list_records(
        offset=pagination.offset,
        limit=pagination.page_size,
        batch_id=batch_id,
        status=status_filter,
        discrepancy_type=discrepancy_type,
    )
    return PaginatedResponse(
        items=[ReconciliationRecordResponse.model_validate(row) for row in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/records/{record_id}/resolve",
    response_model=SuccessResponse[ReconciliationRecordResponse],
)
def resolve_reconciliation_record(
    record_id: str,
    payload: ReconciliationResolveRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_RESOLVE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[ReconciliationRecordResponse]:
    """Resolve an unresolved reconciliation discrepancy with audit notes."""
    resolved = ReconciliationService(db).resolve_discrepancy(
        record_id,
        payload,
        actor_user_id=principal.user.id,
        commit=True,
    )
    return SuccessResponse(
        message="Reconciliation discrepancy resolved.",
        data=resolved,
        request_id=getattr(request.state, "request_id", None),
    )
