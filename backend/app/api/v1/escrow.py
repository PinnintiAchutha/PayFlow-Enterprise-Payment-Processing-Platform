"""Marketplace multi-party split payment & escrow management REST endpoints."""

import threading
from dataclasses import asdict

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.constants import Currency, UserRole
from app.core.database import get_db
from app.core.exceptions import AuthorizationError
from app.payments.escrow import MarketplaceEscrowEngine, MarketplaceEscrowOrder, SplitRuleInput
from app.repositories.users_merchants import MerchantRepository
from app.schemas.common import SuccessResponse
from app.schemas.escrow import (
    EscrowAllocationResponse,
    EscrowClawbackRequest,
    EscrowCreateRequest,
    EscrowFreezeRequest,
    EscrowMovementResponse,
    EscrowReleaseRequest,
    MarketplaceEscrowOrderResponse,
    RecipientEscrowSummaryResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/escrow", tags=["Marketplace Escrow & Splits"])

_ESCROW_LOCK = threading.Lock()
_ESCROW_ENGINE = MarketplaceEscrowEngine()

_PRIVILEGED_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.RISK_ANALYST.value,
        UserRole.AUDITOR.value,
    }
)


def reset_escrow_for_tests() -> None:
    """Reset in-memory escrow store cleanly between integration test runs."""
    global _ESCROW_ENGINE
    with _ESCROW_LOCK:
        _ESCROW_ENGINE = MarketplaceEscrowEngine()


def _serialize_order(order: MarketplaceEscrowOrder) -> MarketplaceEscrowOrderResponse:
    return MarketplaceEscrowOrderResponse(
        escrow_reference=order.escrow_reference,
        payment_reference=order.payment_reference,
        currency=order.currency,
        gross_amount=order.gross_amount,
        total_held=order.total_held,
        total_released=order.total_released,
        total_clawed_back=order.total_clawed_back,
        status=order.status,
        allocations=[
            EscrowAllocationResponse(
                allocation_reference=alloc.allocation_reference,
                recipient_merchant_id=alloc.recipient_merchant_id,
                role=alloc.role,
                weight_bps=alloc.weight_bps,
                initial_amount=alloc.initial_amount,
                released_amount=alloc.released_amount,
                clawed_back_amount=alloc.clawed_back_amount,
                remaining_held=alloc.remaining_held,
            )
            for alloc in order.allocations
        ],
        movements=[
            EscrowMovementResponse.model_validate(asdict(mv))
            for mv in order.movements
        ],
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


@router.post(
    "/split-orders",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[MarketplaceEscrowOrderResponse],
)
def create_split_escrow_order(
    payload: EscrowCreateRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_INITIATE)),
) -> SuccessResponse[MarketplaceEscrowOrderResponse]:
    """Create a multi-party split payment order held in escrow."""
    rules = [
        SplitRuleInput(
            recipient_merchant_id=s.recipient_merchant_id,
            role=s.role,
            weight_bps=s.weight_bps,
        )
        for s in payload.splits
    ]
    with _ESCROW_LOCK:
        order = _ESCROW_ENGINE.create_split_escrow(
            payment_reference=payload.payment_reference,
            gross_amount=payload.gross_amount,
            currency=payload.currency,
            splits=rules,
        )
    return SuccessResponse(
        message="Marketplace split escrow order created.",
        data=_serialize_order(order),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/split-orders", response_model=SuccessResponse[list[MarketplaceEscrowOrderResponse]])
def list_split_escrow_orders(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[MarketplaceEscrowOrderResponse]]:
    """List split escrow orders scoped to caller permissions."""
    if not (principal.roles & _PRIVILEGED_ROLES):
        owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
        if merchant_id is not None and merchant_id not in owned_ids:
            raise AuthorizationError("Cannot view escrow orders for another merchant.")
        with _ESCROW_LOCK:
            orders = _ESCROW_ENGINE.list_orders(merchant_id=merchant_id)
        if merchant_id is None:
            orders = [
                o
                for o in orders
                if any(a.recipient_merchant_id in owned_ids for a in o.allocations)
            ]
    else:
        with _ESCROW_LOCK:
            orders = _ESCROW_ENGINE.list_orders(merchant_id=merchant_id)

    return SuccessResponse(
        message="Escrow orders retrieved.",
        data=[_serialize_order(o) for o in orders],
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/split-orders/{escrow_reference}",
    response_model=SuccessResponse[MarketplaceEscrowOrderResponse],
)
def get_split_escrow_order(
    escrow_reference: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MarketplaceEscrowOrderResponse]:
    """Retrieve a single marketplace split escrow order."""
    with _ESCROW_LOCK:
        order = _ESCROW_ENGINE.get_order(escrow_reference)
    if not (principal.roles & _PRIVILEGED_ROLES):
        owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
        if not any(a.recipient_merchant_id in owned_ids for a in order.allocations):
            raise AuthorizationError("You are not a participant on this escrow order.")

    return SuccessResponse(
        message="Escrow order retrieved.",
        data=_serialize_order(order),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/split-orders/{escrow_reference}/release",
    response_model=SuccessResponse[MarketplaceEscrowOrderResponse],
)
def release_escrow_order(
    escrow_reference: str,
    payload: EscrowReleaseRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
) -> SuccessResponse[MarketplaceEscrowOrderResponse]:
    """Release partial or full escrow hold proportionally to recipients."""
    with _ESCROW_LOCK:
        order = _ESCROW_ENGINE.release_funds(
            escrow_reference,
            amount=payload.amount,
            notes=payload.notes,
        )
    return SuccessResponse(
        message="Escrow funds released.",
        data=_serialize_order(order),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/split-orders/{escrow_reference}/freeze",
    response_model=SuccessResponse[MarketplaceEscrowOrderResponse],
)
def freeze_escrow_order(
    escrow_reference: str,
    payload: EscrowFreezeRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_INVESTIGATE)),
) -> SuccessResponse[MarketplaceEscrowOrderResponse]:
    """Freeze remaining escrow hold during dispute or compliance investigation."""
    with _ESCROW_LOCK:
        order = _ESCROW_ENGINE.freeze_for_dispute(escrow_reference, reason=payload.reason)
    return SuccessResponse(
        message="Escrow frozen pending review.",
        data=_serialize_order(order),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/split-orders/{escrow_reference}/unfreeze",
    response_model=SuccessResponse[MarketplaceEscrowOrderResponse],
)
def unfreeze_escrow_order(
    escrow_reference: str,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_INVESTIGATE)),
) -> SuccessResponse[MarketplaceEscrowOrderResponse]:
    """Lift a dispute freeze and restore escrow releasability."""
    with _ESCROW_LOCK:
        order = _ESCROW_ENGINE.unfreeze_escrow(escrow_reference)
    return SuccessResponse(
        message="Escrow unfrozen.",
        data=_serialize_order(order),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/split-orders/{escrow_reference}/clawback",
    response_model=SuccessResponse[MarketplaceEscrowOrderResponse],
)
def clawback_escrow_order(
    escrow_reference: str,
    payload: EscrowClawbackRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
) -> SuccessResponse[MarketplaceEscrowOrderResponse]:
    """Reclaim unreleased split funds proportionally to cover a refund."""
    with _ESCROW_LOCK:
        order = _ESCROW_ENGINE.clawback_for_refund(
            escrow_reference,
            refund_amount=payload.refund_amount,
            reason=payload.reason,
        )
    return SuccessResponse(
        message="Escrow refund clawback executed.",
        data=_serialize_order(order),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/recipients/{merchant_id}/balance",
    response_model=SuccessResponse[RecipientEscrowSummaryResponse],
)
def get_recipient_escrow_balance(
    merchant_id: str,
    request: Request,
    currency: Currency = Query(default=Currency.USD),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[RecipientEscrowSummaryResponse]:
    """Aggregate held, released, and clawed-back escrow totals for a recipient merchant."""
    if not (principal.roles & _PRIVILEGED_ROLES):
        owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
        if merchant_id not in owned_ids:
            raise AuthorizationError("Cannot inspect escrow summary for another merchant.")

    with _ESCROW_LOCK:
        summary = _ESCROW_ENGINE.get_recipient_summary(
            recipient_merchant_id=merchant_id,
            currency=currency,
        )
    return SuccessResponse(
        message="Recipient escrow balance retrieved.",
        data=RecipientEscrowSummaryResponse.model_validate(asdict(summary)),
        request_id=getattr(request.state, "request_id", None),
    )
