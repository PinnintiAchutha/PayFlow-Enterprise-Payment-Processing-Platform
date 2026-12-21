"""Unit tests for TieredVolumePricingEngine and TaxJurisdictionEngine."""

from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.payments.pricing import TaxJurisdictionEngine, TieredVolumePricingEngine


def test_tiered_volume_pricing_and_interchange_split() -> None:
    engine = TieredVolumePricingEngine()

    std = engine.calculate_fee(
        amount=Decimal("1000.00"),
        currency=Currency.USD,
        monthly_volume=Decimal("5000.00"),
    )
    assert std.tier_name == "Standard"
    assert std.total_fee == Decimal("29.30")
    assert std.interchange_cost + std.scheme_fee + std.platform_markup == std.total_fee
    assert std.total_fee + std.net_merchant_amount == std.gross_amount

    ent = engine.calculate_fee(
        amount=Decimal("1000.00"),
        currency=Currency.USD,
        monthly_volume=Decimal("300000.00"),
    )
    assert ent.tier_name == "Enterprise"
    assert ent.total_fee == Decimal("18.70")
    assert ent.net_merchant_amount == Decimal("981.30")


def test_tax_jurisdiction_exclusive_and_inclusive_identities() -> None:
    tax = TaxJurisdictionEngine()

    exc = tax.calculate(
        amount=Decimal("100.00"),
        jurisdiction="IN",
        currency=Currency.INR,
        tax_inclusive=False,
    )
    assert exc.tax_amount == Decimal("18.00")
    assert exc.total_amount == Decimal("118.00")

    inc = tax.calculate(
        amount=Decimal("120.00"),
        jurisdiction="GB",
        currency=Currency.GBP,
        tax_inclusive=True,
    )
    assert inc.subtotal_amount == Decimal("100.00")
    assert inc.tax_amount == Decimal("20.00")
    assert inc.subtotal_amount + inc.tax_amount == inc.total_amount

    with pytest.raises(ValidationError):
        tax.calculate(amount=Decimal("50.00"), jurisdiction="UNKNOWN")
