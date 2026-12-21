"""Unit tests verifying complete normalized schema metadata and finance/compliance models."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import (
    Currency,
    FraudAlertStatus,
    LedgerDirection,
    ReconciliationStatus,
    RiskLevel,
    SettlementStatus,
)
from app.core.identifiers import generate_reference
from app.models import Base
from app.models.auth import User
from app.models.finance_compliance import (
    APIUsageLog,
    AuditLog,
    FraudAlert,
    LedgerAccount,
    LedgerEntry,
    Notification,
    ReconciliationBatch,
    ReconciliationRecord,
    Settlement,
    SettlementItem,
)
from app.models.payments_wallets import Transaction
from app.models.users_merchants import Merchant


def test_all_required_tables_registered_in_metadata() -> None:
    """Every enterprise table specified in architecture must exist in Base.metadata."""
    expected_tables = {
        "users",
        "roles",
        "permissions",
        "role_permissions",
        "user_role_assignments",
        "user_sessions",
        "customers",
        "merchants",
        "merchant_verification_reviews",
        "api_clients",
        "wallets",
        "wallet_transactions",
        "payments",
        "idempotency_records",
        "transactions",
        "refunds",
        "ledger_accounts",
        "ledger_entries",
        "fraud_alerts",
        "settlements",
        "settlement_items",
        "reconciliation_batches",
        "reconciliation_records",
        "notifications",
        "audit_logs",
        "api_usage_logs",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))


def test_ledger_fraud_settlement_recon_and_audit_models(db_session: Session) -> None:
    """All financial and compliance ORM models persist and link cleanly."""
    owner = User(
        email="fin_owner@example.com",
        username="fin_owner",
        password_hash="hash",
        full_name="Finance Owner",
    )
    db_session.add(owner)
    db_session.flush()

    merchant = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="LedgerShop",
        legal_name="LedgerShop Inc",
        registration_number="REG-FIN-1",
        business_category="retail",
        support_email="fin@example.com",
    )
    acct_cash = LedgerAccount(
        account_code="ASSET_PLATFORM_CLEARING",
        account_name="Platform Clearing Asset",
        account_type="asset",
        currency=Currency.USD.value,
    )
    acct_payable = LedgerAccount(
        account_code="LIAB_MERCHANT_PAYABLE",
        account_name="Merchant Payable Liability",
        account_type="liability",
        currency=Currency.USD.value,
    )
    db_session.add_all([merchant, acct_cash, acct_payable])
    db_session.flush()

    batch_id = generate_reference("jnl")
    db_session.add_all(
        [
            LedgerEntry(
                entry_reference=generate_reference("ldg"),
                journal_batch_id=batch_id,
                account_id=acct_cash.id,
                direction=LedgerDirection.DEBIT.value,
                amount=Decimal("100.0000"),
                currency=Currency.USD.value,
                reference_type="payment",
                reference_id="pay_test_1",
            ),
            LedgerEntry(
                entry_reference=generate_reference("ldg"),
                journal_batch_id=batch_id,
                account_id=acct_payable.id,
                direction=LedgerDirection.CREDIT.value,
                amount=Decimal("100.0000"),
                currency=Currency.USD.value,
                reference_type="payment",
                reference_id="pay_test_1",
            ),
        ]
    )

    tx = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=owner.id,
        amount=Decimal("100.0000"),
        fee_amount=Decimal("2.5000"),
        net_amount=Decimal("97.5000"),
    )
    db_session.add(tx)
    db_session.flush()

    settlement = Settlement(
        settlement_reference=generate_reference("stl"),
        merchant_id=merchant.id,
        gross_amount=Decimal("100.0000"),
        fee_amount=Decimal("2.5000"),
        net_payout_amount=Decimal("97.5000"),
        status=SettlementStatus.SCHEDULED.value,
        scheduled_for=datetime.now(UTC) + timedelta(hours=24),
    )
    db_session.add(settlement)
    db_session.flush()

    db_session.add(
        SettlementItem(
            settlement_id=settlement.id,
            transaction_id=tx.id,
            amount=Decimal("100.0000"),
            fee_amount=Decimal("2.5000"),
            net_amount=Decimal("97.5000"),
        )
    )

    recon_batch = ReconciliationBatch(
        batch_reference=generate_reference("rcb"),
        period_start=datetime.now(UTC) - timedelta(days=1),
        period_end=datetime.now(UTC),
        total_internal_count=1,
        total_gateway_count=1,
        matched_count=1,
        status=ReconciliationStatus.MATCHED.value,
    )
    db_session.add(recon_batch)
    db_session.flush()

    db_session.add_all(
        [
            ReconciliationRecord(
                batch_id=recon_batch.id,
                transaction_id=tx.id,
                payment_reference="pay_test_1",
                internal_amount=Decimal("100.0000"),
                gateway_amount=Decimal("100.0000"),
                status=ReconciliationStatus.MATCHED.value,
            ),
            FraudAlert(
                alert_reference=generate_reference("frd"),
                user_id=owner.id,
                merchant_id=merchant.id,
                risk_score=72,
                risk_level=RiskLevel.HIGH.value,
                status=FraudAlertStatus.OPEN.value,
            ),
            Notification(
                user_id=owner.id,
                merchant_id=merchant.id,
                category="settlement",
                title="Settlement Scheduled",
                message="Your settlement batch has been scheduled.",
            ),
            AuditLog(
                event_reference=generate_reference("aud"),
                actor_user_id=owner.id,
                action="settlement.created",
                resource_type="settlement",
                resource_id=settlement.id,
                entry_hash="b" * 64,
            ),
            APIUsageLog(
                user_id=owner.id,
                method="POST",
                path="/api/v1/payments",
                status_code=201,
                latency_ms=14,
            ),
        ]
    )
    db_session.commit()

    db_session.refresh(settlement)
    assert len(settlement.items) == 1
    assert len(recon_batch.records) == 1
