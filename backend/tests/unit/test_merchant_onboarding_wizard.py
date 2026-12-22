"""Unit tests for Multi-Step Merchant KYB Onboarding Wizard & MCC Underwriting."""

from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, ValidationError
from app.merchants.onboarding_wizard import MCCRiskTier, MerchantOnboardingWizard


def test_onboarding_prohibits_blocked_mcc_and_enforces_completion_gate() -> None:
    """Block prohibited MCCs, enforce 100% step completion, and lock post-submission edits."""
    wizard = MerchantOnboardingWizard()

    with pytest.raises(ValidationError, match="PROHIBITED"):
        wizard.start_application(
            owner_user_id="usr_1",
            business_name="Unlicensed Dice Club",
            mcc_code="7995",
            country_code="US",
        )

    app = wizard.start_application(
        owner_user_id="usr_1",
        business_name="SkyRoute Travel Bookings",
        mcc_code="4722",  # ELEVATED
        country_code="US",
        settlement_currency=Currency.USD,
    )
    assert app.risk_tier == MCCRiskTier.ELEVATED
    assert app.completion_percent == 25

    # Submitting incomplete application blocked cleanly
    with pytest.raises(ValidationError, match="completed"):
        wizard.submit_for_compliance(app.application_reference)

    # UBO disclosure requires >=25% and <=100%
    with pytest.raises(ValidationError, match="25.00%"):
        wizard.record_ubo_disclosure(
            app.application_reference,
            owners=[("Minor Holder", Decimal("15.00"))],
        )

    wizard.record_ubo_disclosure(
        app.application_reference,
        owners=[("Maya Patel", Decimal("60.00")), ("Liam Chen", Decimal("40.00"))],
    )
    assert app.completion_percent == 50

    wizard.link_simulated_payout_bank(
        app.application_reference,
        simulated_iban_or_routing="US89SIMACCT98765432",
    )
    assert app.simulated_iban_last4 == "5432"
    assert app.completion_percent == 75

    wizard.quote_and_accept_pricing(
        app.application_reference,
        projected_monthly_volume=Decimal("400000.00"),
    )
    assert app.fee_preset is not None
    assert app.fee_preset.preset_code == "ENTERPRISE_PLUS"
    assert app.fee_preset.rolling_reserve_rate == Decimal("0.10")
    assert app.fee_preset.settlement_delay_days == 7
    assert app.completion_percent == 100

    submitted = wizard.submit_for_compliance(app.application_reference)
    assert submitted.submitted_to_kyc is True

    # Post-submission mutations rejected
    with pytest.raises(ConflictError):
        wizard.link_simulated_payout_bank(
            app.application_reference,
            simulated_iban_or_routing="US89SIMACCT00001111",
        )
