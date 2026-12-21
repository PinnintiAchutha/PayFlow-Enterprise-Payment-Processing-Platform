"""Unit tests for SimulatedFXRateEngine and FXRateRegistry."""

from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.payments.fx_engine import FXRateRegistry, SimulatedFXRateEngine


def test_fx_cross_rate_and_jpy_zero_minor_unit_quantization() -> None:
    engine = SimulatedFXRateEngine()

    same = engine.quote_conversion(
        amount=Decimal("250.00"),
        source_currency=Currency.USD,
        target_currency=Currency.USD,
    )
    assert same.net_converted_amount == Decimal("250.00")
    assert same.fx_fee_target_amount == Decimal("0.00")

    jpy_quote = engine.quote_conversion(
        amount=Decimal("100.00"),
        source_currency=Currency.EUR,
        target_currency=Currency.JPY,
        spread_bps=100,
    )
    # JPY uses 0 minor units cleanly
    assert jpy_quote.gross_converted_amount == jpy_quote.gross_converted_amount.quantize(
        Decimal("1")
    )
    assert (
        jpy_quote.gross_converted_amount - jpy_quote.net_converted_amount
        == jpy_quote.fx_fee_target_amount
    )


def test_fx_registry_overrides_consolidation_and_validation() -> None:
    reg = FXRateRegistry()
    reg.set_usd_rate(Currency.EUR, "0.800000")
    engine = SimulatedFXRateEngine(registry=reg)

    consolidated = engine.consolidate_to_reporting_currency(
        {
            Currency.USD: Decimal("100.00"),
            Currency.EUR: Decimal("80.00"),
        },
        reporting_currency=Currency.USD,
    )
    assert consolidated == Decimal("200.00")

    matrix = reg.snapshot_matrix()
    assert matrix["EUR"]["USD"] == Decimal("1.250000")

    with pytest.raises(ValidationError):
        reg.set_usd_rate(Currency.USD, "1.20")
    with pytest.raises(ValidationError):
        engine.quote_conversion(
            amount=Decimal("10.00"),
            source_currency=Currency.USD,
            target_currency=Currency.EUR,
            spread_bps=5000,
        )
    with pytest.raises(ValidationError):
        engine.quote_conversion(
            amount=0.123,  # type: ignore[arg-type]
            source_currency=Currency.USD,
            target_currency=Currency.EUR,
        )
