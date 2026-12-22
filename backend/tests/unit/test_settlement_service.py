"""Unit tests for SettlementService batching, payouts, retries, cancellations, and ledger."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import (
    Currency,
    MerchantStatus,
    SettlementStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.exceptions import ConflictError, ValidationError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import Transaction
from app.models.users_merchants import Merchant
from app.schemas.settlements import SettlementExecuteRequest, SettlementScheduleRequest
from app.security.passwords import hash_password
from app.services.ledger_service import LedgerService
from app.settlements.service import SettlementService


def _seed_merchant_with_transactions(db: Session) -> tuple[Merchant, User, list[Transaction]]:
    suffix = generate_reference("ss")
    owner = User(
        email=f"ss_owner_{suffix}@example.com",
        username=f"ss_owner_{suffix}",
        password_hash=hash_password("MerchantPass!2026"),
        full_name="Settlement Merchant Owner",
        is_active=True,
        is_verified=True,
    )
    db.add(owner)
    db.flush()
    merchant = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Acme Settlements",
        legal_name="Acme Settlements LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="finance@example.com",
        status=MerchantStatus.VERIFIED.value,
        simulated_payout_account="SIM-ACCT-9988",
    )
    db.add(merchant)
    db.flush()

    pay_tx = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=owner.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("500.00"),
        fee_amount=Decimal("12.80"),
        net_amount=Decimal("487.20"),
        currency="USD",
        settled=False,
    )
    ref_tx = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=owner.id,
        transaction_type=TransactionType.REFUND.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("50.00"),
        fee_amount=Decimal("0.00"),
        net_amount=Decimal("50.00"),
        currency="USD",
        settled=False,
    )
    db.add_all([pay_tx, ref_tx])
    db.flush()
    return merchant, owner, [pay_tx, ref_tx]


def test_schedule_execute_payout_and_balanced_ledger(db_session: Session) -> None:
    merchant, _, txs = _seed_merchant_with_transactions(db_session)
    # Seed matching capture/refund journals first so trial balance stays coherent
    ledger = LedgerService(db_session)
    ledger.record_payment_capture_journal(
        payment_reference="pay_pre_1",
        gross_amount=Decimal("500.00"),
        fee_amount=Decimal("12.80"),
        net_amount=Decimal("487.20"),
        currency=Currency.USD,
        commit=False,
    )
    ledger.record_refund_journal(
        refund_reference="ref_pre_1",
        refund_amount=Decimal("50.00"),
        currency=Currency.USD,
        commit=False,
    )

    svc = SettlementService(db_session)
    scheduled = svc.schedule_settlement(
        SettlementScheduleRequest(merchant_id=merchant.id, currency=Currency.USD),
        commit=False,
    )
    assert scheduled.status == SettlementStatus.SCHEDULED
    assert scheduled.gross_amount == Decimal("500.00")
    assert scheduled.fee_amount == Decimal("12.80")
    assert scheduled.refund_deductions == Decimal("50.00")
    assert scheduled.net_payout_amount == Decimal("437.20")
    assert len(scheduled.items) == 2
    assert all(tx.settled is True for tx in txs)

    # Scheduling again fails since transactions are already settled
    with pytest.raises(ValidationError):
        svc.schedule_settlement(
            SettlementScheduleRequest(merchant_id=merchant.id, currency=Currency.USD),
            commit=False,
        )

    settled = svc.execute_settlement(scheduled.id, commit=False)
    assert settled.status == SettlementStatus.SETTLED
    assert settled.payout_reference is not None
    assert settled.settled_at is not None

    tb = ledger.generate_trial_balance(Currency.USD)
    assert tb.is_balanced is True

    summary = svc.get_summary(merchant_id=merchant.id)
    assert summary.settled_batches == 1
    assert summary.total_net_payouts == Decimal("437.20")


def test_settlement_failure_retry_and_cancel_release(db_session: Session) -> None:
    merchant, owner, txs = _seed_merchant_with_transactions(db_session)
    svc = SettlementService(db_session)

    batch = svc.schedule_settlement(
        SettlementScheduleRequest(merchant_id=merchant.id, currency=Currency.USD),
        commit=False,
    )
    failed = svc.execute_settlement(
        batch.id,
        SettlementExecuteRequest(simulate_outcome="fail", failure_reason="Routing timeout"),
        commit=False,
    )
    assert failed.status == SettlementStatus.FAILED
    assert failed.retry_count == 1
    assert failed.failure_reason == "Routing timeout"

    # Retrying succeeds on explicit simulate_outcome='success'
    retried = svc.retry_settlement(
        batch.id,
        SettlementExecuteRequest(simulate_outcome="success"),
        commit=False,
    )
    assert retried.status == SettlementStatus.SETTLED

    # Cannot cancel an already settled batch
    with pytest.raises(ConflictError):
        svc.cancel_settlement(batch.id, reason="Mistake cancellation", commit=False)

    # Add a fresh transaction, schedule, then cancel -> releases settled=False
    fresh_tx = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=owner.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("100.00"),
        fee_amount=Decimal("2.80"),
        net_amount=Decimal("97.20"),
        currency="USD",
        settled=False,
    )
    db_session.add(fresh_tx)
    db_session.flush()

    batch2 = svc.schedule_settlement(
        SettlementScheduleRequest(merchant_id=merchant.id, currency=Currency.USD),
        commit=False,
    )
    assert fresh_tx.settled is True

    cancelled = svc.cancel_settlement(batch2.id, reason="Hold merchant review", commit=False)
    assert cancelled.status == SettlementStatus.CANCELLED
    db_session.refresh(fresh_tx)
    assert fresh_tx.settled is False

    # Re-batching the released transaction succeeds cleanly
    batch3 = svc.schedule_settlement(
        SettlementScheduleRequest(merchant_id=merchant.id, currency=Currency.USD),
        commit=False,
    )
    assert batch3.net_payout_amount == Decimal("97.20")
