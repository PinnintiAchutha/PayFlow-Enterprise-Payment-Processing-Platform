"""Pydantic schemas for hosted payment links and QR checkout redemptions."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from app.core.constants import Currency
from app.core.money import to_decimal
from app.payments.payment_links import PaymentLinkStatus
from app.schemas.common import PayFlowBaseSchema


class PaymentLinkCreateRequest(PayFlowBaseSchema):
    """Create a hosted payment link for customer checkout."""

    merchant_id: str = Field(..., min_length=4, max_length=36)
    title: str = Field(..., min_length=2, max_length=140)
    description: str = Field(default="", max_length=500)
    amount: Decimal = Field(..., gt=Decimal("0"))
    currency: Currency = Currency.USD
    allow_custom_tip: bool = False
    max_redemptions: int = Field(default=1, ge=1, le=10000)
    ttl_hours: int = Field(default=72, ge=1, le=8760)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_amount(cls, value: Any) -> Decimal:
        """Disallow raw float amounts before Pydantic coercion."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class PaymentLinkRedeemRequest(PayFlowBaseSchema):
    """Redeem a shareable payment link with optional tip."""

    tip_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))

    @field_validator("tip_amount", mode="before")
    @classmethod
    def reject_float_tip(cls, value: Any) -> Decimal:
        """Disallow raw float tip amounts."""
        if isinstance(value, float):
            raise ValueError("Tip amount must be provided as Decimal or string.")
        return to_decimal(value)


class PaymentLinkResponse(PayFlowBaseSchema):
    """Serialized hosted payment link metadata."""

    link_reference: str
    merchant_id: str
    created_by_user_id: str
    title: str
    description: str
    amount: Decimal
    currency: Currency
    allow_custom_tip: bool
    max_redemptions: int
    redemption_count: int
    status: PaymentLinkStatus
    expires_at: datetime
    checkout_url: str
    qr_payload_uri: str
    redeemed_payment_refs: list[str]
    created_at: datetime
    updated_at: datetime


class LinkRedemptionReceiptResponse(PayFlowBaseSchema):
    """Receipt returned after redeeming an active payment link."""

    link_reference: str
    payment_reference: str
    base_amount: Decimal
    tip_amount: Decimal
    total_charged: Decimal
    currency: Currency
    remaining_redemptions: int
    redeemed_at: datetime
