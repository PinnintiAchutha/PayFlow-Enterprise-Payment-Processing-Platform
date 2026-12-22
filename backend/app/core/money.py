"""Decimal-safe monetary arithmetic and currency utilities.

PayFlow never uses floating-point arithmetic for monetary values.
All amounts are represented with ``Decimal`` and quantized according to ISO-4217
minor unit rules.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

from app.core.constants import CURRENCY_MINOR_UNITS, CURRENCY_SYMBOLS, Currency
from app.core.exceptions import ValidationError


def to_decimal(value: Decimal | int | str) -> Decimal:
    """Safely coerce an integer, string, or Decimal to a Decimal (never float)."""
    if isinstance(value, float):
        raise ValidationError(
            "Floating-point values are forbidden for monetary calculations; pass Decimal or str."
        )
    try:
        dec = Decimal(value) if not isinstance(value, Decimal) else value
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid monetary value: {value!r}") from exc
    if not dec.is_finite():
        raise ValidationError("Monetary amount must be a finite number.")
    return dec


def get_currency_exponent(currency: Currency) -> Decimal:
    """Return quantization exponent for a supported currency (e.g. 0.01 or 1)."""
    minor_units = CURRENCY_MINOR_UNITS[currency]
    return Decimal("1") if minor_units == 0 else Decimal(10) ** (-minor_units)


def quantize_amount(
    amount: Decimal | int | str,
    currency: Currency = Currency.USD,
    *,
    rounding: str = ROUND_HALF_UP,
) -> Decimal:
    """Quantize a monetary amount to its currency's standard decimal places."""
    dec = to_decimal(amount)
    exponent = get_currency_exponent(currency)
    return dec.quantize(exponent, rounding=rounding)


def validate_positive_amount(
    amount: Decimal | int | str,
    currency: Currency = Currency.USD,
    *,
    min_amount: Decimal | None = None,
    max_amount: Decimal | None = None,
) -> Decimal:
    """Quantize and enforce strictly positive bounds on a monetary amount."""
    quantized = quantize_amount(amount, currency)
    if quantized <= Decimal("0"):
        raise ValidationError("Monetary amount must be greater than zero.")
    if min_amount is not None and quantized < min_amount:
        raise ValidationError(
            f"Amount {quantized} {currency.value} is below minimum {min_amount} {currency.value}."
        )
    if max_amount is not None and quantized > max_amount:
        raise ValidationError(
            f"Amount {quantized} {currency.value} exceeds maximum {max_amount} {currency.value}."
        )
    return quantized


def calculate_fee(
    amount: Decimal,
    rate: Decimal,
    fixed_fee: Decimal = Decimal("0"),
    currency: Currency = Currency.USD,
) -> Decimal:
    """Calculate percentage + fixed fee quantized safely for the target currency."""
    base = to_decimal(amount)
    fee_rate = to_decimal(rate)
    fixed = to_decimal(fixed_fee)
    raw_fee = (base * fee_rate) + fixed
    return quantize_amount(raw_fee, currency, rounding=ROUND_HALF_UP)


def allocate_proportionally(
    total: Decimal,
    weights: list[Decimal | int],
    currency: Currency = Currency.USD,
) -> list[Decimal]:
    """Split a monetary total across weighted buckets without losing minor units.

    Uses largest-remainder distribution so the returned parts always sum
    exactly to ``quantize_amount(total, currency)``.
    """
    if not weights:
        raise ValidationError("Allocation weights cannot be empty.")
    dec_weights = [to_decimal(w) for w in weights]
    if any(w < Decimal("0") for w in dec_weights):
        raise ValidationError("Allocation weights must be non-negative.")
    weight_sum = sum(dec_weights, Decimal("0"))
    if weight_sum <= Decimal("0"):
        raise ValidationError("Sum of allocation weights must be positive.")

    quantized_total = quantize_amount(total, currency)
    minor_units = CURRENCY_MINOR_UNITS[currency]
    scale = 10**minor_units
    total_minor = int(quantized_total * scale)

    raw_shares = [(total_minor * w) / weight_sum for w in dec_weights]
    floored = [int(share) for share in raw_shares]
    remainder = total_minor - sum(floored)

    remainders = sorted(
        enumerate(raw_shares),
        key=lambda pair: pair[1] - int(pair[1]),
        reverse=True,
    )
    for idx, _ in remainders[:remainder]:
        floored[idx] += 1

    exponent = get_currency_exponent(currency)
    return [(Decimal(part) / Decimal(scale)).quantize(exponent) for part in floored]


@dataclass(frozen=True, slots=True)
class Money:
    """Immutable decimal-safe money value object bound to an ISO-4217 currency."""

    amount: Decimal
    currency: Currency = Currency.USD

    def __post_init__(self) -> None:
        quantized = quantize_amount(self.amount, self.currency)
        object.__setattr__(self, "amount", quantized)

    @classmethod
    def of(cls, amount: Decimal | int | str, currency: Currency = Currency.USD) -> "Money":
        """Factory helper validating and quantizing an input amount."""
        return cls(amount=quantize_amount(amount, currency), currency=currency)

    @classmethod
    def zero(cls, currency: Currency = Currency.USD) -> "Money":
        """Return zero Money in the specified currency."""
        return cls(amount=Decimal("0"), currency=currency)

    def _assert_same_currency(self, other: "Money") -> None:
        if self.currency != other.currency:
            raise ValidationError(
                f"Currency mismatch: cannot combine {self.currency.value} "
                f"and {other.currency.value}."
            )

    def __add__(self, other: "Money") -> "Money":
        self._assert_same_currency(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: "Money") -> "Money":
        self._assert_same_currency(other)
        return Money(self.amount - other.amount, self.currency)

    def multiply(self, factor: Decimal | int | str, *, rounding: str = ROUND_HALF_EVEN) -> "Money":
        """Multiply monetary value by a scalar decimal factor."""
        dec_factor = to_decimal(factor)
        scaled = quantize_amount(self.amount * dec_factor, self.currency, rounding=rounding)
        return Money(scaled, self.currency)

    def to_minor_units(self) -> int:
        """Convert Money to integer minor units (e.g., $12.34 -> 1234)."""
        scale = 10 ** CURRENCY_MINOR_UNITS[self.currency]
        return int(self.amount * scale)

    @classmethod
    def from_minor_units(cls, minor_units: int, currency: Currency = Currency.USD) -> "Money":
        """Construct Money from integer minor units."""
        scale = Decimal(10 ** CURRENCY_MINOR_UNITS[currency])
        return cls(amount=Decimal(minor_units) / scale, currency=currency)

    def format_display(self) -> str:
        """Render human-friendly display string such as '$1,250.00'."""
        symbol = CURRENCY_SYMBOLS[self.currency]
        minor_units = CURRENCY_MINOR_UNITS[self.currency]
        return f"{symbol}{self.amount:,.{minor_units}f}"
