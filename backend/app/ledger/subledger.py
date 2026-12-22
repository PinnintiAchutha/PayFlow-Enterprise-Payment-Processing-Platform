"""Isolated per-merchant accounting subledger tracking pending, available, and reserve buckets."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import InsufficientFundsError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


class SubledgerBucket(StrEnum):
    """Distinct accounting partitions within a merchant's multi-bucket subledger."""

    PENDING_CLEARING = "pending_clearing"
    AVAILABLE_PAYOUT = "available_payout"
    ROLLING_RESERVE = "rolling_reserve"
    FEE_ACCRUAL = "fee_accrual"


@dataclass(frozen=True, slots=True)
class SubledgerMovement:
    """Immutable internal bucket-transfer or posting entry inside a merchant subledger."""

    entry_reference: str
    merchant_id: str
    currency: Currency
    source_bucket: SubledgerBucket | None
    target_bucket: SubledgerBucket | None
    amount: Decimal
    related_reference: str
    reason: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class MerchantPositionSnapshot:
    """Consolidated four-bucket balance state for a single merchant + currency."""

    merchant_id: str
    currency: Currency
    pending_clearing: Decimal
    available_payout: Decimal
    rolling_reserve: Decimal
    fee_accrual: Decimal
    total_gross_equity: Decimal


class MerchantSubledgerEngine:
    """Maintains Decimal-safe multi-bucket merchant clearing and reserve positions."""

    def __init__(self) -> None:
        self._balances: dict[tuple[str, Currency, SubledgerBucket], Decimal] = {}
        self._movements: list[SubledgerMovement] = []

    def _get(self, merchant_id: str, currency: Currency, bucket: SubledgerBucket) -> Decimal:
        return self._balances.get((merchant_id, currency, bucket), Decimal("0"))

    def _set(
        self,
        merchant_id: str,
        currency: Currency,
        bucket: SubledgerBucket,
        amount: Decimal,
    ) -> None:
        self._balances[(merchant_id, currency, bucket)] = quantize_amount(amount, currency)

    def post_captured_payment(
        self,
        *,
        merchant_id: str,
        currency: Currency,
        gross_amount: Decimal,
        fee_amount: Decimal,
        reserve_rate: Decimal = Decimal("0.00"),
        payment_reference: str,
        now: datetime | None = None,
    ) -> MerchantPositionSnapshot:
        """Allocate a newly captured payment across clearing, fee accrual, and reserve."""
        gross = validate_positive_amount(gross_amount, currency)
        fee = quantize_amount(fee_amount, currency)
        if fee < Decimal("0") or fee >= gross:
            raise ValidationError("Fee amount must be >= 0 and strictly less than gross.")
        if reserve_rate < Decimal("0") or reserve_rate > Decimal("0.50"):
            raise ValidationError("Reserve rate must be between 0.00 and 0.50.")

        net_after_fee = quantize_amount(gross - fee, currency)
        reserve_slice = (
            quantize_amount(net_after_fee * reserve_rate, currency)
            if reserve_rate > Decimal("0")
            else quantize_amount(Decimal("0"), currency)
        )
        clearing_slice = quantize_amount(net_after_fee - reserve_slice, currency)
        ts = now or datetime.now(UTC)

        if fee > Decimal("0"):
            cur_fee = self._get(merchant_id, currency, SubledgerBucket.FEE_ACCRUAL)
            self._set(merchant_id, currency, SubledgerBucket.FEE_ACCRUAL, cur_fee + fee)
            self._movements.append(
                SubledgerMovement(
                    entry_reference=generate_reference("slm"),
                    merchant_id=merchant_id,
                    currency=currency,
                    source_bucket=None,
                    target_bucket=SubledgerBucket.FEE_ACCRUAL,
                    amount=fee,
                    related_reference=payment_reference,
                    reason="Processing fee accrued",
                    created_at=ts,
                )
            )

        if reserve_slice > Decimal("0"):
            cur_rsv = self._get(merchant_id, currency, SubledgerBucket.ROLLING_RESERVE)
            self._set(
                merchant_id, currency, SubledgerBucket.ROLLING_RESERVE, cur_rsv + reserve_slice
            )
            self._movements.append(
                SubledgerMovement(
                    entry_reference=generate_reference("slm"),
                    merchant_id=merchant_id,
                    currency=currency,
                    source_bucket=None,
                    target_bucket=SubledgerBucket.ROLLING_RESERVE,
                    amount=reserve_slice,
                    related_reference=payment_reference,
                    reason="Rolling reserve withheld at capture",
                    created_at=ts,
                )
            )

        cur_clr = self._get(merchant_id, currency, SubledgerBucket.PENDING_CLEARING)
        self._set(
            merchant_id, currency, SubledgerBucket.PENDING_CLEARING, cur_clr + clearing_slice
        )
        self._movements.append(
            SubledgerMovement(
                entry_reference=generate_reference("slm"),
                merchant_id=merchant_id,
                currency=currency,
                source_bucket=None,
                target_bucket=SubledgerBucket.PENDING_CLEARING,
                amount=clearing_slice,
                related_reference=payment_reference,
                reason="Net payment queued in pending clearing",
                created_at=ts,
            )
        )
        return self.snapshot(merchant_id, currency)

    def transfer_between_buckets(
        self,
        *,
        merchant_id: str,
        currency: Currency,
        source: SubledgerBucket,
        target: SubledgerBucket,
        amount: Decimal,
        reference: str,
        reason: str,
        now: datetime | None = None,
    ) -> MerchantPositionSnapshot:
        """Move funds between subledger buckets (e.g., pending_clearing -> available_payout)."""
        if source == target:
            raise ValidationError("Source and target subledger buckets must differ.")
        amt = validate_positive_amount(amount, currency)
        src_bal = self._get(merchant_id, currency, source)
        if src_bal < amt:
            raise InsufficientFundsError(
                f"Insufficient funds in '{source.value}' bucket.",
                details={"available": str(src_bal), "requested": str(amt)},
            )

        self._set(merchant_id, currency, source, src_bal - amt)
        tgt_bal = self._get(merchant_id, currency, target)
        self._set(merchant_id, currency, target, tgt_bal + amt)
        self._movements.append(
            SubledgerMovement(
                entry_reference=generate_reference("slm"),
                merchant_id=merchant_id,
                currency=currency,
                source_bucket=source,
                target_bucket=target,
                amount=amt,
                related_reference=reference,
                reason=reason.strip(),
                created_at=now or datetime.now(UTC),
            )
        )
        return self.snapshot(merchant_id, currency)

    def record_payout_disbursement(
        self,
        *,
        merchant_id: str,
        currency: Currency,
        amount: Decimal,
        settlement_reference: str,
        now: datetime | None = None,
    ) -> MerchantPositionSnapshot:
        """Debit available_payout bucket upon executed bank settlement disbursement."""
        amt = validate_positive_amount(amount, currency)
        avail = self._get(merchant_id, currency, SubledgerBucket.AVAILABLE_PAYOUT)
        if avail < amt:
            raise InsufficientFundsError(
                "Available payout balance insufficient for disbursement.",
                details={"available_payout": str(avail), "requested": str(amt)},
            )
        self._set(merchant_id, currency, SubledgerBucket.AVAILABLE_PAYOUT, avail - amt)
        self._movements.append(
            SubledgerMovement(
                entry_reference=generate_reference("slm"),
                merchant_id=merchant_id,
                currency=currency,
                source_bucket=SubledgerBucket.AVAILABLE_PAYOUT,
                target_bucket=None,
                amount=amt,
                related_reference=settlement_reference,
                reason="Merchant settlement payout disbursed",
                created_at=now or datetime.now(UTC),
            )
        )
        return self.snapshot(merchant_id, currency)

    def snapshot(self, merchant_id: str, currency: Currency) -> MerchantPositionSnapshot:
        """Return quantized balances across all four subledger buckets."""
        pending = quantize_amount(
            self._get(merchant_id, currency, SubledgerBucket.PENDING_CLEARING), currency
        )
        available = quantize_amount(
            self._get(merchant_id, currency, SubledgerBucket.AVAILABLE_PAYOUT), currency
        )
        reserve = quantize_amount(
            self._get(merchant_id, currency, SubledgerBucket.ROLLING_RESERVE), currency
        )
        fees = quantize_amount(
            self._get(merchant_id, currency, SubledgerBucket.FEE_ACCRUAL), currency
        )
        equity = quantize_amount(pending + available + reserve, currency)
        return MerchantPositionSnapshot(
            merchant_id=merchant_id,
            currency=currency,
            pending_clearing=pending,
            available_payout=available,
            rolling_reserve=reserve,
            fee_accrual=fees,
            total_gross_equity=equity,
        )

    def list_movements(self, merchant_id: str) -> list[SubledgerMovement]:
        """Return chronological subledger movements for a merchant."""
        return [m for m in self._movements if m.merchant_id == merchant_id]
