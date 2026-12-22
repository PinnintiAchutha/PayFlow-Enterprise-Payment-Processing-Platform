"""Unit tests for GatewayFileParser and ReconciliationToleranceEngine."""

from decimal import Decimal

import pytest

from app.core.constants import Currency, ReconciliationStatus
from app.core.exceptions import ValidationError
from app.reconciliation.engine import ReconciliationMatchResult
from app.reconciliation.parsers import GatewayFileParser
from app.reconciliation.rules import (
    ReconciliationToleranceEngine,
    ReconciliationTolerancePolicy,
)


def test_gateway_csv_and_json_parsers_validate_totals_and_duplicates() -> None:
    csv_body = (
        "payment_reference,gateway_amount,gateway_status\n"
        "pay_001,100.50,completed\n"
        "pay_002,49.50,completed\n"
        "pay_001,100.50,completed\n"
    )
    parsed_csv = GatewayFileParser.parse_csv(
        csv_body,
        currency=Currency.USD,
        expected_total=Decimal("250.50"),
    )
    assert len(parsed_csv.snapshots) == 3
    assert parsed_csv.total_gateway_volume == Decimal("250.50")
    assert parsed_csv.duplicate_references == ["pay_001"]

    with pytest.raises(ValidationError):
        GatewayFileParser.parse_csv("bad_col,amount\nx,10.00\n")

    with pytest.raises(ValidationError):
        GatewayFileParser.parse_csv(csv_body, expected_total=Decimal("999.00"))

    json_body = (
        '{"records":[{"payment_reference":"pay_10","gateway_amount":"75.00",'
        '"gateway_status":"completed"}]}'
    )
    parsed_json = GatewayFileParser.parse_json(json_body, expected_total=Decimal("75.00"))
    assert parsed_json.total_gateway_volume == Decimal("75.00")


def test_reconciliation_tolerance_engine_classifies_penny_rounding_vs_material_gap() -> None:
    engine = ReconciliationToleranceEngine(
        ReconciliationTolerancePolicy(
            max_minor_variance=Decimal("0.05"),
            max_bps_variance=10,
        )
    )

    penny_gap = ReconciliationMatchResult(
        transaction_id="tx_1",
        payment_reference="pay_1",
        internal_amount=Decimal("100.00"),
        gateway_amount=Decimal("99.97"),
        status=ReconciliationStatus.DISCREPANCY,
        discrepancy_type="amount_mismatch",
    )
    small_eval = engine.classify(penny_gap)
    assert small_eval.within_tolerance is True
    assert small_eval.variance_amount == Decimal("0.03")
    assert small_eval.recommended_resolution is not None

    large_gap = ReconciliationMatchResult(
        transaction_id="tx_2",
        payment_reference="pay_2",
        internal_amount=Decimal("100.00"),
        gateway_amount=Decimal("88.00"),
        status=ReconciliationStatus.DISCREPANCY,
        discrepancy_type="amount_mismatch",
    )
    big_eval = engine.classify(large_gap)
    assert big_eval.within_tolerance is False
    assert big_eval.variance_amount == Decimal("12.00")
    assert big_eval.recommended_resolution is None
