"""Transaction search, summary, status update, and CSV/JSON export REST endpoints."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.transactions import (
    TransactionCreateRequest,
    TransactionResponse,
    TransactionStatusUpdateRequest,
    TransactionSummaryResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.transactions.exporter import TransactionExporter
from app.transactions.service import TransactionService

router = APIRouter(prefix="/transactions", tags=["Transaction Management"])


@router.get("", response_model=PaginatedResponse[TransactionResponse])
def list_transactions(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    merchant_id: str | None = Query(default=None),
    transaction_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    currency: str | None = Query(default=None),
    reconciliation_status: str | None = Query(default=None),
    settled: bool | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    query: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.TRANSACTIONS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[TransactionResponse]:
    """List and filter financial transactions visible to the caller."""
    pagination = PaginationParams(page=page, page_size=page_size)
    items, total = TransactionService(db).search_transactions(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
        transaction_type=transaction_type,
        status=status_filter,
        currency=currency,
        reconciliation_status=reconciliation_status,
        settled=settled,
        date_from=date_from,
        date_to=date_to,
        query=query,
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


@router.get("/summary", response_model=SuccessResponse[TransactionSummaryResponse])
def get_transaction_summary(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.TRANSACTIONS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[TransactionSummaryResponse]:
    """Aggregate transaction volume and counts."""
    summary = TransactionService(db).summarize_transactions(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
    )
    return SuccessResponse(
        message="Transaction summary retrieved.",
        data=summary,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/export")
def export_transactions(
    export_format: Literal["csv", "json"] = Query(default="csv", alias="format"),
    merchant_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.TRANSACTIONS_EXPORT)),
    db: Session = Depends(get_db),
) -> Response:
    """Export filtered transactions as downloadable CSV or JSON."""
    items, _ = TransactionService(db).search_transactions(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
        status=status_filter,
        offset=0,
        limit=5000,
    )
    if export_format == "csv":
        content = TransactionExporter.to_csv(items)
        return Response(
            content=content,
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=payflow_transactions.csv"},
        )
    content = TransactionExporter.to_json(items)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=payflow_transactions.json"},
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[TransactionResponse],
)
def create_adjustment_transaction(
    payload: TransactionCreateRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_ADJUST)),
    db: Session = Depends(get_db),
) -> SuccessResponse[TransactionResponse]:
    """Create an administrative financial transaction record."""
    created = TransactionService(db).create_transaction(payload)
    return SuccessResponse(
        message="Transaction created.",
        data=created,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/{transaction_id}", response_model=SuccessResponse[TransactionResponse])
def get_transaction(
    transaction_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.TRANSACTIONS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[TransactionResponse]:
    """Retrieve a single transaction record."""
    tx = TransactionService(db).get_transaction(
        transaction_id,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Transaction retrieved.",
        data=tx,
        request_id=getattr(request.state, "request_id", None),
    )


@router.patch("/{transaction_id}/status", response_model=SuccessResponse[TransactionResponse])
def update_transaction_status(
    transaction_id: str,
    payload: TransactionStatusUpdateRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_RESOLVE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[TransactionResponse]:
    """Update transaction status or reconciliation marker."""
    updated = TransactionService(db).update_transaction_status(transaction_id, payload)
    return SuccessResponse(
        message="Transaction updated.",
        data=updated,
        request_id=getattr(request.state, "request_id", None),
    )
