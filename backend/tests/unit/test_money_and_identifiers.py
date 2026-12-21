"""Unit tests for decimal-safe money operations, identifiers, and data masking."""

from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import (
    generate_api_key,
    generate_reference,
    hash_api_key,
    hash_request_payload,
)
from app.core.masking import (
    mask_account_reference,
    mask_email,
    mask_ip_address,
    mask_phone,
    mask_sensitive_payload,
)
from app.core.money import (
    Money,
    allocate_proportionally,
    calculate_fee,
    quantize_amount,
    to_decimal,
    validate_positive_amount,
)


def test_to_decimal_rejects_floats() -> None:
    """Float inputs must be rejected to guarantee financial precision."""
    with pytest.raises(ValidationError):
        to_decimal(12.34)  # type: ignore[arg-type]
    assert to_decimal("12.34") == Decimal("12.34")
    assert to_decimal(100) == Decimal("100")


def test_money_quantization_and_currency_arithmetic() -> None:
    """Money operations enforce currency matching and proper ISO-4217 rounding."""
    usd_a = Money.of("10.125", Currency.USD)
    usd_b = Money.of("4.87", Currency.USD)
    assert usd_a.amount == Decimal("10.13")
    total = usd_a + usd_b
    assert total.amount == Decimal("15.00")
    assert total.to_minor_units() == 1500
    assert Money.from_minor_units(1500, Currency.USD) == total
    assert total.format_display() == "$15.00"

    jpy = Money.of("199.6", Currency.JPY)
    assert jpy.amount == Decimal("200")
    assert jpy.to_minor_units() == 200
    assert jpy.format_display() == "¥200"

    with pytest.raises(ValidationError):
        _ = usd_a + jpy


def test_fee_and_proportional_allocation_no_penny_loss() -> None:
    """Proportional allocation must preserve exact penny sum."""
    fee = calculate_fee(Decimal("100.00"), Decimal("0.0250"), Decimal("0.30"), Currency.USD)
    assert fee == Decimal("2.80")

    parts = allocate_proportionally(Decimal("100.00"), [1, 1, 1], Currency.USD)
    assert sum(parts) == Decimal("100.00")
    assert parts == [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")]

    validated = validate_positive_amount("25.5", Currency.EUR, min_amount=Decimal("1.00"))
    assert validated == Decimal("25.50")
    assert quantize_amount("10.005", Currency.USD) == Decimal("10.01")


def test_reference_and_idempotency_hashing() -> None:
    """References have proper prefixes and payload hashing is key-order invariant."""
    ref = generate_reference("pay")
    assert ref.startswith("pay_")
    assert len(ref) > 15

    h1 = hash_request_payload({"amount": "100.00", "currency": "USD"})
    h2 = hash_request_payload({"currency": "USD", "amount": "100.00"})
    assert h1 == h2
    assert len(h1) == 64

    raw_key, prefix, key_hash = generate_api_key()
    assert raw_key.startswith("pf_sim_")
    assert raw_key.startswith(prefix)
    assert hash_api_key(raw_key) == key_hash


def test_masking_utilities() -> None:
    """Masking helpers hide PII while keeping safe diagnostic suffixes."""
    assert mask_email("alice@example.com") == "a***e@example.com"
    assert mask_phone("+1 (555) 123-4567") == "*******4567"
    assert mask_account_reference("WALLET-987654321") == "************4321"
    assert mask_ip_address("192.168.10.45") == "192.168.xxx.xxx"
    masked = mask_sensitive_payload(
        {"user": "bob", "api_key": "secret", "nested": {"token": "abc"}}
    )
    assert masked["user"] == "bob"
    assert masked["api_key"] == "***MASKED***"
    assert masked["nested"]["token"] == "***MASKED***"
