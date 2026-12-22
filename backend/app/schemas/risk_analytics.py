"""Pydantic schemas for settlement aging, chargeback monitoring, underwriting & wallet FX."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from app.core.constants import Currency
from app.core.money import to_decimal
from app.schemas.common import PayFlowBaseSchema


class UnsettledReceivableInput(PayFlowBaseSchema):
    """Unsettled receivable record input for aging bucket classification."""

    reference_id: str = Field(..., min_length=2, max_length=64)
    merchant_id: str = Field(..., min_length=2, max_length=64)
    amount: Decimal = Field(..., gt=Decimal("0"))
    captured_date: date
    expected_release_date: date | None = None
    is_disputed: bool = False

    @field_validator("amount", mode="before")
    @classmethod
    def reject_aging_float(cls, value: Any) -> Decimal:
        """Disallow raw floats on receivable amounts."""
        if isinstance(value, float):
            raise ValueError("Receivable amount must be Decimal or string.")
        return to_decimal(value)


class SettlementAgingRequest(PayFlowBaseSchema):
    """Request to compute settlement aging & weighted DSO exposure."""

    currency: Currency = Currency.USD
    as_of: date | None = None
    sla_cutoff_days: int = Field(default=3, ge=0, le=365)
    items: list[UnsettledReceivableInput] = Field(default_factory=list)


class AgingBucketResponse(PayFlowBaseSchema):
    """Serialized bucket metrics."""

    bucket: str
    item_count: int
    total_amount: Decimal
    disputed_amount: Decimal
    share_percent: Decimal


class SettlementAgingResponse(PayFlowBaseSchema):
    """Settlement receivable aging report."""

    report_reference: str
    as_of_date: date
    currency: str
    total_open_items: int
    total_open_exposure: Decimal
    overdue_exposure: Decimal
    disputed_exposure: Decimal
    weighted_avg_age_days: Decimal
    buckets: list[AgingBucketResponse]
    overdue_references: list[str]
    generated_at: datetime


class ChargebackEventInput(PayFlowBaseSchema):
    """Chargeback event sample for monthly network monitoring check."""

    dispute_reference: str = Field(..., min_length=2, max_length=64)
    reason_code: str = Field(..., min_length=2, max_length=16)
    amount: Decimal = Field(..., gt=Decimal("0"))
    is_fraud_coded: bool = False

    @field_validator("amount", mode="before")
    @classmethod
    def reject_cb_float(cls, value: Any) -> Decimal:
        """Disallow raw floats on dispute amounts."""
        if isinstance(value, float):
            raise ValueError("Chargeback amount must be Decimal or string.")
        return to_decimal(value)


class ChargebackMonitoringRequest(PayFlowBaseSchema):
    """Monthly merchant card-scheme chargeback ratio evaluation request."""

    merchant_id: str = Field(..., min_length=2, max_length=64)
    currency: Currency = Currency.USD
    total_sales_count: int = Field(..., ge=0)
    total_sales_volume: Decimal = Field(..., ge=Decimal("0"))
    disputes: list[ChargebackEventInput] = Field(default_factory=list)

    @field_validator("total_sales_volume", mode="before")
    @classmethod
    def reject_sales_vol_float(cls, value: Any) -> Decimal:
        """Disallow raw floats on total sales volume."""
        if isinstance(value, float):
            raise ValueError("Sales volume must be Decimal or string.")
        return to_decimal(value)


class ReasonCodeBreakdownResponse(PayFlowBaseSchema):
    """Grouped chargeback breakdown by reason code."""

    reason_code: str
    network: str
    description: str
    dispute_count: int
    total_amount: Decimal


class ChargebackMonitoringResponse(PayFlowBaseSchema):
    """Monthly chargeback program risk assessment output."""

    report_reference: str
    merchant_id: str
    currency: str
    total_sales_count: int
    total_sales_volume: Decimal
    dispute_count: int
    dispute_volume: Decimal
    dispute_count_bps: Decimal
    dispute_volume_bps: Decimal
    fraud_share_percent: Decimal
    monitoring_tier: str
    estimated_network_fee_penalty: Decimal
    recommended_actions: list[str]
    reason_breakdown: list[ReasonCodeBreakdownResponse]
    evaluated_at: datetime


class MerchantUnderwritingRequest(PayFlowBaseSchema):
    """Merchant underwriting scorecard input."""

    merchant_id: str = Field(..., min_length=2, max_length=64)
    mcc_code: str = Field(..., min_length=4, max_length=8)
    country_code: str = Field(default="US", min_length=2, max_length=2)
    months_in_operation: int = Field(..., ge=0, le=1200)
    projected_monthly_volume: Decimal = Field(..., ge=Decimal("0"))
    average_ticket_amount: Decimal = Field(..., gt=Decimal("0"))
    prior_chargeback_bps: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    kyc_documents_verified: bool = True
    beneficial_owner_verified: bool = True
    currency: Currency = Currency.USD

    @field_validator(
        "projected_monthly_volume",
        "average_ticket_amount",
        "prior_chargeback_bps",
        mode="before",
    )
    @classmethod
    def reject_uw_floats(cls, value: Any) -> Decimal:
        """Disallow raw floats on underwriting monetary inputs."""
        if isinstance(value, float):
            raise ValueError("Underwriting figures must be Decimal or string.")
        return to_decimal(value)


class MerchantUnderwritingResponse(PayFlowBaseSchema):
    """Underwriting decision, settlement delay, and reserve ratio response."""

    assessment_reference: str
    merchant_id: str
    risk_score: int
    risk_band: str
    decision: str
    recommended_settlement_delay_days: int
    recommended_reserve_percent: Decimal
    recommended_single_ticket_cap: Decimal
    currency: str
    rationale: list[str]
    assessed_at: datetime


class WalletFXQuoteLockRequest(PayFlowBaseSchema):
    """Request a short-lived FX conversion lock between two user-owned wallets."""

    source_wallet_id: str = Field(..., min_length=10, max_length=36)
    target_wallet_id: str = Field(..., min_length=10, max_length=36)
    source_amount: Decimal = Field(..., gt=Decimal("0"))
    spread_bps: int | None = Field(default=None, ge=0, le=2000)
    min_target_amount: Decimal | None = Field(default=None, gt=Decimal("0"))

    @field_validator("source_amount", "min_target_amount", mode="before")
    @classmethod
    def reject_wfx_floats(cls, value: Any) -> Decimal | None:
        """Disallow floats on wallet FX conversion amounts."""
        if value is None:
            return None
        if isinstance(value, float):
            raise ValueError("Wallet FX amounts must be Decimal or string.")
        return to_decimal(value)


class WalletFXQuoteLockResponse(PayFlowBaseSchema):
    """Locked multi-currency wallet FX quote."""

    quote_reference: str
    source_wallet_id: str
    target_wallet_id: str
    source_currency: str
    target_currency: str
    source_amount: Decimal
    applied_rate: Decimal
    fx_fee_target_amount: Decimal
    net_converted_amount: Decimal
    min_target_amount: Decimal
    expires_at: datetime


class WalletFXExecuteRequest(PayFlowBaseSchema):
    """Execute a previously locked wallet FX quote."""

    quote_reference: str = Field(..., min_length=4, max_length=64)


class WalletFXConversionReceiptResponse(PayFlowBaseSchema):
    """Completed multi-currency wallet FX conversion receipt."""

    conversion_reference: str
    quote_reference: str
    source_wallet_id: str
    target_wallet_id: str
    source_currency: str
    target_currency: str
    debited_source_amount: Decimal
    credited_target_amount: Decimal
    fx_fee_target_amount: Decimal
    applied_rate: Decimal
    executed_at: datetime
