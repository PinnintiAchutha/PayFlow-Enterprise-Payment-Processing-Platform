"""Tiered volume merchant fee pricing, interchange-plus, and regional tax calculator."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.money import quantize_amount, validate_positive_amount


@dataclass(frozen=True, slots=True)
class PricingTier:
    """Volume-based fee tier schedule."""

    tier_name: str
    min_monthly_volume: Decimal
    percentage_rate: Decimal
    fixed_fee: Decimal


DEFAULT_PRICING_TIERS: tuple[PricingTier, ...] = (
    PricingTier("Standard", Decimal("0.00"), Decimal("0.0290"), Decimal("0.30")),
    PricingTier("Growth", Decimal("25000.00"), Decimal("0.0240"), Decimal("0.25")),
    PricingTier("Enterprise", Decimal("250000.00"), Decimal("0.0185"), Decimal("0.20")),
    PricingTier("Strategic", Decimal("1000000.00"), Decimal("0.0145"), Decimal("0.15")),
)


@dataclass(frozen=True, slots=True)
class FeeQuote:
    """Detailed merchant processing fee decomposition."""

    tier_name: str
    gross_amount: Decimal
    interchange_cost: Decimal
    scheme_fee: Decimal
    platform_markup: Decimal
    total_fee: Decimal
    net_merchant_amount: Decimal
    currency: Currency


class TieredVolumePricingEngine:
    """Calculates tiered volume discounts and simulated interchange-plus cost splits."""

    def __init__(self, tiers: tuple[PricingTier, ...] | None = None) -> None:
        sorted_tiers = sorted(
            tiers or DEFAULT_PRICING_TIERS,
            key=lambda t: t.min_monthly_volume,
            reverse=True,
        )
        self.tiers = tuple(sorted_tiers)

    def resolve_tier(self, monthly_volume: Decimal) -> PricingTier:
        """Select highest qualifying PricingTier for ``monthly_volume``."""
        for tier in self.tiers:
            if monthly_volume >= tier.min_monthly_volume:
                return tier
        return self.tiers[-1]

    def calculate_fee(
        self,
        *,
        amount: Decimal,
        currency: Currency,
        monthly_volume: Decimal = Decimal("0.00"),
        interchange_rate: Decimal = Decimal("0.0120"),
        scheme_rate: Decimal = Decimal("0.0015"),
    ) -> FeeQuote:
        """Compute total merchant fee and simulated interchange/scheme/platform breakdown."""
        gross = validate_positive_amount(amount, currency)
        tier = self.resolve_tier(monthly_volume)

        total_fee = quantize_amount(
            (gross * tier.percentage_rate) + tier.fixed_fee,
            currency,
        )
        if total_fee >= gross:
            raise ValidationError("Calculated fee meets or exceeds gross transaction amount.")

        interchange = quantize_amount(gross * interchange_rate, currency)
        scheme = quantize_amount(gross * scheme_rate, currency)
        if interchange + scheme > total_fee:
            interchange = total_fee
            scheme = quantize_amount(Decimal("0"), currency)
        markup = quantize_amount(total_fee - interchange - scheme, currency)
        net = quantize_amount(gross - total_fee, currency)

        return FeeQuote(
            tier_name=tier.tier_name,
            gross_amount=gross,
            interchange_cost=interchange,
            scheme_fee=scheme,
            platform_markup=markup,
            total_fee=total_fee,
            net_merchant_amount=net,
            currency=currency,
        )


DEFAULT_TAX_RATES: dict[str, tuple[str, Decimal]] = {
    "US-CA": ("Sales Tax", Decimal("0.0825")),
    "US-NY": ("Sales Tax", Decimal("0.08875")),
    "US-OR": ("Zero Sales Tax", Decimal("0.0000")),
    "GB": ("UK VAT", Decimal("0.2000")),
    "DE": ("Germany VAT", Decimal("0.1900")),
    "IN": ("India GST", Decimal("0.1800")),
    "SG": ("Singapore GST", Decimal("0.0900")),
}


@dataclass(frozen=True, slots=True)
class TaxCalculationResult:
    """Decimal-safe tax calculation breakdown in tax-exclusive or tax-inclusive mode."""

    jurisdiction: str
    tax_label: str
    tax_rate: Decimal
    tax_inclusive: bool
    subtotal_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    currency: Currency


class TaxJurisdictionEngine:
    """Computes VAT, GST, and Sales Tax without floating-point rounding drift."""

    def __init__(self, rates: dict[str, tuple[str, Decimal]] | None = None) -> None:
        self.rates = dict(rates or DEFAULT_TAX_RATES)

    def calculate(
        self,
        *,
        amount: Decimal,
        jurisdiction: str,
        currency: Currency = Currency.USD,
        tax_inclusive: bool = False,
    ) -> TaxCalculationResult:
        """Compute tax amount returning exact identity ``subtotal + tax == total``."""
        amt = validate_positive_amount(amount, currency)
        code = jurisdiction.strip().upper()
        if code not in self.rates:
            raise ValidationError(f"Unsupported tax jurisdiction '{code}'.")

        label, rate = self.rates[code]
        if tax_inclusive:
            divisor = Decimal("1") + rate
            raw_subtotal = (amt / divisor).quantize(
                Decimal("0.01") if currency != Currency.JPY else Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
            subtotal = quantize_amount(raw_subtotal, currency)
            tax_amt = quantize_amount(amt - subtotal, currency)
            total = amt
        else:
            subtotal = amt
            tax_amt = quantize_amount(subtotal * rate, currency)
            total = quantize_amount(subtotal + tax_amt, currency)

        return TaxCalculationResult(
            jurisdiction=code,
            tax_label=label,
            tax_rate=rate,
            tax_inclusive=tax_inclusive,
            subtotal_amount=subtotal,
            tax_amount=tax_amt,
            total_amount=total,
            currency=currency,
        )
