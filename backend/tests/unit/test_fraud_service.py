"""Unit tests for FraudService DB signal gathering and alert investigation workflow."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import (
    FraudAlertStatus,
    MerchantStatus,
    PaymentStatus,
    RefundStatus,
    RiskLevel,
)
from app.core.exceptions import ConflictError, ValidationError
from app.core.identifiers import generate_reference
from app.fraud.service import FraudService
from app.models.auth import User
from app.models.payments_wallets import Payment, Refund
from app.models.users_merchants import Customer, Merchant
from app.schemas.fraud import FraudAlertFilter
from app.security.passwords import hash_password


def _seed_merchant_and_customer(
    db: Session,
    *,
    merchant_category: str = "retail",
    merchant_country: str = "US",
    customer_country: str = "US",
    user_age_hours: int = 480,
) -> tuple[Merchant, User]:
    suffix = generate_reference("tst")
    merchant_owner = User(
        email=f"merch_{suffix}@example.com",
        username=f"merch_{suffix}",
        password_hash=hash_password("MerchantPass!123"),
        full_name="Merchant Owner",
        is_active=True,
        is_verified=True,
    )
    customer_user = User(
        email=f"cust_{suffix}@example.com",
        username=f"cust_{suffix}",
        password_hash=hash_password("CustomerPass!123"),
        full_name="Customer One",
        is_active=True,
        is_verified=True,
        created_at=datetime.now(UTC) - timedelta(hours=user_age_hours),
    )
    db.add_all([merchant_owner, customer_user])
    db.flush()

    customer = Customer(
        user_id=customer_user.id,
        customer_code=generate_reference("cus"),
        country_code=customer_country,
    )
    merchant = Merchant(
        owner_user_id=merchant_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Fraud Test Store",
        legal_name="Fraud Test Store LLC",
        registration_number=f"REG-{suffix}",
        business_category=merchant_category,
        support_email="support@example.com",
        country_code=merchant_country,
        status=MerchantStatus.VERIFIED.value,
    )
    db.add_all([customer, merchant])
    db.flush()
    return merchant, customer_user


def test_evaluate_payment_risk_persists_alert_on_high_risk_signals(db_session: Session) -> None:
    merchant, customer_user = _seed_merchant_and_customer(
        db_session,
        merchant_category="gaming",
        merchant_country="US",
        customer_country="CA",
        user_age_hours=2,
    )
    # Seed 3 recent failed payments to trigger repeated failure burst + velocity
    for _ in range(3):
        db_session.add(
            Payment(
                payment_reference=generate_reference("pay"),
                merchant_id=merchant.id,
                customer_user_id=customer_user.id,
                amount=Decimal("120.00"),
                currency="USD",
                status=PaymentStatus.FAILED.value,
            )
        )
    db_session.flush()

    svc = FraudService(db_session)
    evaluation, alert = svc.evaluate_payment_risk(
        amount=Decimal("1500.00"),
        currency="USD",
        merchant_id=merchant.id,
        customer_user_id=customer_user.id,
        persist_alert=True,
        occurred_at=datetime.now(UTC),
    )

    assert evaluation.recommended_action == "block"
    assert evaluation.risk_level == RiskLevel.CRITICAL
    assert evaluation.score >= 85
    assert alert is not None
    assert alert.status == FraudAlertStatus.ESCALATED.value
    assert alert.merchant_id == merchant.id
    assert alert.user_id == customer_user.id


def test_evaluate_payment_risk_counts_recent_refunds(db_session: Session) -> None:
    merchant, customer_user = _seed_merchant_and_customer(db_session)
    payment = Payment(
        payment_reference=generate_reference("pay"),
        merchant_id=merchant.id,
        customer_user_id=customer_user.id,
        amount=Decimal("400.00"),
        currency="USD",
        status=PaymentStatus.CAPTURED.value,
    )
    db_session.add(payment)
    db_session.flush()

    for _ in range(4):
        db_session.add(
            Refund(
                refund_reference=generate_reference("ref"),
                payment_id=payment.id,
                merchant_id=merchant.id,
                requested_by=customer_user.id,
                amount=Decimal("50.00"),
                currency="USD",
                status=RefundStatus.COMPLETED.value,
                reason="Repeated return simulation",
            )
        )
    db_session.flush()

    svc = FraudService(db_session)
    evaluation, alert = svc.evaluate_payment_risk(
        amount=Decimal("200.00"),
        currency="USD",
        merchant_id=merchant.id,
        customer_user_id=customer_user.id,
        persist_alert=True,
    )

    rule_codes = {rule.rule_code for rule in evaluation.triggered_rules}
    assert "ELEVATED_REFUND_HISTORY" in rule_codes
    assert alert is None  # score 20 is LOW -> allow without creating alert


def test_fraud_alert_investigation_lifecycle_and_reporting(db_session: Session) -> None:
    merchant, customer_user = _seed_merchant_and_customer(
        db_session,
        merchant_category="gift_cards",
        merchant_country="US",
        customer_country="GB",
        user_age_hours=5,
    )
    analyst = User(
        email=f"analyst_{generate_reference('anl')}@example.com",
        username=f"analyst_{generate_reference('anl')}",
        password_hash=hash_password("AnalystPass!123"),
        full_name="Risk Analyst",
        is_active=True,
        is_verified=True,
    )
    db_session.add(analyst)
    db_session.flush()

    svc = FraudService(db_session)
    evaluation, alert = svc.evaluate_payment_risk(
        amount=Decimal("3000.00"),
        currency="USD",
        merchant_id=merchant.id,
        customer_user_id=customer_user.id,
        persist_alert=True,
    )
    assert alert is not None
    assert evaluation.score >= 55

    assigned = svc.assign_analyst(
        alert_id=alert.id,
        analyst_user_id=analyst.id,
        notes="Picked up from risk queue.",
    )
    assert assigned.assigned_analyst_id == analyst.id
    if alert.status == FraudAlertStatus.OPEN.value:
        assert assigned.status == FraudAlertStatus.INVESTIGATING.value

    # Requiring resolution notes when confirming fraud
    with pytest.raises(ValidationError):
        svc.transition_alert(
            alert_id=alert.id,
            target_status=FraudAlertStatus.CONFIRMED_FRAUD,
            actor_user_id=analyst.id,
            resolution_notes="",
        )

    confirmed = svc.transition_alert(
        alert_id=alert.id,
        target_status=FraudAlertStatus.CONFIRMED_FRAUD,
        actor_user_id=analyst.id,
        resolution_notes="Verified abusive card-testing pattern.",
    )
    assert confirmed.status == FraudAlertStatus.CONFIRMED_FRAUD.value
    assert confirmed.resolved_at is not None

    # Disallowed transition from confirmed_fraud -> false_positive
    with pytest.raises(ConflictError):
        svc.transition_alert(
            alert_id=alert.id,
            target_status=FraudAlertStatus.FALSE_POSITIVE,
            actor_user_id=analyst.id,
            resolution_notes="Cannot flip directly.",
        )

    alerts, total = svc.list_alerts(
        offset=0,
        limit=10,
        filters=FraudAlertFilter(status=FraudAlertStatus.CONFIRMED_FRAUD),
    )
    assert total == 1
    assert alerts[0].id == alert.id

    report = svc.get_risk_report(merchant_id=merchant.id)
    assert report.total_alerts == 1
    assert report.confirmed_fraud_alerts == 1
    assert report.confirmed_fraud_rate_percent == Decimal("100.00")
