"""Refund initiation, approval, history, and reporting REST endpoints."""

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.refunds.service import RefundService
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.refunds import (
    RefundCreateRequest,
    RefundReportResponse,
    RefundResponse,
    RefundReviewRequest,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/refunds", tags=["Refund Management"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[RefundResponse],
)
def create_refund(
    payload: RefundCreateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REFUNDS_CREATE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[RefundResponse]:
    """Request or immediately process a full or partial refund."""
    refund = RefundService(db).create_refund(
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Refund recorded.",
        data=refund,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=PaginatedResponse[RefundResponse])
def list_refunds(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    merchant_id: str | None = Query(default=None),
    payment_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REFUNDS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[RefundResponse]:
    """List refund history scoped by caller role."""
    pagination = PaginationParams(page=page, page_size=page_size)
    items, total = RefundService(db).list_refunds(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
        payment_id=payment_id,
        status=status_filter,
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


@router.get("/report", response_model=SuccessResponse[RefundReportResponse])
def get_refund_report(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REFUNDS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[RefundReportResponse]:
    """Return aggregated refund metrics and totals."""
    report = RefundService(db).generate_report(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
    )
    return SuccessResponse(
        message="Refund report generated.",
        data=report,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/{refund_id}", response_model=SuccessResponse[RefundResponse])
def get_refund(
    refund_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REFUNDS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[RefundResponse]:
    """Retrieve a single refund record."""
    svc = RefundService(db)
    refund = svc.refunds.get_or_404(refund_id, resource_name="Refund")
    payment = svc.payments.get_or_404(refund.payment_id, resource_name="Payment")
    svc._assert_can_request_refund(payment, principal.user.id, principal.roles)
    return SuccessResponse(
        message="Refund retrieved.",
        data=RefundResponse.model_validate(refund),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/{refund_id}/review", response_model=SuccessResponse[RefundResponse])
def review_refund(
    refund_id: str,
    payload: RefundReviewRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REFUNDS_APPROVE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[RefundResponse]:
    """Approve or reject a customer refund request (requires refunds:approve)."""
    reviewed = RefundService(db).review_refund(
        refund_id,
        payload,
        reviewer_id=principal.user.id,
    )
    return SuccessResponse(
        message=f"Refund {payload.decision} processed.",
        data=reviewed,
        request_id=getattr(request.state, "request_id", None),
    )
