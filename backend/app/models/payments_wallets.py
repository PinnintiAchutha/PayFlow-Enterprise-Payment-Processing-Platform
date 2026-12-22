"""Normalized Wallet, Payment, Idempotency, Transaction, and Refund ORM models."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import (
    Currency,
    PaymentMethod,
    PaymentStatus,
    RefundStatus,
    TransactionStatus,
    TransactionType,
    WalletStatus,
)
from app.models.base import (
    Base,
    MoneyColumnType,
    OptimisticLockMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class Wallet(Base, UUIDPrimaryKeyMixin, TimestampMixin, OptimisticLockMixin):
    """Virtual wallet supporting decimal-safe balances, holds, and spending limits."""

    __tablename__ = "wallets"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "currency", "wallet_type", name="uq_wallet_owner_curr_type"
        ),
        CheckConstraint("available_balance >= 0", name="ck_wallets_available_non_negative"),
        CheckConstraint("pending_balance >= 0", name="ck_wallets_pending_non_negative"),
        Index("ix_wallets_merchant_currency", "merchant_id", "currency"),
    )

    wallet_reference: Mapped[str] = mapped_column(
        String(48), unique=True, nullable=False, index=True
    )
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    merchant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="SET NULL"), nullable=True
    )
    wallet_type: Mapped[str] = mapped_column(String(24), default="customer", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default=Currency.USD.value, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=WalletStatus.ACTIVE.value, nullable=False, index=True
    )
    available_balance: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    pending_balance: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    daily_limit: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("10000.0000"), nullable=False
    )
    monthly_limit: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("100000.0000"), nullable=False
    )

    entries: Mapped[list["WalletTransaction"]] = relationship(
        back_populates="wallet",
        cascade="all, delete-orphan",
    )


class WalletTransaction(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable movement log for a virtual wallet balance."""

    __tablename__ = "wallet_transactions"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_wallet_tx_amount_positive"),
        Index("ix_wallet_tx_wallet_created", "wallet_id", "created_at"),
    )

    wallet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wallets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reference: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    # Operation type: credit, debit, hold, or release
    operation_type: Mapped[str] = mapped_column(String(24), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    balance_before: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    related_reference: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    wallet: Mapped["Wallet"] = relationship(back_populates="entries")


class Payment(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, OptimisticLockMixin):
    """Core payment intent and simulated gateway lifecycle record."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payments_amount_positive"),
        CheckConstraint("captured_amount >= 0", name="ck_payments_captured_non_negative"),
        CheckConstraint("refunded_amount >= 0", name="ck_payments_refunded_non_negative"),
        Index("ix_payments_merchant_status", "merchant_id", "status"),
        Index("ix_payments_customer_created", "customer_user_id", "created_at"),
    )

    payment_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    merchant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    customer_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    wallet_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("wallets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    fee_amount: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    net_amount: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    captured_amount: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    refunded_amount: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), default=Currency.USD.value, nullable=False)
    payment_method: Mapped[str] = mapped_column(
        String(32), default=PaymentMethod.SIMULATED_CARD.value, nullable=False
    )
    simulated_instrument_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default=PaymentStatus.INITIATED.value, nullable=False, index=True
    )
    gateway_reference: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    transactions: Mapped[list["Transaction"]] = relationship(back_populates="payment")
    refunds: Mapped[list["Refund"]] = relationship(back_populates="payment")


class IdempotencyRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Idempotency key cache preventing duplicate payment or refund execution."""

    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "actor_id", "endpoint", "idempotency_key", name="uq_idempotency_actor_key"
        ),
    )

    actor_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status_code: Mapped[int] = mapped_column(nullable=False)
    response_body_json: Mapped[str] = mapped_column(Text, nullable=False)
    resource_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Transaction(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Normalized financial transaction record across payments, refunds, wallets, and payouts."""

    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_transactions_amount_positive"),
        Index("ix_transactions_merchant_type_status", "merchant_id", "transaction_type", "status"),
        Index("ix_transactions_customer_created", "customer_user_id", "created_at"),
    )

    transaction_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    payment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    merchant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="SET NULL"), nullable=True, index=True
    )
    customer_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    transaction_type: Mapped[str] = mapped_column(
        String(32), default=TransactionType.PAYMENT.value, nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), default=TransactionStatus.PENDING.value, nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    fee_amount: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    net_amount: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("0.0000"), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), default=Currency.USD.value, nullable=False)
    gateway_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reconciliation_status: Mapped[str] = mapped_column(
        String(32), default="pending", nullable=False, index=True
    )
    settled: Mapped[bool] = mapped_column(default=False, nullable=False, index=True)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)

    payment: Mapped["Payment | None"] = relationship(back_populates="transactions")


class Refund(Base, UUIDPrimaryKeyMixin, TimestampMixin, OptimisticLockMixin):
    """Full or partial refund record linked to an original captured payment."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_refunds_amount_positive"),
        Index("ix_refunds_payment_status", "payment_id", "status"),
    )

    refund_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    payment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    merchant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    requested_by: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    approved_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    amount: Mapped[Decimal] = mapped_column(MoneyColumnType, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    is_partial: Mapped[bool] = mapped_column(default=False, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=RefundStatus.REQUESTED.value, nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    gateway_refund_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    payment: Mapped["Payment"] = relationship(back_populates="refunds")
