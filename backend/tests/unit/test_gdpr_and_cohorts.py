"""Unit tests for GDPR DSAR/Erasure Engine and Cohort Unit Economics Analytics."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.analytics.cohort_engine import CohortAnalyticsEngine, MerchantActivityPoint
from app.audit.gdpr_compliance import GDPRComplianceManager
from app.core.config import Settings
from app.core.constants import Currency, MerchantStatus
from app.core.exceptions import ConflictError, ValidationError
from app.core.seeder import EnterpriseSeeder
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.service import PaymentService
from app.schemas.auth import LoginRequest, RegisterRequest
from app.schemas.payments import PaymentInitiateRequest
from app.services.auth_service import AuthService


def test_gdpr_dsar_export_and_statutory_safe_erasure(
    db_session: Session, test_settings: Settings
) -> None:
    """Verify DSAR JSON bundle export and PII erasure keeping ledger payment counts intact."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    user, _ = auth.register_user(
        RegisterRequest(
            email="gdpr_subject@example.com",
            username="gdpr_subject",
            password="SubjectPass!2026",
            full_name="Clara Privacy",
        )
    )
    auth.login(LoginRequest(email_or_username="gdpr_subject", password="SubjectPass!2026"))

    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert merch is not None

    PaymentService(db_session, settings=test_settings).initiate_payment(
        customer_user_id=user.id,
        payload=PaymentInitiateRequest(
            merchant_id=merch.id,
            amount=Decimal("75.00"),
            currency=Currency.USD,
        ),
        idempotency_key="gdpr-pay-01",
    )

    gdpr = GDPRComplianceManager(db_session)
    pkg = gdpr.export_subject_data(user.id)
    assert pkg.payments_count == 1
    assert pkg.active_sessions_count >= 1
    assert len(pkg.checksum_sha256) == 64

    outcome = gdpr.execute_right_to_erasure(user.id)
    db_session.commit()
    assert outcome.anonymized_email.endswith("@erased.payflow.invalid")
    assert outcome.revoked_sessions >= 1
    assert outcome.preserved_financial_payment_rows == 1

    refreshed = db_session.query(User).filter(User.id == user.id).first()
    assert refreshed is not None
    assert refreshed.is_active is False
    assert refreshed.full_name == "Erased PayFlow User"

    # Re-erasure blocked with ConflictError
    with pytest.raises(ConflictError, match="already"):
        gdpr.execute_right_to_erasure(user.id)


def test_cohort_retention_ndr_and_gross_margin_calculations() -> None:
    """Compute logo retention, expansion >100% NDR, and gross margin across cohorts."""
    points = [
        # 2026-01 cohort starts with 2 merchants totaling $100 fee revenue
        MerchantActivityPoint(
            "m1",
            "2026-01",
            "2026-01",
            Decimal("2000.00"),
            Decimal("60.00"),
            Decimal("20.00"),
            Decimal("2.00"),
        ),
        MerchantActivityPoint(
            "m2",
            "2026-01",
            "2026-01",
            Decimal("1500.00"),
            Decimal("40.00"),
            Decimal("14.00"),
            Decimal("1.00"),
        ),
        # In 2026-02 m1 expands strongly (NDR = 130/100 = 130%), m2 churns (logo = 50%)
        MerchantActivityPoint(
            "m1",
            "2026-01",
            "2026-02",
            Decimal("4500.00"),
            Decimal("130.00"),
            Decimal("42.00"),
            Decimal("3.00"),
        ),
        MerchantActivityPoint(
            "m2",
            "2026-01",
            "2026-02",
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
        ),
    ]
    summary = CohortAnalyticsEngine.build_cohort_report(points, currency=Currency.USD)
    assert summary.total_cohorts == 1
    assert summary.total_fee_revenue == Decimal("230.00")
    assert summary.total_direct_costs == Decimal("82.00")
    assert summary.total_gross_margin == Decimal("148.00")

    m2_row = summary.rows[1]
    assert m2_row.logo_retention_percent == Decimal("50.00")
    assert m2_row.net_dollar_retention_percent == Decimal("130.00")
    assert m2_row.gross_margin_amount == Decimal("85.00")

    with pytest.raises(ValidationError):
        CohortAnalyticsEngine.build_cohort_report([])
