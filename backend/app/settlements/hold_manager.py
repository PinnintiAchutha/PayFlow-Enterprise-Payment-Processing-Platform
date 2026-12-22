"""Merchant rolling reserve holdback and matured reserve release calculator."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


@dataclass(frozen=True, slots=True)
class ReserveHoldRecord:
    """Immutable rolling reserve holdback slice created during a settlement cycle."""

    hold_reference: str
    merchant_id: str
    settlement_reference: str
    currency: Currency
    held_amount: Decimal
    release_after: datetime
    released: bool = False


@dataclass(frozen=True, slots=True)
class ReserveSplitOutcome:
    """Allocation separating immediate merchant disbursement from rolling reserve hold."""

    gross_net_payable: Decimal
    reserve_rate: Decimal
    held_reserve_amount: Decimal
    releasable_payout_amount: Decimal
    hold_record: ReserveHoldRecord | None


class RollingReserveManager:
    """Calculates Decimal-safe merchant risk holdbacks and maturity releases."""

    def __init__(self, *, hold_days: int = 30) -> None:
        self.hold_days = hold_days
        self._holds: list[ReserveHoldRecord] = []

    def apply_holdback(
        self,
        *,
        merchant_id: str,
        settlement_reference: str,
        net_payable: Decimal,
        currency: Currency,
        reserve_rate: Decimal,
        now: datetime | None = None,
    ) -> ReserveSplitOutcome:
        """Compute rolling reserve holdback and remaining immediate payout."""
        amt = validate_positive_amount(net_payable, currency)
        if reserve_rate < Decimal("0") or reserve_rate > Decimal("0.50"):
            raise ValidationError("Rolling reserve rate must be between 0.00 and 0.50.")

        if reserve_rate == Decimal("0"):
            return ReserveSplitOutcome(
                gross_net_payable=amt,
                reserve_rate=reserve_rate,
                held_reserve_amount=quantize_amount(Decimal("0"), currency),
                releasable_payout_amount=amt,
                hold_record=None,
            )

        held = quantize_amount(amt * reserve_rate, currency)
        payout = quantize_amount(amt - held, currency)
        ts = now or datetime.now(UTC)

        hold = ReserveHoldRecord(
            hold_reference=generate_reference("rsv"),
            merchant_id=merchant_id,
            settlement_reference=settlement_reference,
            currency=currency,
            held_amount=held,
            release_after=ts + timedelta(days=self.hold_days),
            released=False,
        )
        self._holds.append(hold)
        return ReserveSplitOutcome(
            gross_net_payable=amt,
            reserve_rate=reserve_rate,
            held_reserve_amount=held,
            releasable_payout_amount=payout,
            hold_record=hold,
        )

    def release_matured(
        self,
        *,
        merchant_id: str,
        as_of: datetime | None = None,
    ) -> tuple[list[ReserveHoldRecord], Decimal]:
        """Release all holds whose maturity date <= ``as_of`` and return total released."""
        cutoff = as_of or datetime.now(UTC)
        released_list: list[ReserveHoldRecord] = []
        total = Decimal("0.00")

        updated_holds: list[ReserveHoldRecord] = []
        for hold in self._holds:
            if (
                hold.merchant_id == merchant_id
                and not hold.released
                and hold.release_after <= cutoff
            ):
                rel = ReserveHoldRecord(
                    hold_reference=hold.hold_reference,
                    merchant_id=hold.merchant_id,
                    settlement_reference=hold.settlement_reference,
                    currency=hold.currency,
                    held_amount=hold.held_amount,
                    release_after=hold.release_after,
                    released=True,
                )
                released_list.append(rel)
                total += hold.held_amount
                updated_holds.append(rel)
            else:
                updated_holds.append(hold)

        self._holds = updated_holds
        return released_list, total
