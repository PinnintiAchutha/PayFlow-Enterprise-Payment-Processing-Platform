"""Unit tests for ReconciliationMatcher and ReconciliationService workflows."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import (
    MerchantStatus,
    ReconciliationStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.exceptions import ConflictError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import Payment, Transaction
from app.models.users_merchants import Merchant
from app.reconciliation.service import ReconciliationService
from app.schemas.reconciliation import (
    GatewayRecordInput,
    ReconciliationResolveRequest,
    ReconciliationRunRequest,
)
from app.security.passwords import hash_password


def _seed_txs(db: Session) -> tuple[Merchant, User, list[tuple[Payment, Transaction]]]:
    suffix = generate_reference("rm")
    user = User(
        email=f"rm_user_{suffix}@example.com",
        username=f"rm_user_{suffix}",
        password_hash=hash_password("ReconPass!2026"),
        full_name="Recon Operator",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    db.flush()
    merchant = Merchant(
        owner_user_id=user.id,
        merchant_code=generate_reference("mrc"),
        business_name="Recon Merchant",
        legal_name="Recon Merchant LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="ops@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db.add(merchant)
    db.flush()

    now = datetime.now(UTC)
    pairs: list[tuple[Payment, Transaction]] = []
    for idx, amount in enumerate([Decimal("100.00"), Decimal("250.00"), Decimal("75.00")]):
        pay = Payment(
            payment_reference=generate_reference("pay"),
            merchant_id=merchant.id,
            customer_user_id=user.id,
            amount=amount,
            currency="USD",
            status="captured",
        )
        db.add(pay)
        db.flush()
        tx = Transaction(
            transaction_reference=generate_reference("txn"),
            payment_id=pay.id,
            merchant_id=merchant.id,
            customer_user_id=user.id,
            transaction_type=TransactionType.PAYMENT.value,
            status=TransactionStatus.COMPLETED.value,
            amount=amount,
            currency="USD",
            created_at=now - timedelta(minutes=10 + idx),
        )
        db.add(tx)
        db.flush()
        pairs.append((pay, tx))
    return merchant, user, pairs


def test_auto_simulated_reconciliation_matches_all(db_session: Session) -> None:
    _, user, pairs = _seed_txs(db_session)
    now = datetime.now(UTC)
    svc = ReconciliationService(db_session)

    batch = svc.run_reconciliation(
        ReconciliationRunRequest(
            period_start=now - timedelta(hours=1),
            period_end=now + timedelta(minutes=5),
            auto_simulate_gateway=True,
        ),
        actor_user_id=user.id,
        commit=False,
    )
    assert batch.status == ReconciliationStatus.MATCHED
    assert batch.matched_count == 3
    assert batch.discrepancy_count == 0
    for _, tx in pairs:
        db_session.refresh(tx)
        assert tx.reconciliation_status == ReconciliationStatus.MATCHED.value


def test_reconciliation_detects_all_discrepancy_types_and_resolves_batch(
    db_session: Session,
) -> None:
    _, user, pairs = _seed_txs(db_session)
    now = datetime.now(UTC)
    (pay1, tx1), (pay2, _), (pay3, _) = pairs

    svc = ReconciliationService(db_session)
    # 1 -> exact match, 2 -> amount mismatch, 3 -> missing_in_gateway, orphan -> missing_internally
    gateway_feed = [
        GatewayRecordInput(
            payment_reference=pay1.payment_reference,
            gateway_amount=Decimal("100.00"),
            gateway_status=TransactionStatus.COMPLETED.value,
        ),
        GatewayRecordInput(
            payment_reference=pay2.payment_reference,
            gateway_amount=Decimal("245.00"),
            gateway_status=TransactionStatus.COMPLETED.value,
        ),
        GatewayRecordInput(
            payment_reference="pay_ORPHAN_GW_999",
            gateway_amount=Decimal("99.00"),
            gateway_status=TransactionStatus.COMPLETED.value,
        ),
    ]
    batch = svc.run_reconciliation(
        ReconciliationRunRequest(
            period_start=now - timedelta(hours=1),
            period_end=now + timedelta(minutes=5),
            gateway_records=gateway_feed,
        ),
        actor_user_id=user.id,
        commit=False,
    )
    assert batch.status == ReconciliationStatus.DISCREPANCY
    assert batch.matched_count == 1
    assert batch.discrepancy_count == 3

    by_type = {rec.discrepancy_type for rec in batch.records if rec.discrepancy_type}
    assert by_type == {"amount_mismatch", "missing_in_gateway", "missing_internally"}

    # Cannot resolve a matched record
    matched_rec = next(rec for rec in batch.records if rec.status == ReconciliationStatus.MATCHED)
    with pytest.raises(ConflictError):
        svc.resolve_discrepancy(
            matched_rec.id,
            ReconciliationResolveRequest(resolution_notes="Already matched"),
            actor_user_id=user.id,
            commit=False,
        )

    # Resolve every discrepancy -> batch transitions to RESOLVED automatically
    discrepancies = [
        rec for rec in batch.records if rec.status == ReconciliationStatus.DISCREPANCY
    ]
    for rec in discrepancies:
        resolved = svc.resolve_discrepancy(
            rec.id,
            ReconciliationResolveRequest(resolution_notes="Verified adjustment memo #99."),
            actor_user_id=user.id,
            commit=False,
        )
        assert resolved.status == ReconciliationStatus.RESOLVED

    final_batch = svc.get_batch(batch.id)
    assert final_batch.status == ReconciliationStatus.RESOLVED

    summary = svc.get_summary()
    assert summary.resolved_batches == 1
    assert summary.matched_records == 1
    assert summary.resolved_discrepancy_records == 3
