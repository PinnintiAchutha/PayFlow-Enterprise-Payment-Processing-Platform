"""Unit tests for AnalyticsService, ReportLab PDF generation, and CSV safety."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.analytics.exporters import ReportExporter
from app.analytics.service import AnalyticsService
from app.core.constants import MerchantStatus, PaymentStatus, UserRole
from app.core.exceptions import AuthorizationError, ValidationError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import Payment
from app.models.users_merchants import Merchant
from app.schemas.analytics import MerchantPerformanceReportResponse, MerchantPerformanceRow
from app.security.passwords import hash_password


def test_analytics_service_scoping_and_pdf_csv_exports(db_session: Session) -> None:
    suffix = generate_reference("ex")
    owner1 = User(
        email=f"ex_o1_{suffix}@example.com",
        username=f"ex_o1_{suffix}",
        password_hash=hash_password("ExportPass!2026"),
        full_name="Owner One",
        is_active=True,
        is_verified=True,
    )
    owner2 = User(
        email=f"ex_o2_{suffix}@example.com",
        username=f"ex_o2_{suffix}",
        password_hash=hash_password("ExportPass!2026"),
        full_name="Owner Two",
        is_active=True,
        is_verified=True,
    )
    db_session.add_all([owner1, owner2])
    db_session.flush()

    m1 = Merchant(
        owner_user_id=owner1.id,
        merchant_code=generate_reference("mrc"),
        business_name="Export One",
        legal_name="Export One LLC",
        registration_number=f"REG-1-{suffix}",
        business_category="retail",
        support_email="o1@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    m2 = Merchant(
        owner_user_id=owner2.id,
        merchant_code=generate_reference("mrc"),
        business_name="Export Two",
        legal_name="Export Two LLC",
        registration_number=f"REG-2-{suffix}",
        business_category="retail",
        support_email="o2@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add_all([m1, m2])
    db_session.flush()

    db_session.add(
        Payment(
            payment_reference=generate_reference("pay"),
            merchant_id=m1.id,
            customer_user_id=owner1.id,
            amount=Decimal("450.00"),
            fee_amount=Decimal("11.55"),
            net_amount=Decimal("438.45"),
            captured_amount=Decimal("450.00"),
            currency="USD",
            status=PaymentStatus.CAPTURED.value,
        )
    )
    db_session.flush()

    svc = AnalyticsService(db_session)

    # Owner 1 cannot query Owner 2's merchant analytics
    with pytest.raises(AuthorizationError):
        svc.daily_payment_report(
            actor_id=owner1.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
            merchant_id=m2.id,
        )

    # Invalid range blocked
    with pytest.raises(ValidationError):
        svc.daily_payment_report(
            actor_id=owner1.id,
            actor_roles=frozenset({UserRole.ADMIN.value}),
            date_from=date(2026, 6, 10),
            date_to=date(2026, 6, 1),
        )

    today = datetime.now(UTC).date()
    pdf_bytes, mime, filename = svc.export_summary(
        export_format="pdf",
        actor_id=owner1.id,
        actor_roles=frozenset({UserRole.ADMIN.value}),
        date_from=today - timedelta(days=5),
        date_to=today,
    )
    assert mime == "application/pdf"
    assert filename.endswith(".pdf")
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 500

    csv_bytes, csv_mime, _ = svc.export_summary(
        export_format="csv",
        actor_id=owner1.id,
        actor_roles=frozenset({UserRole.ADMIN.value}),
        date_from=today - timedelta(days=2),
        date_to=today,
    )
    assert "text/csv" in csv_mime
    assert "450.00" in csv_bytes.decode("utf-8")


def test_merchant_csv_neutralizes_formula_injection() -> None:
    report = MerchantPerformanceReportResponse(
        total_merchants=1,
        total_gross_volume=Decimal("100.00"),
        merchants=[
            MerchantPerformanceRow(
                merchant_id="m_1",
                merchant_code="mrc_01",
                business_name="=HYPERLINK(\"http://evil.example\")",
                status="verified",
                total_payments=1,
                successful_payments=1,
                failed_payments=0,
                success_rate_percent=Decimal("100.00"),
                gross_volume=Decimal("100.00"),
                fee_volume=Decimal("2.80"),
                net_volume=Decimal("97.20"),
                refund_count=0,
                refund_volume=Decimal("0.00"),
                refund_rate_percent=Decimal("0.00"),
            )
        ],
    )
    csv_out = ReportExporter.merchant_performance_to_csv(report)
    assert "'=HYPERLINK" in csv_out
