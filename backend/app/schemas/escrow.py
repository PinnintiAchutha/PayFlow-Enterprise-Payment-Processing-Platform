"""Pydantic schemas for marketplace multi-party split payments and escrow operations."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator

from app.core.constants import Currency
from app.core.money import to_decimal
from app.payments.escrow import EscrowStatus
from app.schemas.common import PayFlowBaseSchema


class SplitRuleSchema(PayFlowBaseSchema):
    """Recipient basis-point allocation input within a marketplace split order."""

    recipient_merchant_id: str = Field(..., min_length=2, max_length=64)
    role: Literal["seller", "platform_fee", "referrer", "shipping_partner"]
    weight_bps: int = Field(..., gt=0, le=10000)


class EscrowCreateRequest(PayFlowBaseSchema):
    """Create a multi-party split payment held in escrow."""

    payment_reference: str = Field(..., min_length=4, max_length=64)
    gross_amount: Decimal = Field(..., gt=Decimal("0"))
    currency: Currency = Currency.USD
    splits: list[SplitRuleSchema] = Field(..., min_length=1, max_length=20)

    @field_validator("gross_amount", mode="before")
    @classmethod
    def reject_float_gross(cls, value: Any) -> Decimal:
        """Disallow raw float amounts before Pydantic coercion."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class EscrowReleaseRequest(PayFlowBaseSchema):
    """Release partial or full held funds from escrow."""

    amount: Decimal | None = Field(default=None, gt=Decimal("0"))
    notes: str = Field(default="Milestone disbursement released.", min_length=2, max_length=255)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_release(cls, value: Any) -> Decimal | None:
        """Disallow raw float amounts."""
        if value is None:
            return None
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class EscrowFreezeRequest(PayFlowBaseSchema):
    """Freeze held escrow due to dispute or compliance review."""

    reason: str = Field(..., min_length=3, max_length=255)


class EscrowClawbackRequest(PayFlowBaseSchema):
    """Reclaim held escrow funds proportionally to cover a refund."""

    refund_amount: Decimal = Field(..., gt=Decimal("0"))
    reason: str = Field(default="Proportional refund clawback", min_length=2, max_length=255)

    @field_validator("refund_amount", mode="before")
    @classmethod
    def reject_float_clawback(cls, value: Any) -> Decimal:
        """Disallow raw float amounts."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class EscrowAllocationResponse(PayFlowBaseSchema):
    """Per-recipient split entitlement inside an escrow order."""

    allocation_reference: str
    recipient_merchant_id: str
    role: str
    weight_bps: int
    initial_amount: Decimal
    released_amount: Decimal
    clawed_back_amount: Decimal
    remaining_held: Decimal


class EscrowMovementResponse(PayFlowBaseSchema):
    """Movement log row within an escrow order."""

    movement_reference: str
    movement_type: str
    amount: Decimal
    currency: Currency
    recipient_merchant_id: str | None = None
    notes: str
    created_at: datetime


class MarketplaceEscrowOrderResponse(PayFlowBaseSchema):
    """Serialized multi-party split escrow order."""

    escrow_reference: str
    payment_reference: str
    currency: Currency
    gross_amount: Decimal
    total_held: Decimal
    total_released: Decimal
    total_clawed_back: Decimal
    status: EscrowStatus
    allocations: list[EscrowAllocationResponse]
    movements: list[EscrowMovementResponse]
    created_at: datetime
    updated_at: datetime


class RecipientEscrowSummaryResponse(PayFlowBaseSchema):
    """Recipient-scoped held vs released balance aggregation."""

    recipient_merchant_id: str
    currency: Currency
    active_orders: int
    total_held_amount: Decimal
    total_released_amount: Decimal
    total_clawed_back_amount: Decimal
