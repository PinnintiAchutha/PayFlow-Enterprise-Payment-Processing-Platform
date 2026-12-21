"""Pydantic schemas for Admin, Merchant, and Customer operational dashboards."""

from datetime import datetime
from decimal import Decimal

from pydantic import Field

from app.schemas.common import PayFlowBaseSchema


class RecentPaymentSummary(PayFlowBaseSchema):
    """Lightweight payment row displayed on dashboard activity tables."""

    id: str
    payment_reference: str
    merchant_id: str
    amount: Decimal
    fee_amount: Decimal
    currency: str
    status: str
    payment_method: str
    created_at: datetime


class RecentFraudAlertSummary(PayFlowBaseSchema):
    """Lightweight fraud alert row for admin dashboard risk queue."""

    id: str
    alert_reference: str
    risk_score: int
    risk_level: str
    status: str
    merchant_id: str | None = None
    created_at: datetime


class MerchantSnapshotSummary(PayFlowBaseSchema):
    """Compact merchant verification and volume overview for admin/merchant views."""

    id: str
    merchant_code: str
    business_name: str
    status: str
    settlement_currency: str
    settlement_schedule: str


class WalletSummaryCard(PayFlowBaseSchema):
    """Wallet card shown on customer and merchant dashboards."""

    id: str
    wallet_reference: str
    wallet_type: str
    currency: str
    status: str
    available_balance: Decimal
    pending_balance: Decimal


class AdminDashboardResponse(PayFlowBaseSchema):
    """Platform-wide executive KPIs, revenue simulation, risk alerts, and monitoring."""

    total_users: int
    active_users: int
    total_merchants: int
    verified_merchants: int
    pending_verification_merchants: int

    total_payments: int
    successful_payments: int
    failed_payments: int
    payment_success_rate_percent: Decimal
    gross_payment_volume: Decimal
    simulated_platform_revenue: Decimal

    total_refunds: int
    completed_refunds: int
    refund_volume: Decimal

    open_fraud_alerts: int
    critical_fraud_alerts: int
    scheduled_settlements: int
    settled_payout_volume: Decimal
    unresolved_reconciliations: int
    unread_notifications: int

    recent_payments: list[RecentPaymentSummary] = Field(default_factory=list)
    recent_fraud_alerts: list[RecentFraudAlertSummary] = Field(default_factory=list)
    pending_merchants: list[MerchantSnapshotSummary] = Field(default_factory=list)


class MerchantDashboardResponse(PayFlowBaseSchema):
    """Merchant-scoped operational metrics, unsettled balance, settlements, and alerts."""

    merchant: MerchantSnapshotSummary | None = None
    owned_merchants_count: int
    total_payments: int
    successful_payments: int
    failed_payments: int
    gross_sales_volume: Decimal
    platform_fees_paid: Decimal
    net_sales_volume: Decimal
    total_refunds: int
    refund_volume: Decimal
    unsettled_transactions_count: int
    unsettled_net_amount: Decimal
    settled_payout_volume: Decimal
    active_api_clients_count: int
    unread_notifications: int
    recent_payments: list[RecentPaymentSummary] = Field(default_factory=list)
    recent_alerts: list[RecentFraudAlertSummary] = Field(default_factory=list)


class CustomerDashboardResponse(PayFlowBaseSchema):
    """Customer personal payment, wallet balance, refund, and notification snapshot."""

    total_payments: int
    successful_payments: int
    failed_payments: int
    total_spent_amount: Decimal
    total_refunds: int
    total_refunded_amount: Decimal
    total_wallet_available_balance: Decimal
    unread_notifications: int
    wallets: list[WalletSummaryCard] = Field(default_factory=list)
    recent_payments: list[RecentPaymentSummary] = Field(default_factory=list)
