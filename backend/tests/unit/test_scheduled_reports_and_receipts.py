"""Unit tests for Scheduled Report Digests and Customer Receipt/Credit Note PDFs."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.analytics.scheduled_reports import (
    ExportFormat,
    ReportCadence,
    ScheduledReportScheduler,
)
from app.core.config import Settings
from app.core.constants import Currency
from app.core.exceptions import ConflictError, ValidationError
from app.core.seeder import EnterpriseSeeder
from app.models.auth import User
from app.payments.receipts import CustomerReceiptGenerator


def test_scheduled_report_cadence_pause_and_pdf_csv_generation(
    db_session: Session, test_settings: Settings
) -> None:
    """Verify daily/weekly scheduled digests emit valid PDF and CSV archives and advance dates."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    admin = db_session.query(User).filter(User.username == "payflow_admin").first()
    assert admin is not None

    scheduler = ScheduledReportScheduler(db_session)
    t0 = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)

    daily_pdf = scheduler.create_schedule(
        owner_user_id=admin.id,
        merchant_id=None,
        cadence=ReportCadence.DAILY,
        export_format=ExportFormat.PDF,
        first_run_at=t0,
    )
    weekly_csv = scheduler.create_schedule(
        owner_user_id=admin.id,
        merchant_id=None,
        cadence=ReportCadence.WEEKLY,
        export_format=ExportFormat.CSV,
        first_run_at=t0 + timedelta(days=2),
    )

    # Run at t0 -> only daily_pdf fires and reschedules +1 day
    digests_t0 = scheduler.run_due_schedules(as_of=t0)
    assert len(digests_t0) == 1
    assert digests_t0[0].schedule_reference == daily_pdf.schedule_reference
    assert digests_t0[0].content_bytes.startswith(b"%PDF-1.")
    assert daily_pdf.run_count == 1
    assert daily_pdf.next_run_at == t0 + timedelta(days=1)

    # Pause daily schedule; duplicate pause rejected; advance +2d fires weekly_csv only
    scheduler.pause_schedule(daily_pdf.schedule_reference)
    with pytest.raises(ConflictError):
        scheduler.pause_schedule(daily_pdf.schedule_reference)

    digests_t2 = scheduler.run_due_schedules(as_of=t0 + timedelta(days=2))
    assert len(digests_t2) == 1
    assert digests_t2[0].schedule_reference == weekly_csv.schedule_reference
    assert "report_date" in digests_t2[0].content_bytes.decode("utf-8")
    assert len(scheduler.list_history()) == 2


def test_customer_receipt_and_credit_note_decimal_parity_and_pdf_render() -> None:
    """Verify multi-line receipt math and ReportLab PDF generation for receipts & credit notes."""
    receipt = CustomerReceiptGenerator.build_receipt(
        payment_reference="pay_rcp_01",
        merchant_name="Nova Digital Store",
        customer_email_masked="a***e@example.com",
        currency=Currency.USD,
        line_inputs=[
            ("Enterprise API Plan", 2, Decimal("49.50"), Decimal("8.17")),
            ("Dedicated Support", 1, Decimal("25.00"), Decimal("2.06")),
        ],
    )
    assert receipt.subtotal_amount == Decimal("124.00")
    assert receipt.tax_amount == Decimal("10.23")
    assert receipt.total_amount == Decimal("134.23")
    assert receipt.receipt_number.startswith("rcp_")

    pdf_bytes = CustomerReceiptGenerator.render_pdf(receipt)
    assert pdf_bytes.startswith(b"%PDF-1.")
    assert len(pdf_bytes) > 800

    credit_note = CustomerReceiptGenerator.build_receipt(
        payment_reference="pay_rcp_01",
        merchant_name="Nova Digital Store",
        customer_email_masked="a***e@example.com",
        currency=Currency.USD,
        line_inputs=[("Prorated Support Refund", 1, Decimal("25.00"), Decimal("2.06"))],
        document_type="refund_credit_note",
    )
    assert credit_note.receipt_number.startswith("crd_")
    assert CustomerReceiptGenerator.render_pdf(credit_note).startswith(b"%PDF-1.")

    with pytest.raises(ValidationError):
        CustomerReceiptGenerator.build_receipt(
            payment_reference="pay_empty",
            merchant_name="Shop",
            customer_email_masked="a@b.com",
            currency=Currency.USD,
            line_inputs=[],
        )
