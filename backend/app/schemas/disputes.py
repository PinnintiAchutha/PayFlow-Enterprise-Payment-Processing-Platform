"""Pydantic schemas for chargeback disputes, representment evidence, and ratio monitoring."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from app.core.constants import Currency
from app.core.money import to_decimal
from app.fraud.disputes import DisputeReasonCode, DisputeStatus
from app.schemas.common import PayFlowBaseSchema


class DisputeOpenRequest(PayFlowBaseSchema):
    """Request to open a simulated payment dispute against a captured payment."""

    payment_reference: str = Field(..., min_length=4, max_length=64)
    disputed_amount: Decimal = Field(..., gt=Decimal("0"))
    reason_code: DisputeReasonCode

    @field_validator("disputed_amount", mode="before")
    @classmethod
    def reject_float_amount(cls, value: Any) -> Decimal:
        """Disallow raw float amounts before Pydantic coercion."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as string or Decimal, never float.")
        return to_decimal(value)


class DisputeEvidenceRequest(PayFlowBaseSchema):
    """Merchant representment evidence submission."""

    evidence_type: str = Field(
        default="delivery_proof",
        min_length=2,
        max_length=50,
    )
    summary: str = Field(..., min_length=3, max_length=500)


class DisputeResolveRequest(PayFlowBaseSchema):
    """Adjudication outcome for an open or reviewed dispute."""

    outcome: DisputeStatus
    notes: str = Field(..., min_length=3, max_length=500)


class DisputeEvidenceResponse(PayFlowBaseSchema):
    """Serialized evidence item attached to a dispute."""

    evidence_reference: str
    evidence_type: str
    summary: str
    submitted_by: str
    submitted_at: datetime


class DisputeCaseResponse(PayFlowBaseSchema):
    """Serialized simulated dispute case."""

    dispute_reference: str
    payment_reference: str
    merchant_id: str
    customer_user_id: str
    currency: Currency
    disputed_amount: Decimal
    dispute_fee: Decimal
    reason_code: DisputeReasonCode
    status: DisputeStatus
    opened_at: datetime
    due_at: datetime
    resolved_at: datetime | None = None
    resolution_notes: str | None = None
    evidence_items: list[DisputeEvidenceResponse] = Field(default_factory=list)


class MerchantDisputeRatioResponse(PayFlowBaseSchema):
    """Merchant dispute-to-capture compliance monitoring summary."""

    merchant_id: str
    total_captured_payments: int
    total_disputes: int
    won_disputes: int
    lost_disputes: int
    open_disputes: int
    dispute_rate_percent: Decimal
    monitoring_threshold_exceeded: bool
    total_lost_principal: Decimal
    total_dispute_fees_charged: Decimal
