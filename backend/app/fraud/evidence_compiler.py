"""Automated chargeback representment evidence dossier compiler and PDF generator."""

import io
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import Currency
from app.core.exceptions import NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.masking import mask_email
from app.fraud.disputes import DisputeCase, DisputeReasonCode
from app.models.auth import User
from app.models.payments_wallets import Payment, Transaction
from app.models.users_merchants import Merchant


@dataclass(frozen=True, slots=True)
class DefenseChecklistItem:
    """Individual evidentiary check contributing to win-probability strength."""

    code: str
    satisfied: bool
    summary: str
    weight_points: int


@dataclass(frozen=True, slots=True)
class RepresentmentDossier:
    """Compiled merchant representment package synthesized from DB and dispute records."""

    dossier_reference: str
    dispute_reference: str
    payment_reference: str
    reason_code: DisputeReasonCode
    merchant_legal_name: str
    customer_email_masked: str
    disputed_amount: Decimal
    currency: Currency
    strength_score: int  # 0..100
    recommendation: str
    checklist: list[DefenseChecklistItem] = field(default_factory=list)
    narrative_summary: str = ""
    compiled_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class ChargebackEvidenceCompiler:
    """Synthesizes internal PayFlow database telemetry into representment PDF dossiers."""

    REASON_TEMPLATES: dict[DisputeReasonCode, str] = {
        DisputeReasonCode.FRAUDULENT_ACTIVITY: (
            "Transaction was authenticated against active verified customer session with "
            "low velocity risk signals and matching historical payment method."
        ),
        DisputeReasonCode.PRODUCT_NOT_RECEIVED: (
            "Merchant attached fulfillment proof and signed carrier delivery confirmation "
            "prior to the dispute response deadline."
        ),
        DisputeReasonCode.NOT_AS_DESCRIBED: (
            "Product specification, terms of service acceptance, and prior customer receipt "
            "corroborate delivered scope."
        ),
        DisputeReasonCode.DUPLICATE_PROCESSING: (
            "Idempotency key enforcement confirms unique gateway reference per settled charge."
        ),
        DisputeReasonCode.SUBSCRIPTION_CANCELLED: (
            "Subscription billing logs show renewal executed prior to recorded cancellation."
        ),
    }

    def __init__(self, session: Session) -> None:
        self.session = session

    def compile_dossier(
        self,
        dispute: DisputeCase,
        *,
        now: datetime | None = None,
    ) -> RepresentmentDossier:
        """Build representment checklist, win-strength score, and narrative from DB state."""
        payment = self.session.execute(
            select(Payment).where(Payment.payment_reference == dispute.payment_reference)
        ).scalar_one_or_none()
        if payment is None:
            raise NotFoundError(
                "Payment not found while compiling chargeback dossier.",
                details={"payment_reference": dispute.payment_reference},
            )

        merchant = self.session.execute(
            select(Merchant).where(Merchant.id == payment.merchant_id)
        ).scalar_one_or_none()
        customer = self.session.execute(
            select(User).where(User.id == payment.customer_user_id)
        ).scalar_one_or_none()
        tx = self.session.execute(
            select(Transaction).where(Transaction.payment_id == payment.id)
        ).scalar_one_or_none()

        has_gateway_ref = bool(payment.gateway_reference)
        has_verified_cust = bool(customer and customer.is_verified)
        has_evidence = len(dispute.evidence_items) > 0
        has_ledger_tx = tx is not None

        checklist = [
            DefenseChecklistItem(
                code="GATEWAY_AUTH_TRACE",
                satisfied=has_gateway_ref,
                summary=f"Gateway reference: {payment.gateway_reference or 'missing'}",
                weight_points=25,
            ),
            DefenseChecklistItem(
                code="CUSTOMER_VERIFIED_IDENTITY",
                satisfied=has_verified_cust,
                summary="Customer email & account verified prior to capture"
                if has_verified_cust
                else "Customer account unverified",
                weight_points=25,
            ),
            DefenseChecklistItem(
                code="LEDGER_SETTLEMENT_RECORD",
                satisfied=has_ledger_tx,
                summary=f"Transaction record: {tx.transaction_reference if tx else 'none'}",
                weight_points=20,
            ),
            DefenseChecklistItem(
                code="MERCHANT_EVIDENCE_ATTACHED",
                satisfied=has_evidence,
                summary=f"{len(dispute.evidence_items)} merchant evidence attachment(s) attached.",
                weight_points=30,
            ),
        ]

        score = sum(item.weight_points for item in checklist if item.satisfied)
        if score >= 75:
            rec = "CONTEST_WITH_REPRESENTMENT"
        elif score >= 45:
            rec = "GATHER_ADDITIONAL_PROOF"
        else:
            rec = "CONSIDER_ACCEPTING_LIABILITY"

        template = self.REASON_TEMPLATES.get(dispute.reason_code, "Standard dispute review.")
        narrative = (
            f"{template} Captured {payment.captured_amount} {payment.currency} "
            f"under ref {payment.payment_reference}; dossier score={score}/100."
        )

        return RepresentmentDossier(
            dossier_reference=generate_reference("dos"),
            dispute_reference=dispute.dispute_reference,
            payment_reference=payment.payment_reference,
            reason_code=dispute.reason_code,
            merchant_legal_name=merchant.legal_name if merchant else "Simulated Merchant",
            customer_email_masked=mask_email(customer.email) if customer else "***",
            disputed_amount=dispute.disputed_amount,
            currency=dispute.currency,
            strength_score=score,
            recommendation=rec,
            checklist=checklist,
            narrative_summary=narrative,
            compiled_at=now or datetime.now(UTC),
        )

    @staticmethod
    def render_pdf(dossier: RepresentmentDossier) -> bytes:
        """Render the chargeback defense dossier as a structured ReportLab PDF packet."""
        if not dossier.checklist:
            raise ValidationError("Dossier checklist cannot be empty.")

        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        y = 750
        c.setFont("Helvetica-Bold", 14)
        c.drawString(50, y, "PAYFLOW CHARGEBACK REPRESENTMENT DOSSIER")
        y -= 24

        c.setFont("Helvetica", 10)
        c.drawString(50, y, f"Dossier Ref: {dossier.dossier_reference}")
        c.drawString(320, y, f"Dispute Ref: {dossier.dispute_reference}")
        y -= 16
        c.drawString(50, y, f"Merchant: {dossier.merchant_legal_name}")
        c.drawString(320, y, f"Payment Ref: {dossier.payment_reference}")
        y -= 16
        c.drawString(50, y, f"Reason: {dossier.reason_code.value}")
        c.drawString(320, y, f"Strength Score: {dossier.strength_score}/100")
        y -= 16
        c.drawString(50, y, f"Recommendation: {dossier.recommendation}")
        c.drawString(320, y, f"Customer: {dossier.customer_email_masked}")
        y -= 24

        c.setFont("Helvetica-Bold", 10)
        c.drawString(50, y, "Defense Narrative:")
        y -= 14
        c.setFont("Helvetica", 9)
        c.drawString(50, y, dossier.narrative_summary[:95])
        y -= 24

        c.setFont("Helvetica-Bold", 10)
        c.drawString(50, y, "Evidentiary Checklist:")
        y -= 16
        c.setFont("Helvetica", 9)
        for item in dossier.checklist:
            mark = "[PASS]" if item.satisfied else "[MISS]"
            line_txt = f"{mark} {item.code} ({item.weight_points} pts) - {item.summary[:58]}"
            c.drawString(50, y, line_txt)
            y -= 15

        c.showPage()
        c.save()
        return buf.getvalue()
