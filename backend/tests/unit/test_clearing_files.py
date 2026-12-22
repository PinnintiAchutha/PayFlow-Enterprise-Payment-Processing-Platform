"""Unit tests for simulated NACHA ACH and SEPA XML pain.001 clearing manifest builders."""

import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.settlements.clearing_files import (
    ClearingPayoutInstruction,
    SimulatedClearingFileGenerator,
)


def test_simulated_ach_and_sepa_clearing_manifests_control_totals_and_masking() -> None:
    """Verify ACH line formatting, SEPA XML parseability, control totals, and account masking."""
    t0 = datetime(2026, 11, 5, 16, 0, tzinfo=UTC)
    usd_payouts = [
        ClearingPayoutInstruction(
            settlement_reference="stl_20261105_01",
            merchant_code="mrc_alpha",
            beneficiary_name="Alpha SaaS LLC",
            masked_account_tail4="998877661234",
            amount=Decimal("1250.50"),
            currency=Currency.USD,
        ),
        ClearingPayoutInstruction(
            settlement_reference="stl_20261105_02",
            merchant_code="mrc_beta",
            beneficiary_name="Beta Cloud Inc",
            masked_account_tail4="445566779876",
            amount=Decimal("749.50"),
            currency=Currency.USD,
        ),
    ]
    ach = SimulatedClearingFileGenerator.build_simulated_ach_batch(usd_payouts, now=t0)
    assert ach.entry_count == 2
    assert ach.total_amount == Decimal("2000.00")
    assert ach.total_minor_units == 200000
    assert "99887766" not in ach.content
    assert "********1234" in ach.content
    assert ach.content.splitlines()[-1].startswith("9000001")

    eur_payouts = [
        ClearingPayoutInstruction(
            settlement_reference="stl_eur_01",
            merchant_code="mrc_eu",
            beneficiary_name="Euro Commerce GmbH",
            masked_account_tail4="DE89370400440532013000",
            amount=Decimal("410.25"),
            currency=Currency.EUR,
        )
    ]
    sepa = SimulatedClearingFileGenerator.build_simulated_sepa_xml(eur_payouts, now=t0)
    assert sepa.entry_count == 1
    assert sepa.total_amount == Decimal("410.25")
    assert "DE893704" not in sepa.content

    root = ET.fromstring(sepa.content)
    ctrl_sum = root.findtext(".//CtrlSum")
    assert ctrl_sum == "410.25"
    assert root.findtext(".//EndToEndId") == "stl_eur_01"


def test_clearing_generator_rejects_empty_and_currency_mismatch() -> None:
    """Enforce non-empty instruction list and strict rail currency uniformity."""
    with pytest.raises(ValidationError, match="at least one"):
        SimulatedClearingFileGenerator.build_simulated_ach_batch([])

    with pytest.raises(ValidationError, match="Currency mismatch"):
        SimulatedClearingFileGenerator.build_simulated_sepa_xml(
            [
                ClearingPayoutInstruction(
                    settlement_reference="stl_bad_curr",
                    merchant_code="mrc_1",
                    beneficiary_name="Wrong Rail Co",
                    masked_account_tail4="11223344",
                    amount=Decimal("50.00"),
                    currency=Currency.USD,
                )
            ]
        )
