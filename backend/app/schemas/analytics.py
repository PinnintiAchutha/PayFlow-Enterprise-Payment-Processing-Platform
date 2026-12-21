"""Pydantic schemas for PayFlow reporting, time-series analytics, and exports."""

from datetime import date, datetime
from decimal import Decimal

from pydantic import Field

from app.schemas.common import PayFlowBaseSchema


class DailyPaymentPoint(PayFlowBaseSchema):
    """Daily aggregated payment and refund telemetry bucket."""

    report_date: date
    total_payments: int
    successful_payments: int
    failed_payments: int
    gross_volume: Decimal
    fee_revenue: Decimal
    net_volume: Decimal
    refund_count: int
    refund_volume: Decimal
    success_rate_percent: Decimal


class DailyPaymentReportResponse(PayFlowBaseSchema):
    """Daily payment performance report across a requested date range."""

    date_from: date
    date_to: date
    merchant_id: str | None = None
    total_payments: int
    total_gross_volume: Decimal
    total_fee_revenue: Decimal
    total_refund_volume: Decimal
    average_success_rate_percent: Decimal
    days: list[DailyPaymentPoint] = Field(default_factory=list)


class MonthlyTransactionPoint(PayFlowBaseSchema):
    """Monthly transaction volume and net revenue bucket."""

    month: str  # YYYY-MM
    total_transactions: int
    completed_payments_count: int
    payment_gross_volume: Decimal
    fee_volume: Decimal
    refund_volume: Decimal
    settled_payout_volume: Decimal


class MonthlyTransactionReportResponse(PayFlowBaseSchema):
    """Multi-month financial summary report."""

    months_included: int
    merchant_id: str | None = None
    total_transactions: int
    total_payment_volume: Decimal
    total_fee_volume: Decimal
    total_refund_volume: Decimal
    monthly_series: list[MonthlyTransactionPoint] = Field(default_factory=list)


class MerchantPerformanceRow(PayFlowBaseSchema):
    """Individual merchant performance and risk/refund efficiency scorecard."""

    merchant_id: str
    merchant_code: str
    business_name: str
    status: str
    total_payments: int
    successful_payments: int
    failed_payments: int
    success_rate_percent: Decimal
    gross_volume: Decimal
    fee_volume: Decimal
    net_volume: Decimal
    refund_count: int
    refund_volume: Decimal
    refund_rate_percent: Decimal


class MerchantPerformanceReportResponse(PayFlowBaseSchema):
    """Leaderboard and comparative performance report across verified merchants."""

    total_merchants: int
    total_gross_volume: Decimal
    merchants: list[MerchantPerformanceRow] = Field(default_factory=list)


class RefundAnalyticsResponse(PayFlowBaseSchema):
    """Detailed breakdown of full vs partial refunds and review dispositions."""

    merchant_id: str | None = None
    total_refunds: int
    completed_refunds: int
    requested_refunds: int
    rejected_refunds: int
    partial_refunds_count: int
    full_refunds_count: int
    total_refund_amount: Decimal
    average_refund_amount: Decimal
    refund_to_gross_ratio_percent: Decimal


class MethodSuccessMetric(PayFlowBaseSchema):
    """Payment approval efficiency segmented by simulated instrument method."""

    payment_method: str
    total_attempts: int
    successful_attempts: int
    failed_attempts: int
    cancelled_attempts: int
    success_rate_percent: Decimal
    captured_volume: Decimal


class PaymentSuccessRateResponse(PayFlowBaseSchema):
    """Approval funnel breakdown across all payment methods."""

    merchant_id: str | None = None
    overall_attempts: int
    overall_successful: int
    overall_success_rate_percent: Decimal
    by_method: list[MethodSuccessMetric] = Field(default_factory=list)


class ExecutiveReportSnapshot(PayFlowBaseSchema):
    """Consolidated summary used for CSV and PDF regulatory/management exports."""

    generated_at: datetime
    merchant_id: str | None = None
    date_from: date
    date_to: date
    daily_report: DailyPaymentReportResponse
    refund_analytics: RefundAnalyticsResponse
    success_rate: PaymentSuccessRateResponse
