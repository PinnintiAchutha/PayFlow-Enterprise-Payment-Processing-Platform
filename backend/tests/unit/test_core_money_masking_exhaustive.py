"""Exhaustive parameterized unit tests for core Decimal money, masking, and identifiers."""

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

import pytest

from app.core.constants import CURRENCY_MINOR_UNITS, CURRENCY_SYMBOLS, Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import (
    generate_api_key,
    generate_reference,
    generate_uuid,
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
    get_currency_exponent,
    quantize_amount,
    to_decimal,
    validate_positive_amount,
)


@pytest.mark.parametrize("currency", list(Currency))
def test_currency_exponents_and_zero_quantization_across_all_currencies(
    currency: Currency,
) -> None:
    """Verify quantization exponent and display formatting for every supported currency."""
    minor = CURRENCY_MINOR_UNITS[currency]
    exponent = get_currency_exponent(currency)
    expected_exponent = Decimal("1") if minor == 0 else Decimal(f"1e-{minor}")
    assert exponent == expected_exponent

    zero = Money.zero(currency)
    assert zero.amount == Decimal("0").quantize(expected_exponent)
    assert CURRENCY_SYMBOLS[currency] in zero.format_display()

    unit = Money.of("1234.567", currency)
    if minor == 0:
        assert unit.amount == Decimal("1235")
        assert unit.to_minor_units() == 1235
        assert Money.from_minor_units(1235, currency).amount == Decimal("1235")
    else:
        assert unit.amount == Decimal("1234.57")
        assert unit.to_minor_units() == 123457
        assert Money.from_minor_units(123457, currency).amount == Decimal("1234.57")


@pytest.mark.parametrize(
    "bad_input",
    [
        10.25,
        0.1,
        float("nan"),
        float("inf"),
        float("-inf"),
        "not-a-number",
        "NaN",
        "Infinity",
        "-Infinity",
        "",
        "   ",
        None,
        object(),
    ],
)
def test_to_decimal_rejects_floats_non_finite_and_invalid_inputs(bad_input: object) -> None:
    """Monetary parser must strictly reject IEEE floats, NaN, Infinity, and malformed values."""
    with pytest.raises(ValidationError):
        to_decimal(bad_input)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw_val", "currency", "expected"),
    [
        ("100", Currency.USD, Decimal("100.00")),
        ("100.005", Currency.USD, Decimal("100.01")),
        ("100.015", Currency.USD, Decimal("100.02")),
        (Decimal("99.994"), Currency.EUR, Decimal("99.99")),
        (250, Currency.INR, Decimal("250.00")),
        ("999.5", Currency.JPY, Decimal("1000")),
        ("998.5", Currency.JPY, Decimal("999")),
        ("0.001", Currency.GBP, Decimal("0.00")),
    ],
)
def test_quantize_amount_half_up_and_jpy_rules(
    raw_val: object, currency: Currency, expected: Decimal
) -> None:
    """Check default ROUND_HALF_UP precision and explicit ROUND_HALF_EVEN option."""
    assert quantize_amount(raw_val, currency) == expected  # type: ignore[arg-type]
    assert (
        quantize_amount("100.005", Currency.USD, rounding=ROUND_HALF_EVEN)
        == Decimal("100.00")
    )
    assert (
        quantize_amount("998.5", Currency.JPY, rounding=ROUND_HALF_EVEN)
        == Decimal("998")
    )


def test_validate_positive_amount_boundary_conditions() -> None:
    """Enforce strictly positive check and inclusive min/max range bounds."""
    assert validate_positive_amount("0.01", Currency.USD) == Decimal("0.01")
    assert (
        validate_positive_amount(
            "50.00",
            Currency.EUR,
            min_amount=Decimal("50.00"),
            max_amount=Decimal("50.00"),
        )
        == Decimal("50.00")
    )

    for non_positive in ("0", "0.00", "-0.01", "-500", "0.004"):
        with pytest.raises(ValidationError, match="greater than zero"):
            validate_positive_amount(non_positive, Currency.USD)

    with pytest.raises(ValidationError, match="below minimum"):
        validate_positive_amount("9.99", Currency.USD, min_amount=Decimal("10.00"))

    with pytest.raises(ValidationError, match="exceeds maximum"):
        validate_positive_amount("100.01", Currency.USD, max_amount=Decimal("100.00"))


@pytest.mark.parametrize(
    ("amount", "rate", "fixed", "currency", "expected"),
    [
        (Decimal("100.00"), Decimal("0.029"), Decimal("0.30"), Currency.USD, Decimal("3.20")),
        (Decimal("1.00"), Decimal("0.025"), Decimal("0.00"), Currency.USD, Decimal("0.03")),
        (Decimal("1000"), Decimal("0.029"), Decimal("50"), Currency.JPY, Decimal("79")),
        (Decimal("250.00"), Decimal("0.015"), Decimal("0.00"), Currency.GBP, Decimal("3.75")),
    ],
)
def test_calculate_fee_half_up_quantization(
    amount: Decimal,
    rate: Decimal,
    fixed: Decimal,
    currency: Currency,
    expected: Decimal,
) -> None:
    """Verify percentage + fixed fee calculation rounds half-up consistently."""
    assert calculate_fee(amount, rate, fixed, currency) == expected


@pytest.mark.parametrize(
    ("total", "weights", "currency"),
    [
        (Decimal("100.00"), [1, 1, 1], Currency.USD),
        (Decimal("0.01"), [1, 1, 1], Currency.USD),
        (Decimal("0.05"), [3, 3, 4], Currency.EUR),
        (Decimal("1000.00"), [Decimal("70"), Decimal("20"), Decimal("10")], Currency.INR),
        (Decimal("999"), [1, 2, 3, 4, 5], Currency.JPY),
        (Decimal("10.00"), [0, 1, 2], Currency.GBP),
        (Decimal("12345.67"), [17, 31, 52], Currency.SGD),
    ],
)
def test_allocate_proportionally_never_loses_or_creates_minor_units(
    total: Decimal,
    weights: list[Decimal | int],
    currency: Currency,
) -> None:
    """Verify largest-remainder allocation always sums exactly to total."""
    parts = allocate_proportionally(total, weights, currency)
    assert len(parts) == len(weights)
    assert all(p >= Decimal("0") for p in parts)
    assert sum(parts, Decimal("0")) == quantize_amount(total, currency)

    # Zero weights get zero allocation
    for weight, part in zip(weights, parts, strict=True):
        if to_decimal(weight) == Decimal("0"):
            assert part == Decimal("0").quantize(get_currency_exponent(currency))


def test_allocate_proportionally_validation_errors() -> None:
    """Reject empty, negative, or zero-sum allocation weight vectors."""
    with pytest.raises(ValidationError, match="empty"):
        allocate_proportionally(Decimal("10.00"), [])
    with pytest.raises(ValidationError, match="non-negative"):
        allocate_proportionally(Decimal("10.00"), [1, -1])
    with pytest.raises(ValidationError, match="positive"):
        allocate_proportionally(Decimal("10.00"), [0, 0])


def test_money_value_object_arithmetic_currency_safety_and_formatting() -> None:
    """Check immutable Money operations, currency mismatch protection, and formatting."""
    a = Money.of("1000.25", Currency.USD)
    b = Money.of("249.75", Currency.USD)
    added = a + b
    assert added.amount == Decimal("1250.00")
    assert added.format_display() == "$1,250.00"

    subtracted = a - b
    assert subtracted.amount == Decimal("750.50")

    scaled = Money.of("10.00", Currency.EUR).multiply("0.3335", rounding=ROUND_HALF_UP)
    assert scaled.amount == Decimal("3.34")
    assert scaled.currency == Currency.EUR

    eur = Money.of("10.00", Currency.EUR)
    with pytest.raises(ValidationError, match="Currency mismatch"):
        _ = a + eur
    with pytest.raises(ValidationError, match="Currency mismatch"):
        _ = a - eur

    # Dataclass should be frozen
    with pytest.raises(AttributeError):
        a.amount = Decimal("1.00")  # type: ignore[misc]


@pytest.mark.parametrize(
    ("raw_email", "expected"),
    [
        ("alice@example.com", "a***e@example.com"),
        ("ab@example.com", "a*@example.com"),
        ("a@example.com", "*@example.com"),
        ("@example.com", "*@example.com"),
        ("invalid-email", "***"),
        ("longusername@corp.payflow.test", "l**********e@corp.payflow.test"),
    ],
)
def test_mask_email_variants(raw_email: str, expected: str) -> None:
    """Verify email local-part masking across short, long, and invalid addresses."""
    assert mask_email(raw_email) == expected


@pytest.mark.parametrize(
    ("raw_phone", "expected"),
    [
        ("+1 (555) 123-4567", "*******4567"),
        ("1234", "****"),
        ("99", "****"),
        ("+91-9876543210", "********3210"),
        ("no-digits", "****"),
    ],
)
def test_mask_phone_variants(raw_phone: str, expected: str) -> None:
    """Verify phone masking retains at most four trailing digits."""
    assert mask_phone(raw_phone) == expected


@pytest.mark.parametrize(
    ("ref", "tail", "expected"),
    [
        ("acct_123456789", 4, "**********6789"),
        ("  tok_4242  ", 4, "****4242"),
        ("1234", 4, "****"),
        ("ab", 4, "**"),
    ],
)
def test_mask_account_reference_variants(ref: str, tail: int, expected: str) -> None:
    """Verify account/token masking preserves only requested trailing characters."""
    assert mask_account_reference(ref, visible_tail=tail) == expected


@pytest.mark.parametrize(
    ("ip_val", "expected"),
    [
        ("192.168.10.44", "192.168.xxx.xxx"),
        ("10.0.1.2", "10.0.xxx.xxx"),
        ("2001:0db8:85a3:0000:0000:8a2e:0370:7334", "2001:0db8:****:****"),
        ("localhost", "***"),
        ("1.2.3", "***"),
    ],
)
def test_mask_ip_address_variants(ip_val: str, expected: str) -> None:
    """Verify IPv4 and IPv6 host octets/segments are redacted."""
    assert mask_ip_address(ip_val) == expected


def test_mask_sensitive_payload_nested_and_custom_fields() -> None:
    """Verify nested dictionaries and custom sensitive field names are masked cleanly."""
    original = {
        "user": "alice",
        "password": "my-secret-password",
        "metadata": {
            "api_key": "pf_sim_live_abc",
            "token": None,
            "nested": {"iban": "DE89370400440532013000", "amount": "25.00"},
        },
        "custom_ssn": "123-45-6789",
    }
    masked = mask_sensitive_payload(original)
    assert masked["user"] == "alice"
    assert masked["password"] == "***MASKED***"
    assert masked["metadata"]["api_key"] == "***MASKED***"
    assert masked["metadata"]["token"] is None
    assert masked["metadata"]["nested"]["iban"] == "***MASKED***"
    assert masked["metadata"]["nested"]["amount"] == "25.00"
    assert masked["custom_ssn"] == "123-45-6789"
    # Original dictionary must not be mutated in place
    assert original["password"] == "my-secret-password"

    custom_masked = mask_sensitive_payload(original, fields={"custom_ssn"})
    assert custom_masked["custom_ssn"] == "***MASKED***"
    assert custom_masked["password"] == "my-secret-password"


def test_identifier_generators_and_deterministic_hashing() -> None:
    """Verify UUID uniqueness, prefix references, payload digest determinism, and API keys."""
    uuids = {generate_uuid() for _ in range(200)}
    assert len(uuids) == 200

    refs = [generate_reference("_PAY_") for _ in range(50)]
    assert len(set(refs)) == 50
    for ref in refs:
        prefix_part, date_part, hex_part = ref.split("_")
        assert prefix_part == "pay"
        assert len(date_part) == 8 and date_part.isdigit()
        assert len(hex_part) == 12

    # Order-independent canonical JSON digest
    h1 = hash_request_payload({"b": 2, "a": {"z": 9, "y": 8}})
    h2 = hash_request_payload({"a": {"y": 8, "z": 9}, "b": 2})
    h3 = hash_request_payload({"a": {"y": 8, "z": 10}, "b": 2})
    assert h1 == h2
    assert len(h1) == 64
    assert h1 != h3

    raw_key, key_prefix, key_hash = generate_api_key("pf_sim")
    assert raw_key.startswith("pf_sim_")
    assert raw_key.startswith(key_prefix)
    assert len(key_prefix) == 14
    assert key_hash == hash_api_key(raw_key)
    assert len(key_hash) == 64
