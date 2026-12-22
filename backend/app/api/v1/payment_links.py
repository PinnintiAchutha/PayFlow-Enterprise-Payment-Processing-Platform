"""Hosted Payment Links creation, checkout redemption, and deactivation REST endpoints."""

import threading
from dataclasses import asdict

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.core.database import get_db
from app.core.exceptions import AuthorizationError
from app.payments.payment_links import PaymentLinkManager, PaymentLinkStatus
from app.repositories.users_merchants import MerchantRepository
from app.schemas.common import SuccessResponse
from app.schemas.payment_links import (
    LinkRedemptionReceiptResponse,
    PaymentLinkCreateRequest,
    PaymentLinkRedeemRequest,
    PaymentLinkResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/payment-links", tags=["Hosted Payment Links"])

_LINKS_LOCK = threading.Lock()
_LINK_MANAGER = PaymentLinkManager()

_PRIVILEGED_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.AUDITOR.value,
    }
)


def reset_payment_links_for_tests() -> None:
    """Reset in-memory payment link store cleanly between test runs."""
    global _LINK_MANAGER
    with _LINKS_LOCK:
        _LINK_MANAGER = PaymentLinkManager()


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[PaymentLinkResponse],
)
def create_payment_link(
    payload: PaymentLinkCreateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_WRITE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[PaymentLinkResponse]:
    """Create a shareable hosted payment link scoped to an owned verified merchant."""
    merchant = MerchantRepository(db).get_or_404(payload.merchant_id, resource_name="Merchant")
    if (
        not (principal.roles & _PRIVILEGED_ROLES)
        and merchant.owner_user_id != principal.user.id
    ):
        raise AuthorizationError("Cannot create payment link for another merchant.")

    with _LINKS_LOCK:
        link = _LINK_MANAGER.create_link(
            merchant_id=merchant.id,
            created_by_user_id=principal.user.id,
            title=payload.title,
            description=payload.description,
            amount=payload.amount,
            currency=payload.currency,
            allow_custom_tip=payload.allow_custom_tip,
            max_redemptions=payload.max_redemptions,
            ttl_hours=payload.ttl_hours,
        )
    return SuccessResponse(
        message="Payment link created.",
        data=PaymentLinkResponse.model_validate(asdict(link)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=SuccessResponse[list[PaymentLinkResponse]])
def list_payment_links(
    request: Request,
    merchant_id: str | None = Query(default=None),
    status_filter: PaymentLinkStatus | None = Query(default=None, alias="status"),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[PaymentLinkResponse]]:
    """List hosted payment links visible to the caller."""
    if not (principal.roles & _PRIVILEGED_ROLES):
        owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
        if merchant_id is not None and merchant_id not in owned_ids:
            raise AuthorizationError("Cannot inspect payment links for another merchant.")
        with _LINKS_LOCK:
            links = _LINK_MANAGER.list_links(merchant_id=merchant_id, status=status_filter)
        if merchant_id is None:
            links = [item for item in links if item.merchant_id in owned_ids]
    else:
        with _LINKS_LOCK:
            links = _LINK_MANAGER.list_links(merchant_id=merchant_id, status=status_filter)

    return SuccessResponse(
        message="Payment links retrieved.",
        data=[PaymentLinkResponse.model_validate(asdict(item)) for item in links],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{link_reference}/redeem",
    response_model=SuccessResponse[LinkRedemptionReceiptResponse],
)
def redeem_payment_link(
    link_reference: str,
    payload: PaymentLinkRedeemRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_INITIATE)),
) -> SuccessResponse[LinkRedemptionReceiptResponse]:
    """Redeem an active hosted payment link slot."""
    with _LINKS_LOCK:
        receipt = _LINK_MANAGER.redeem_link(
            link_reference,
            tip_amount=payload.tip_amount,
        )
    return SuccessResponse(
        message="Payment link redeemed.",
        data=LinkRedemptionReceiptResponse.model_validate(asdict(receipt)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{link_reference}/deactivate",
    response_model=SuccessResponse[PaymentLinkResponse],
)
def deactivate_payment_link(
    link_reference: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_WRITE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[PaymentLinkResponse]:
    """Deactivate an owned active payment link."""
    with _LINKS_LOCK:
        link = _LINK_MANAGER.get_link(link_reference)
        if not (principal.roles & _PRIVILEGED_ROLES):
            owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
            if link.merchant_id not in owned_ids:
                raise AuthorizationError("Cannot deactivate another merchant's link.")
        updated = _LINK_MANAGER.deactivate_link(link_reference)
    return SuccessResponse(
        message="Payment link deactivated.",
        data=PaymentLinkResponse.model_validate(asdict(updated)),
        request_id=getattr(request.state, "request_id", None),
    )
