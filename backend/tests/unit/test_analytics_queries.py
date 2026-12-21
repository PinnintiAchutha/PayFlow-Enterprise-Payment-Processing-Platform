"""Unit tests for AnalyticsQueryEngine time-series, merchant ranking, and refund metrics."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.analytics.queries import AnalyticsQueryEngine
from app.core.constants import (
    MerchantStatus,
    PaymentMethod,
    PaymentStatus,
    RefundStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import Payment, Refund, Transaction
from app.models.users_merchants import Merchant
from app.security.passwords import hash_password


def _seed_analytics_fixture(db: Session) -> tuple[Merchant, Merchant, User]:
    suffix = generate_reference("an")
    owner = User(
        email=f"an_owner_{suffix}@example.com",
        username=f"an_owner_{suffix}",
        password_hash=hash_password("Analytics!2026"),
        full_name="Analytics Owner",
        is_active=True,
        is_verified=True,
    )
    db.add(owner)
    db.flush()

    m1 = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Alpha Commerce",
        legal_name="Alpha Commerce LLC",
        registration_number=f"REG-A-{suffix}",
        business_category="retail",
        support_email="alpha@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    m2 = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Beta Cloud",
        legal_name="Beta Cloud LLC",
        registration_number=f"REG-B-{suffix}",
        business_category="saas",
        support_email="beta@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db.add_all([m1, m2])
    db.flush()

    now = datetime.now(UTC)
    yesterday = now - timedelta(days=1)

    p1 = Payment(
        payment_reference=generate_reference("pay"),
        merchant_id=m1.id,
        customer_user_id=owner.id,
        amount=Decimal("300.00"),
        fee_amount=Decimal("7.80"),
        net_amount=Decimal("292.20"),
        captured_amount=Decimal("300.00"),
        currency="USD",
        payment_method=PaymentMethod.SIMULATED_CARD.value,
        status=PaymentStatus.CAPTURED.value,
        created_at=now,
    )
    p2 = Payment(
        payment_reference=generate_reference("pay"),
        merchant_id=m2.id,
        customer_user_id=owner.id,
        amount=Decimal("100.00"),
        fee_amount=Decimal("0.00"),
        net_amount=Decimal("0.00"),
        captured_amount=Decimal("0.00"),
        currency="USD",
        payment_method=PaymentMethod.WALLET.value,
        status=PaymentStatus.FAILED.value,
        created_at=yesterday,
    )
    db.add_all([p1, p2])
    db.flush()

    tx1 = Transaction(
        transaction_reference=generate_reference("txn"),
        payment_id=p1.id,
        merchant_id=m1.id,
        customer_user_id=owner.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("300.00"),
        fee_amount=Decimal("7.80"),
        net_amount=Decimal("292.20"),
        currency="USD",
        created_at=now,
    )
    ref1 = Refund(
        refund_reference=generate_reference("ref"),
        payment_id=p1.id,
        merchant_id=m1.id,
        requested_by=owner.id,
        amount=Decimal("60.00"),
        currency="USD",
        is_partial=True,
        status=RefundStatus.COMPLETED.value,
        reason="Partial credit",
        created_at=now,
    )
    db.add_all([tx1, ref1])
    db.flush()
    return m1, m2, owner


def test_analytics_queries_daily_monthly_merchant_and_refunds(db_session: Session) -> None:
    m1, m2, _ = _seed_analytics_fixture(db_session)
    engine = AnalyticsQueryEngine(db_session)

    today = datetime.now(UTC).date()
    daily = engine.get_daily_payment_report(
        date_from=today - timedelta(days=2),
        date_to=today,
    )
    assert len(daily.days) == 3
    assert daily.total_payments == 2
    assert daily.total_gross_volume == Decimal("300.00")
    assert daily.total_fee_revenue == Decimal("7.80")
    assert daily.total_refund_volume == Decimal("60.00")
    assert daily.average_success_rate_percent == Decimal("50.00")

    monthly = engine.get_monthly_transaction_report(months=3)
    assert len(monthly.monthly_series) == 3
    assert monthly.total_payment_volume == Decimal("300.00")

    perf = engine.get_merchant_performance()
    assert perf.total_merchants == 2
    assert perf.merchants[0].merchant_id == m1.id
    assert perf.merchants[0].refund_rate_percent == Decimal("20.00")
    assert perf.merchants[1].merchant_id == m2.id
    assert perf.merchants[1].success_rate_percent == Decimal("0.00")

    ref_analytics = engine.get_refund_analytics(merchant_id=m1.id)
    assert ref_analytics.partial_refunds_count == 1
    assert ref_analytics.total_refund_amount == Decimal("60.00")
    assert ref_analytics.refund_to_gross_ratio_percent == Decimal("20.00")

    funnel = engine.get_payment_success_rate()
    assert funnel.overall_attempts == 2
    assert funnel.overall_success_rate_percent == Decimal("50.00")
    assert len(funnel.by_method) == 2

    # Empty date window behaves cleanly without division-by-zero
    empty_daily = engine.get_daily_payment_report(
        date_from=date(2020, 1, 1),
        date_to=date(2020, 1, 2),
    )
    assert empty_daily.total_payments == 0
    assert empty_daily.average_success_rate_percent == Decimal("0.00")
