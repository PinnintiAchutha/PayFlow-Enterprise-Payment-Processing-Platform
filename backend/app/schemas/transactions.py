"""Pydantic schemas for transaction tracking, filtering, status updates, and summaries."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from app.core.constants import Currency, ReconciliationStatus, TransactionStatus, TransactionType
from app.core.money import to_decimal
from app.schemas.common import PayFlowBaseSchema


class TransactionCreateRequest(PayFlowBaseSchema):
    """Administrative or system transaction creation request (e.g., adjustment or fee)."""

    merchant_id: str | None = Field(default=None, max_length=36)
    customer_user_id: str | None = Field(default=None, max_length=36)
    transaction_type: TransactionType = TransactionType.ADJUSTMENT
    amount: Decimal = Field(..., gt=Decimal("0"))
    fee_amount: Decimal = Field(default=Decimal("0.0000"), ge=Decimal("0"))
    currency: Currency = Currency.USD
    notes: str | None = Field(default=None, max_length=255)

    @field_validator("amount", "fee_amount", mode="before")
    @classmethod
    def reject_floats(cls, value: Any) -> Decimal:
        """Reject float inputs for financial fields."""
        if isinstance(value, float):
            raise ValueError("Monetary values must be provided as Decimal or string.")
        return to_decimal(value)


class TransactionStatusUpdateRequest(PayFlowBaseSchema):
    """Request to update a transaction's processing or reconciliation status."""

    status: TransactionStatus | None = None
    reconciliation_status: ReconciliationStatus | None = None
    notes: str | None = Field(default=None, max_length=255)


class TransactionResponse(PayFlowBaseSchema):
    """Serialized financial transaction view."""

    id: str
    transaction_reference: str
    payment_id: str | None = None
    merchant_id: str | None = None
    customer_user_id: str | None = None
    transaction_type: str
    status: str
    amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    currency: str
    gateway_reference: str | None = None
    reconciliation_status: str
    settled: bool
    notes: str | None = None
    created_at: datetime


class TransactionSummaryResponse(PayFlowBaseSchema):
    """Aggregated transaction volume and counts."""

    total_count: int
    completed_count: int
    failed_count: int
    pending_count: int
    total_gross_amount: Decimal
    total_fee_amount: Decimal
    total_net_amount: Decimal
