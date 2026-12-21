"""Unit tests for BatchPaymentProcessor CSV dry-run, row isolation, and execution."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import MerchantStatus
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.batch_processor import BatchPaymentProcessor
from app.security.passwords import hash_password


def test_batch_payment_processor_dry_run_and_partial_failure_isolation(
    db_session: Session,
) -> None:
    suffix = generate_reference("bp")
    aged = datetime.now(UTC) - timedelta(days=30)
    owner = User(
        email=f"bp_m_{suffix}@example.com",
        username=f"bp_m_{suffix}",
        password_hash=hash_password("BatchPass!2026", rounds=4),
        full_name="Batch Owner",
        is_active=True,
        is_verified=True,
        created_at=aged,
    )
    cust = User(
        email=f"bp_c_{suffix}@example.com",
        username=f"bp_c_{suffix}",
        password_hash=hash_password("BatchPass!2026", rounds=4),
        full_name="Batch Customer",
        is_active=True,
        is_verified=True,
        created_at=aged,
    )
    db_session.add_all([owner, cust])
    db_session.flush()

    merch = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Batch Store",
        legal_name="Batch Store LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="batch@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merch)
    db_session.commit()

    csv_feed = (
        "customer_user_id,merchant_id,amount,currency,description\n"
        f"{cust.id},{merch.id},55.00,USD,Batch Row 1\n"
        f"{cust.id},{merch.id},-10.00,USD,Bad Negative\n"
        f"{cust.id},{merch.id},45.00,USD,Batch Row 3\n"
    )

    proc = BatchPaymentProcessor(db_session)
    dry = proc.process_csv(csv_feed, batch_reference="bat_dry_01", dry_run=True)
    assert dry.total_rows == 3
    assert dry.valid_rows == 2
    assert dry.failed_count == 1
    assert dry.total_accepted_amount == Decimal("100.00")

    live = proc.process_csv(csv_feed, batch_reference="bat_live_01", dry_run=False)
    assert live.succeeded_count == 2
    assert live.failed_count == 1
    assert live.total_accepted_amount == Decimal("100.00")
    assert live.row_outcomes[0].payment_reference is not None

    with pytest.raises(ValidationError):
        proc.process_csv("wrong_col\n1\n")
