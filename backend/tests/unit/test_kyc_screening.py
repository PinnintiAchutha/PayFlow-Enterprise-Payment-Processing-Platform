"""Unit tests for SimulatedComplianceScreener AML matching and UBO validation."""

from decimal import Decimal

import pytest

from app.audit.kyc_screening import (
    BeneficialOwner,
    ScreeningDecision,
    SimulatedComplianceScreener,
)
from app.core.exceptions import ValidationError


def test_compliance_screener_clear_review_and_sanctions_block() -> None:
    screener = SimulatedComplianceScreener()

    clean = screener.screen_merchant_onboarding(
        legal_name="BrightLeaf Coffee Roasters LLC",
        country_code="US",
        beneficial_owners=[
            BeneficialOwner(
                full_name="Jane Doe",
                ownership_percent=Decimal("60.00"),
                country_code="US",
                is_pep=False,
            ),
            BeneficialOwner(
                full_name="John Smith",
                ownership_percent=Decimal("40.00"),
                country_code="CA",
                is_pep=False,
            ),
        ],
    )
    assert clean.decision == ScreeningDecision.CLEAR
    assert clean.risk_points == 0

    pep_review = screener.screen_merchant_onboarding(
        legal_name="Alpine Ventures Corp",
        country_code="DE",
        beneficial_owners=[
            BeneficialOwner(
                full_name="Elena Minister",
                ownership_percent=Decimal("50.00"),
                country_code="DE",
                is_pep=True,
            )
        ],
    )
    assert pep_review.decision == ScreeningDecision.MANUAL_REVIEW
    assert any("PEP disclosure" in f for f in pep_review.findings)

    blocked = screener.screen_merchant_onboarding(
        legal_name="Orion Shell Holdings Ltd",
        country_code="US",
    )
    assert blocked.decision == ScreeningDecision.BLOCKED
    assert len(blocked.matches) == 1


def test_compliance_screener_rejects_invalid_ubo_ownership_totals() -> None:
    screener = SimulatedComplianceScreener()
    with pytest.raises(ValidationError):
        screener.screen_merchant_onboarding(
            legal_name="Valid Store Inc",
            country_code="US",
            beneficial_owners=[
                BeneficialOwner("A", Decimal("70.00"), "US"),
                BeneficialOwner("B", Decimal("40.00"), "US"),
            ],
        )
