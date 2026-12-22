"""Pydantic schemas for settlement scheduling, execution, retries, and summaries."""

from datetime import datetime
from decimal import Decimal

from pydantic import Field

from app.core.constants import Currency, SettlementStatus
from app.schemas.common import PayFlowBaseSchema


class SettlementScheduleRequest(PayFlowBaseSchema):
    """Payload to generate a settlement batch from eligible unsettled transactions."""

    merchant_id: str
    currency: Currency = Currency.USD
    scheduled_for: datetime | None = None
    cutoff_at: datetime | None = None


class SettlementExecuteRequest(PayFlowBaseSchema):
    """Payload to trigger simulated payout execution for a scheduled/retrying batch."""

    simulate_outcome: str | None = Field(
        default=None,
        description="Optional deterministic QA hook ('success' or 'fail').",
    )
    failure_reason: str | None = Field(default=None, max_length=255)


class SettlementCancelRequest(PayFlowBaseSchema):
    """Payload to cancel a scheduled settlement batch and release its items."""

    reason: str = Field(min_length=5, max_length=255)


class SettlementItemResponse(PayFlowBaseSchema):
    """Serialized settlement batch line item."""

    id: str
    settlement_id: str
    transaction_id: str
    amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    created_at: datetime


class SettlementResponse(PayFlowBaseSchema):
    """Summary representation of a merchant settlement batch."""

    id: str
    settlement_reference: str
    merchant_id: str
    currency: Currency
    gross_amount: Decimal
    fee_amount: Decimal
    refund_deductions: Decimal
    net_payout_amount: Decimal
    status: SettlementStatus
    scheduled_for: datetime
    settled_at: datetime | None = None
    payout_reference: str | None = None
    failure_reason: str | None = None
    retry_count: int
    created_at: datetime
    updated_at: datetime


class SettlementDetailResponse(SettlementResponse):
    """Detailed settlement batch response including underlying line items."""

    items: list[SettlementItemResponse] = Field(default_factory=list)


class SettlementFilter(PayFlowBaseSchema):
    """Query filters for settlement batch listing."""

    merchant_id: str | None = None
    status: SettlementStatus | None = None
    currency: Currency | None = None


class SettlementSummaryResponse(PayFlowBaseSchema):
    """Aggregate settlement batch counts and settled financial totals."""

    total_batches: int
    scheduled_batches: int
    processing_batches: int
    settled_batches: int
    failed_batches: int
    retrying_batches: int
    cancelled_batches: int
    total_gross_settled: Decimal
    total_fees_settled: Decimal
    total_refund_deductions: Decimal
    total_net_payouts: Decimal


class CurrencyLiquidityPositionResponse(PayFlowBaseSchema):
    """Single-currency clearing obligation and wallet float exposure."""

    currency: Currency
    scheduled_settlement_obligations: Decimal
    unsettled_accrued_net: Decimal
    active_wallet_float: Decimal
    total_obligations: Decimal
    net_buffer_ratio_percent: Decimal


class TreasuryForecastResponse(PayFlowBaseSchema):
    """Consolidated multi-currency treasury forecast converted to reporting currency."""

    reporting_currency: Currency
    total_obligations_reporting: Decimal
    total_wallet_float_reporting: Decimal
    currencies_with_exposure: int
    positions: list[CurrencyLiquidityPositionResponse]
    alerts: list[str]
