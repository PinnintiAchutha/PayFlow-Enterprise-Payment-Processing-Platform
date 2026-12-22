"""Unit and DB integration tests for Chargeback Representment Dossier Compiler."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Currency, MerchantStatus, PaymentMethod
from app.core.exceptions import NotFoundError
from app.core.seeder import EnterpriseSeeder
from app.fraud.disputes import DisputeCaseManager, DisputeReasonCode
from app.fraud.evidence_compiler import ChargebackEvidenceCompiler
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.service import PaymentService
from app.schemas.payments import PaymentInitiateRequest


def test_chargeback_dossier_synthesis_scoring_and_pdf_export(
    db_session: Session, test_settings: Settings
) -> None:
    """Synthesize chargeback representment dossier from live DB payment & generate PDF."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    cust = db_session.query(User).filter(User.username == "alice_buyer").first()
    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert cust is not None and merch is not None

    pay_svc = PaymentService(db_session, settings=test_settings)
    payment, _ = pay_svc.initiate_payment(
        customer_user_id=cust.id,
        payload=PaymentInitiateRequest(
            merchant_id=merch.id,
            amount=Decimal("240.00"),
            currency=Currency.USD,
            payment_method=PaymentMethod.SIMULATED_CARD,
        ),
        idempotency_key="dossier-pay-01",
    )

    dsp_mgr = DisputeCaseManager()
    case = dsp_mgr.open_dispute(
        payment_reference=payment.payment_reference,
        merchant_id=merch.id,
        customer_user_id=cust.id,
        captured_amount=payment.captured_amount,
        disputed_amount=Decimal("240.00"),
        currency=Currency.USD,
        reason_code=DisputeReasonCode.PRODUCT_NOT_RECEIVED,
    )

    compiler = ChargebackEvidenceCompiler(db_session)
    # Without merchant attachment -> partial score (70/100)
    pre_dossier = compiler.compile_dossier(case)
    assert pre_dossier.strength_score == 70
    assert pre_dossier.recommendation == "GATHER_ADDITIONAL_PROOF"

    # Attach delivery evidence -> 100/100 strong representment recommendation
    dsp_mgr.submit_evidence(
        dispute_reference=case.dispute_reference,
        evidence_type="delivery_proof",
        summary="Signed courier delivery receipt matching billing postal code.",
        submitted_by="merchant_owner",
    )
    strong_dossier = compiler.compile_dossier(case)
    assert strong_dossier.strength_score == 100
    assert strong_dossier.recommendation == "CONTEST_WITH_REPRESENTMENT"
    assert "@" in strong_dossier.customer_email_masked

    pdf_bytes = compiler.render_pdf(strong_dossier)
    assert pdf_bytes.startswith(b"%PDF-1.")
    assert len(pdf_bytes) > 900

    # Missing payment reference cleanly raises NotFoundError
    case.payment_reference = "pay_nonexistent_ref"
    with pytest.raises(NotFoundError):
        compiler.compile_dossier(case)
