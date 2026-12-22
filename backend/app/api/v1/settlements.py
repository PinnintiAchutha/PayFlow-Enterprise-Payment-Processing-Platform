"""Merchant settlement scheduling, execution, retry, cancellation, and summary endpoints."""

from dataclasses import asdict
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import Currency, SettlementStatus, UserRole
from app.core.database import get_db
from app.core.exceptions import AuthorizationError
from app.models.users_merchants import Merchant
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.settlements import (
    SettlementCancelRequest,
    SettlementDetailResponse,
    SettlementExecuteRequest,
    SettlementFilter,
    SettlementResponse,
    SettlementScheduleRequest,
    SettlementSummaryResponse,
    TreasuryForecastResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.settlements.liquidity import TreasuryLiquidityForecaster
from app.settlements.service import SettlementService

router = APIRouter(prefix="/settlements", tags=["Settlement Processing"])

_PRIVILEGED_SETTLEMENT_READ_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.AUDITOR.value,
    }
)


def _resolve_merchant_scope(
    db: Session,
    principal: AuthPrincipal,
    requested_merchant_id: str | None,
) -> str | None:
    """Restrict non-privileged callers (merchants) to their own merchant IDs."""
    if any(role in _PRIVILEGED_SETTLEMENT_READ_ROLES for role in principal.roles):
        return requested_merchant_id

    owned_ids = list(
        db.execute(
            select(Merchant.id).where(
                Merchant.owner_user_id == principal.user.id,
                Merchant.is_deleted.is_(False),
            )
        ).scalars().all()
    )
    if requested_merchant_id is not None:
        if requested_merchant_id not in owned_ids:
            raise AuthorizationError(
                "You do not have permission to view settlements for another merchant.",
                details={"merchant_id": requested_merchant_id},
            )
        return requested_merchant_id

    return owned_ids[0] if owned_ids else "__no_owned_merchant__"


@router.post(
    "/schedule",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[SettlementDetailResponse],
)
def schedule_settlement(
    payload: SettlementScheduleRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[SettlementDetailResponse]:
    """Schedule a settlement batch of eligible unsettled transactions."""
    detail = SettlementService(db).schedule_settlement(payload, commit=True)
    return SuccessResponse(
        message="Settlement batch scheduled.",
        data=detail,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=PaginatedResponse[SettlementResponse])
def list_settlements(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    merchant_id: str | None = Query(default=None),
    status_filter: SettlementStatus | None = Query(default=None, alias="status"),
    currency: Currency | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SettlementResponse]:
    """List settlement batches with optional role-scoped filtering."""
    scoped_merchant_id = _resolve_merchant_scope(db, principal, merchant_id)
    pagination = PaginationParams(page=page, page_size=page_size)
    rows, total = SettlementService(db).list_settlements(
        offset=pagination.offset,
        limit=pagination.page_size,
        filters=SettlementFilter(
            merchant_id=scoped_merchant_id,
            status=status_filter,
            currency=currency,
        ),
    )
    return PaginatedResponse(
        items=[SettlementResponse.model_validate(row) for row in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/summary", response_model=SuccessResponse[SettlementSummaryResponse])
def get_settlement_summary(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[SettlementSummaryResponse]:
    """Aggregate settlement counts and settled volume metrics."""
    scoped_merchant_id = _resolve_merchant_scope(db, principal, merchant_id)
    summary = SettlementService(db).get_summary(merchant_id=scoped_merchant_id)
    return SuccessResponse(
        message="Settlement summary generated.",
        data=summary,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/liquidity-forecast", response_model=SuccessResponse[TreasuryForecastResponse])
def get_liquidity_forecast(
    request: Request,
    reporting_currency: Currency = Query(default=Currency.USD),
    warning_threshold: Decimal = Query(default=Decimal("100000.00"), gt=Decimal("0")),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[TreasuryForecastResponse]:
    """Compute cross-currency settlement obligations and wallet float liquidity coverage."""
    report = TreasuryLiquidityForecaster(db).build_forecast(
        reporting_currency=reporting_currency,
        warning_obligation_threshold=warning_threshold,
    )
    return SuccessResponse(
        message="Treasury liquidity forecast generated.",
        data=TreasuryForecastResponse.model_validate(asdict(report)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/{settlement_id}", response_model=SuccessResponse[SettlementDetailResponse])
def get_settlement(
    settlement_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[SettlementDetailResponse]:
    """Retrieve a single settlement batch along with its transaction items."""
    is_privileged = any(role in _PRIVILEGED_SETTLEMENT_READ_ROLES for role in principal.roles)
    svc = SettlementService(db)
    if is_privileged:
        detail = svc.get_settlement(settlement_id)
    else:
        owned_ids = set(
            db.execute(
                select(Merchant.id).where(
                    Merchant.owner_user_id == principal.user.id,
                    Merchant.is_deleted.is_(False),
                )
            ).scalars().all()
        )
        detail = svc.get_settlement(settlement_id)
        if detail.merchant_id not in owned_ids:
            raise AuthorizationError(
                "You do not have permission to view another merchant's settlement.",
                details={"settlement_id": settlement_id},
            )
    return SuccessResponse(
        message="Settlement retrieved.",
        data=detail,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/{settlement_id}/execute", response_model=SuccessResponse[SettlementDetailResponse])
def execute_settlement(
    settlement_id: str,
    payload: SettlementExecuteRequest | None = None,
    request: Request = None,  # type: ignore[assignment]
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[SettlementDetailResponse]:
    """Execute simulated payout processing for a scheduled settlement batch."""
    detail = SettlementService(db).execute_settlement(
        settlement_id,
        payload=payload,
        commit=True,
    )
    return SuccessResponse(
        message=f"Settlement payout {detail.status.value}.",
        data=detail,
        request_id=getattr(request.state, "request_id", None) if request else None,
    )


@router.post("/{settlement_id}/retry", response_model=SuccessResponse[SettlementDetailResponse])
def retry_settlement(
    settlement_id: str,
    payload: SettlementExecuteRequest | None = None,
    request: Request = None,  # type: ignore[assignment]
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[SettlementDetailResponse]:
    """Retry payout execution for a failed settlement batch."""
    detail = SettlementService(db).retry_settlement(
        settlement_id,
        payload=payload,
        commit=True,
    )
    return SuccessResponse(
        message=f"Settlement retry completed with status {detail.status.value}.",
        data=detail,
        request_id=getattr(request.state, "request_id", None) if request else None,
    )


@router.post("/{settlement_id}/cancel", response_model=SuccessResponse[SettlementDetailResponse])
def cancel_settlement(
    settlement_id: str,
    payload: SettlementCancelRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[SettlementDetailResponse]:
    """Cancel a scheduled/failed settlement batch and release its transactions."""
    detail = SettlementService(db).cancel_settlement(
        settlement_id,
        reason=payload.reason,
        commit=True,
    )
    return SuccessResponse(
        message="Settlement cancelled and included transactions released.",
        data=detail,
        request_id=getattr(request.state, "request_id", None),
    )
