"""Simulated Decimal-safe foreign exchange triangulation and conversion engine."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, to_decimal

# Simulated reference units per 1.00 USD (for offline sandbox simulation only)
DEFAULT_USD_BASE_RATES: dict[Currency, Decimal] = {
    Currency.USD: Decimal("1.000000"),
    Currency.EUR: Decimal("0.920000"),
    Currency.GBP: Decimal("0.790000"),
    Currency.INR: Decimal("83.500000"),
    Currency.JPY: Decimal("152.400000"),
    Currency.CAD: Decimal("1.360000"),
    Currency.AUD: Decimal("1.520000"),
    Currency.SGD: Decimal("1.340000"),
}


@dataclass(frozen=True, slots=True)
class FXConversionQuote:
    """Locked simulated FX quote specifying mid-rate, spread, and minor-unit payout."""

    quote_reference: str
    source_currency: Currency
    target_currency: Currency
    source_amount: Decimal
    mid_rate: Decimal
    applied_rate: Decimal
    spread_bps: int
    gross_converted_amount: Decimal
    fx_fee_target_amount: Decimal
    net_converted_amount: Decimal
    expires_at: datetime


class FXRateRegistry:
    """Mutable registry storing USD-indexed reference exchange rates."""

    def __init__(self, initial_rates: dict[Currency, Decimal] | None = None) -> None:
        self._rates: dict[Currency, Decimal] = dict(DEFAULT_USD_BASE_RATES)
        if initial_rates:
            for curr, rate in initial_rates.items():
                self.set_usd_rate(curr, rate)

    def set_usd_rate(self, currency: Currency, units_per_usd: Decimal | int | str) -> None:
        """Update simulated exchange rate vs USD enforcing positive Decimal bounds."""
        dec = to_decimal(units_per_usd)
        if dec <= Decimal("0"):
            raise ValidationError("Exchange rate must be strictly positive.")
        if currency == Currency.USD and dec != Decimal("1"):
            raise ValidationError("Base currency USD rate must remain 1.0.")
        self._rates[currency] = dec.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)

    def get_usd_rate(self, currency: Currency) -> Decimal:
        """Fetch USD-indexed reference rate for a supported currency."""
        return self._rates[currency]

    def cross_rate(self, source: Currency, target: Currency) -> Decimal:
        """Compute cross exchange rate ``1 source = X target`` to 6 decimal places."""
        if source == target:
            return Decimal("1.000000")
        src_per_usd = self.get_usd_rate(source)
        tgt_per_usd = self.get_usd_rate(target)
        return (tgt_per_usd / src_per_usd).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)

    def snapshot_matrix(self) -> dict[str, dict[str, Decimal]]:
        """Build full N x N simulated cross-rate matrix for telemetry/reporting."""
        matrix: dict[str, dict[str, Decimal]] = {}
        for src in Currency:
            matrix[src.value] = {
                tgt.value: self.cross_rate(src, tgt) for tgt in Currency
            }
        return matrix


class SimulatedFXRateEngine:
    """Calculates Decimal-safe FX quotes, conversions, and multi-currency consolidation."""

    def __init__(
        self,
        registry: FXRateRegistry | None = None,
        *,
        default_spread_bps: int = 50,
        quote_ttl_seconds: int = 300,
    ) -> None:
        self.registry = registry or FXRateRegistry()
        self.default_spread_bps = default_spread_bps
        self.quote_ttl_seconds = quote_ttl_seconds

    def quote_conversion(
        self,
        *,
        amount: Decimal | int | str,
        source_currency: Currency,
        target_currency: Currency,
        spread_bps: int | None = None,
    ) -> FXConversionQuote:
        """Generate an immutable simulated FX quote between two currencies."""
        src_amount = quantize_amount(amount, source_currency)
        if src_amount <= Decimal("0"):
            raise ValidationError("Conversion source amount must be greater than zero.")

        bps = spread_bps if spread_bps is not None else self.default_spread_bps
        if bps < 0 or bps > 2000:
            raise ValidationError("FX spread_bps must be between 0 and 2000.")

        mid_rate = self.registry.cross_rate(source_currency, target_currency)
        if source_currency == target_currency or bps == 0:
            applied_rate = mid_rate
            gross_target = src_amount if source_currency == target_currency else quantize_amount(
                src_amount * mid_rate, target_currency
            )
            net_target = gross_target
            fee_target = quantize_amount(Decimal("0"), target_currency)
        else:
            spread_factor = Decimal("1") - (Decimal(bps) / Decimal("10000"))
            applied_rate = (mid_rate * spread_factor).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )
            gross_target = quantize_amount(src_amount * mid_rate, target_currency)
            net_target = quantize_amount(src_amount * applied_rate, target_currency)
            fee_target = quantize_amount(
                max(Decimal("0"), gross_target - net_target), target_currency
            )

        return FXConversionQuote(
            quote_reference=generate_reference("fxq"),
            source_currency=source_currency,
            target_currency=target_currency,
            source_amount=src_amount,
            mid_rate=mid_rate,
            applied_rate=applied_rate,
            spread_bps=0 if source_currency == target_currency else bps,
            gross_converted_amount=gross_target,
            fx_fee_target_amount=fee_target,
            net_converted_amount=net_target,
            expires_at=datetime.now(UTC) + timedelta(seconds=self.quote_ttl_seconds),
        )

    def consolidate_to_reporting_currency(
        self,
        balances: dict[Currency, Decimal],
        *,
        reporting_currency: Currency = Currency.USD,
    ) -> Decimal:
        """Convert multi-currency balances into a single reporting currency total."""
        total = Decimal("0")
        for curr, amt in balances.items():
            dec_amt = quantize_amount(amt, curr)
            if dec_amt == Decimal("0"):
                continue
            if curr == reporting_currency:
                total += dec_amt
            else:
                rate = self.registry.cross_rate(curr, reporting_currency)
                total += quantize_amount(dec_amt * rate, reporting_currency)
        return quantize_amount(total, reporting_currency)
