"""Pydantic schemas for reconciliation runs, discrepancy records, and resolution."""

from datetime import datetime
from decimal import Decimal

from pydantic import Field, model_validator

from app.core.constants import ReconciliationStatus, TransactionStatus
from app.schemas.common import PayFlowBaseSchema


class GatewayRecordInput(PayFlowBaseSchema):
    """Simulated external gateway transaction entry used during reconciliation."""

    payment_reference: str = Field(min_length=3, max_length=64)
    gateway_amount: Decimal = Field(gt=Decimal("0"))
    gateway_status: str = Field(default=TransactionStatus.COMPLETED.value, max_length=32)
    gateway_reference: str | None = Field(default=None, max_length=64)


class ReconciliationRunRequest(PayFlowBaseSchema):
    """Payload to trigger a reconciliation batch over a time period."""

    period_start: datetime
    period_end: datetime
    gateway_records: list[GatewayRecordInput] | None = None
    auto_simulate_gateway: bool = Field(
        default=True,
        description=(
            "When gateway_records is omitted, derive a clean simulated gateway feed "
            "from completed internal records."
        ),
    )

    @model_validator(mode="after")
    def validate_period(self) -> "ReconciliationRunRequest":
        """Ensure period_end is not earlier than period_start."""
        if self.period_end < self.period_start:
            raise ValueError("period_end must be greater than or equal to period_start.")
        return self


class ReconciliationResolveRequest(PayFlowBaseSchema):
    """Payload for resolving a flagged reconciliation discrepancy."""

    resolution_notes: str = Field(min_length=5, max_length=2000)


class ReconciliationRecordResponse(PayFlowBaseSchema):
    """Serialized reconciliation comparison outcome for a payment/transaction."""

    id: str
    batch_id: str
    transaction_id: str | None = None
    payment_reference: str
    internal_amount: Decimal | None = None
    gateway_amount: Decimal | None = None
    status: ReconciliationStatus
    discrepancy_type: str | None = None
    resolution_notes: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime


class ReconciliationBatchResponse(PayFlowBaseSchema):
    """Summary representation of a completed reconciliation batch."""

    id: str
    batch_reference: str
    period_start: datetime
    period_end: datetime
    total_internal_count: int
    total_gateway_count: int
    matched_count: int
    discrepancy_count: int
    status: ReconciliationStatus
    run_by: str | None = None
    created_at: datetime
    updated_at: datetime


class ReconciliationBatchDetailResponse(ReconciliationBatchResponse):
    """Full reconciliation batch including per-record comparison rows."""

    records: list[ReconciliationRecordResponse] = Field(default_factory=list)


class ReconciliationSummaryResponse(PayFlowBaseSchema):
    """Platform-wide reconciliation match and discrepancy metrics."""

    total_batches: int
    matched_batches: int
    discrepancy_batches: int
    resolved_batches: int
    total_records: int
    matched_records: int
    unresolved_discrepancy_records: int
    resolved_discrepancy_records: int
    match_rate_percent: Decimal
