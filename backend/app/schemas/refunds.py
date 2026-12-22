"""Pydantic schemas for full/partial refunds, approvals, and refund analytics."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator

from app.core.constants import RefundStatus
from app.core.money import to_decimal
from app.schemas.common import PayFlowBaseSchema


class RefundCreateRequest(PayFlowBaseSchema):
    """Request to initiate a full or partial refund against a captured payment."""

    payment_id: str = Field(..., min_length=10, max_length=36)
    amount: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="Omit to refund remaining captured balance in full.",
    )
    reason: str = Field(..., min_length=3, max_length=255)
    auto_process: bool = True

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_amount(cls, value: Any) -> Decimal | None:
        """Disallow raw float amounts."""
        if value is None:
            return None
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class RefundReviewRequest(PayFlowBaseSchema):
    """Finance/merchant review decision on a requested refund."""

    decision: Literal["approve", "reject"]
    notes: str | None = Field(default=None, max_length=255)


class RefundResponse(PayFlowBaseSchema):
    """Serialized refund record."""

    id: str
    refund_reference: str
    payment_id: str
    merchant_id: str
    requested_by: str
    approved_by: str | None = None
    amount: Decimal
    currency: str
    is_partial: bool
    status: RefundStatus | str
    reason: str
    gateway_refund_reference: str | None = None
    processed_at: datetime | None = None
    created_at: datetime


class RefundReportResponse(PayFlowBaseSchema):
    """Aggregated refund analytics report."""

    total_refunds: int
    completed_refunds: int
    rejected_refunds: int
    pending_refunds: int
    partial_refund_count: int
    full_refund_count: int
    total_refunded_amount: Decimal
