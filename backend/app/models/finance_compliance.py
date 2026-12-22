"""Normalized Ledger, Fraud, Settlement, Reconciliation, Notification, and Audit ORM models."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import (
    Currency,
    FraudAlertStatus,
    NotificationChannel,
    NotificationStatus,
    ReconciliationStatus,
    SettlementStatus,
)
from app.models.base import (
    Base,
    MoneyColumnType,
    OptimisticLockMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class LedgerAccount(Base, UUIDPrimaryKeyMixin, TimestampMixin, OptimisticLockMixin):
    """Chart of accounts entity for double-entry financial accounting."""

    __tablename__ = "ledger_accounts"
    __table_args__ = (
        Index("ix_ledger_accounts_type_currency", "account_type", "currency"),
    )

    account_code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    account_name: Mapped[str] = mapped_column(String(150), nullable=False)
    account_type: Mapped[str] = mapped_column(
        String(24), nullable=False
    )  # asset, liability, equity, revenue, expense
    currency: Mapped[str] = mapped_column(String(3), default=Currency.USD.value, nullable=False)
    merchant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="SET NULL"), nullable=True, index=True
    )
    balance: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )

    entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="account")


class LedgerEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable double-entry accounting line item grouped by journal_batch_id."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_ledger_entries_amount_positive"),
        Index("ix_ledger_entries_batch", "journal_batch_id"),
        Index("ix_ledger_entries_ref", "reference_type", "reference_id"),
    )

    entry_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    journal_batch_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    direction: Mapped[str] = mapped_column(String(12), nullable=False)  # debit or credit
    amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    account: Mapped["LedgerAccount"] = relationship(back_populates="entries")


class FraudAlert(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Risk-scored fraud alert triggered during payment or wallet activity."""

    __tablename__ = "fraud_alerts"
    __table_args__ = (
        CheckConstraint("risk_score >= 0 AND risk_score <= 100", name="ck_fraud_score_range"),
        Index("ix_fraud_alerts_status_level", "status", "risk_level"),
    )

    alert_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    payment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    merchant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="SET NULL"), nullable=True, index=True
    )
    risk_score: Mapped[int] = mapped_column(Integer, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    triggered_rules_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=FraudAlertStatus.OPEN.value, nullable=False, index=True
    )
    assigned_analyst_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Settlement(Base, UUIDPrimaryKeyMixin, TimestampMixin, OptimisticLockMixin):
    """Scheduled or executed merchant payout batch."""

    __tablename__ = "settlements"
    __table_args__ = (
        CheckConstraint("gross_amount >= 0", name="ck_settlements_gross_non_negative"),
        CheckConstraint("fee_amount >= 0", name="ck_settlements_fee_non_negative"),
        Index("ix_settlements_merchant_status", "merchant_id", "status"),
    )

    settlement_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    merchant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    currency: Mapped[str] = mapped_column(String(3), default=Currency.USD.value, nullable=False)
    gross_amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    fee_amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    refund_deductions: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    net_payout_amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=SettlementStatus.SCHEDULED.value, nullable=False, index=True
    )
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payout_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    items: Mapped[list["SettlementItem"]] = relationship(
        back_populates="settlement",
        cascade="all, delete-orphan",
    )


class SettlementItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Line item linking an individual transaction to a merchant Settlement batch."""

    __tablename__ = "settlement_items"

    settlement_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("settlements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("transactions.id", ondelete="RESTRICT"), unique=True, nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    fee_amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    net_amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)

    settlement: Mapped["Settlement"] = relationship(back_populates="items")


class ReconciliationBatch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Summary run comparing internal transactions against simulated gateway logs."""

    __tablename__ = "reconciliation_batches"

    batch_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    total_internal_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_gateway_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    matched_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    discrepancy_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=ReconciliationStatus.PENDING.value, nullable=False, index=True
    )
    run_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    records: Mapped[list["ReconciliationRecord"]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
    )


class ReconciliationRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Per-transaction reconciliation finding and resolution state."""

    __tablename__ = "reconciliation_records"
    __table_args__ = (
        Index("ix_recon_records_batch_status", "batch_id", "status"),
    )

    batch_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    transaction_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    payment_reference: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    internal_amount: Mapped[Decimal | None] = mapped_column(MoneyColumnType, nullable=True)
    gateway_amount: Mapped[Decimal | None] = mapped_column(MoneyColumnType, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), default=ReconciliationStatus.PENDING.value, nullable=False, index=True
    )
    discrepancy_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    batch: Mapped["ReconciliationBatch"] = relationship(back_populates="records")


class Notification(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """In-app and simulated alert notifications for users and merchants."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_status", "user_id", "status"),
    )

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    merchant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="SET NULL"), nullable=True
    )
    channel: Mapped[str] = mapped_column(
        String(24), default=NotificationChannel.IN_APP.value, nullable=False
    )
    category: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=NotificationStatus.UNREAD.value, nullable=False, index=True
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable-style hash-chained security and compliance audit trail."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_actor_action", "actor_user_id", "action"),
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
    )

    event_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    actor_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous_hash: Mapped[str] = mapped_column(String(64), default="0" * 64, nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    retention_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class APIUsageLog(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """API endpoint usage, status code, and latency telemetry log."""

    __tablename__ = "api_usage_logs"
    __table_args__ = (
        Index("ix_api_usage_path_created", "path", "created_at"),
    )

    api_client_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("api_clients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    method: Mapped[str] = mapped_column(String(12), nullable=False)
    path: Mapped[str] = mapped_column(String(255), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
