"""Unit tests for 1099-K TaxWithholdingEngine and TreasurySweepAutopilot."""

from decimal import Decimal

import pytest

from app.analytics.tax_reporting import (
    MerchantTaxProfileInput,
    TaxFilingStatus,
    TaxWithholding1099KEngine,
)
from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.settlements.treasury_sweep import TreasuryPoolAccount, TreasurySweepAutopilot


def test_1099k_federal_state_thresholds_and_backup_withholding() -> None:
    """Verify federal $20k+200tx, state $600 reporting, and 24% unverified TIN withholding."""
    # Below federal threshold (high volume, < 200 tx) in TX
    below = TaxWithholding1099KEngine.evaluate_merchant_filing(
        MerchantTaxProfileInput(
            merchant_id="m_tx",
            legal_name="Texas Small Shop",
            country_code="US",
            jurisdiction_code="US-TX",
            currency=Currency.USD,
            annual_gross_volume=Decimal("25000.00"),
            annual_transaction_count=50,
            tin_verified=False,
        )
    )
    assert below.filing_status == TaxFilingStatus.BELOW_THRESHOLD
    assert below.required_withholding_amount == Decimal("0.00")

    # State $600 threshold triggered in US-CA without TIN -> 24% withholding minus prior withheld
    ca_unverified = TaxWithholding1099KEngine.evaluate_merchant_filing(
        MerchantTaxProfileInput(
            merchant_id="m_ca",
            legal_name="California App LLC",
            country_code="US",
            jurisdiction_code="US-CA",
            currency=Currency.USD,
            annual_gross_volume=Decimal("1000.00"),
            annual_transaction_count=2,
            tin_verified=False,
            prior_year_withheld=Decimal("40.00"),
        )
    )
    assert ca_unverified.filing_status == TaxFilingStatus.WITHHOLDING_TRIGGERED
    assert ca_unverified.required_withholding_amount == Decimal("200.00")  # 240 - 40
    assert ca_unverified.net_after_withholding == Decimal("800.00")

    # Verified merchant meeting federal threshold -> REPORTABLE with 0 withholding
    fed_ok = TaxWithholding1099KEngine.evaluate_merchant_filing(
        MerchantTaxProfileInput(
            merchant_id="m_fed",
            legal_name="Verified National Co",
            country_code="US",
            jurisdiction_code="US-NY",
            currency=Currency.USD,
            annual_gross_volume=Decimal("85000.00"),
            annual_transaction_count=410,
            tin_verified=True,
        )
    )
    assert fed_ok.filing_status == TaxFilingStatus.REPORTABLE
    assert fed_ok.required_withholding_amount == Decimal("0.00")


def test_treasury_sweep_rebalances_surplus_and_deficits_preserving_total() -> None:
    """Confirm surplus spoke sweep funds underfunded payout spoke without changing pool sum."""
    hub = TreasuryPoolAccount(
        account_code="HUB_MASTER_USD",
        currency=Currency.USD,
        current_balance=Decimal("5000.00"),
        target_minimum_balance=Decimal("2000.00"),
        target_maximum_balance=Decimal("500000.00"),
        is_hub=True,
    )
    clearing_spoke = TreasuryPoolAccount(
        account_code="SPOKE_CLEARING_USD",
        currency=Currency.USD,
        current_balance=Decimal("15000.00"),
        target_minimum_balance=Decimal("1000.00"),
        target_maximum_balance=Decimal("10000.00"),  # $5k excess sweeps to hub
    )
    payout_spoke = TreasuryPoolAccount(
        account_code="SPOKE_PAYOUT_USD",
        currency=Currency.USD,
        current_balance=Decimal("1200.00"),
        target_minimum_balance=Decimal("4000.00"),  # needs $2800 top-up from hub
        target_maximum_balance=Decimal("20000.00"),
    )

    before_total = (
        hub.current_balance + clearing_spoke.current_balance + payout_spoke.current_balance
    )
    report = TreasurySweepAutopilot.run_rebalance(
        [hub, clearing_spoke, payout_spoke], currency=Currency.USD
    )
    after_total = (
        hub.current_balance + clearing_spoke.current_balance + payout_spoke.current_balance
    )

    assert before_total == after_total
    assert report.transfers_count == 2
    assert report.total_volume_moved == Decimal("7800.00")
    assert clearing_spoke.current_balance == Decimal("10000.00")
    assert payout_spoke.current_balance == Decimal("4000.00")
    assert hub.current_balance == Decimal("7200.00")
    assert report.unfunded_deficits == []

    with pytest.raises(ValidationError, match="exactly one hub"):
        TreasurySweepAutopilot.run_rebalance([clearing_spoke], currency=Currency.USD)
