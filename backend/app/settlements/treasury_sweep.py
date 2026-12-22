"""Automated treasury zero-balance sweep and clearing buffer rebalancing autopilot."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


@dataclass
class TreasuryPoolAccount:
    """Internal clearing, payout float, or yield-reserve treasury pool account."""

    account_code: str
    currency: Currency
    current_balance: Decimal
    target_minimum_balance: Decimal
    target_maximum_balance: Decimal
    is_hub: bool = False


@dataclass(frozen=True, slots=True)
class SweepTransferInstruction:
    """Recommended or executed internal treasury pool transfer."""

    transfer_reference: str
    source_account_code: str
    target_account_code: str
    amount: Decimal
    currency: Currency
    reason: str


@dataclass(frozen=True, slots=True)
class SweepRunReport:
    """Summary of automated liquidity top-ups and surplus sweeps across treasury pools."""

    run_reference: str
    currency: Currency
    executed_at: datetime
    transfers_count: int
    total_volume_moved: Decimal
    instructions: list[SweepTransferInstruction] = field(default_factory=list)
    unfunded_deficits: list[str] = field(default_factory=list)


class TreasurySweepAutopilot:
    """Maintains spoke clearing pools within [min, max] bounds against a central hub."""

    @staticmethod
    def run_rebalance(
        pools: list[TreasuryPoolAccount],
        *,
        currency: Currency = Currency.USD,
        now: datetime | None = None,
    ) -> SweepRunReport:
        """Top up underfunded spokes from hub and sweep excess capital back to hub."""
        same_curr = [p for p in pools if p.currency == currency]
        hubs = [p for p in same_curr if p.is_hub]
        if len(hubs) != 1:
            raise ValidationError(
                f"Treasury sweep requires exactly one hub pool for {currency.value}."
            )
        hub = hubs[0]
        spokes = [p for p in same_curr if not p.is_hub]
        for pool in same_curr:
            if pool.target_minimum_balance < Decimal("0"):
                raise ValidationError("Target minimum balance cannot be negative.")
            if pool.target_maximum_balance < pool.target_minimum_balance:
                raise ValidationError(
                    f"Pool '{pool.account_code}' max balance < min balance."
                )

        instructions: list[SweepTransferInstruction] = []
        unfunded: list[str] = []
        total_moved = Decimal("0")

        # 1. Sweep excess spoke balances above target_maximum_balance into central hub first
        for spoke in sorted(spokes, key=lambda s: s.account_code):
            if spoke.current_balance > spoke.target_maximum_balance:
                excess = quantize_amount(
                    spoke.current_balance - spoke.target_maximum_balance, currency
                )
                if excess > Decimal("0"):
                    spoke.current_balance = quantize_amount(
                        spoke.current_balance - excess, currency
                    )
                    hub.current_balance = quantize_amount(
                        hub.current_balance + excess, currency
                    )
                    total_moved = quantize_amount(total_moved + excess, currency)
                    instructions.append(
                        SweepTransferInstruction(
                            transfer_reference=generate_reference("swp"),
                            source_account_code=spoke.account_code,
                            target_account_code=hub.account_code,
                            amount=excess,
                            currency=currency,
                            reason="Surplus zero-balance sweep into central treasury hub",
                        )
                    )

        # 2. Top up spoke pools below target_minimum_balance from hub surplus above hub floor
        for spoke in sorted(spokes, key=lambda s: s.account_code):
            if spoke.current_balance < spoke.target_minimum_balance:
                deficit = quantize_amount(
                    spoke.target_minimum_balance - spoke.current_balance, currency
                )
                hub_available = quantize_amount(
                    max(Decimal("0"), hub.current_balance - hub.target_minimum_balance),
                    currency,
                )
                grant = quantize_amount(min(deficit, hub_available), currency)
                if grant > Decimal("0"):
                    validate_positive_amount(grant, currency)
                    hub.current_balance = quantize_amount(hub.current_balance - grant, currency)
                    spoke.current_balance = quantize_amount(
                        spoke.current_balance + grant, currency
                    )
                    total_moved = quantize_amount(total_moved + grant, currency)
                    instructions.append(
                        SweepTransferInstruction(
                            transfer_reference=generate_reference("swp"),
                            source_account_code=hub.account_code,
                            target_account_code=spoke.account_code,
                            amount=grant,
                            currency=currency,
                            reason="Liquidity deficit replenishment from treasury hub",
                        )
                    )
                if grant < deficit:
                    unfunded.append(
                        f"{spoke.account_code} remaining shortfall: "
                        f"{quantize_amount(deficit - grant, currency)} {currency.value}"
                    )

        return SweepRunReport(
            run_reference=generate_reference("tsw"),
            currency=currency,
            executed_at=now or datetime.now(UTC),
            transfers_count=len(instructions),
            total_volume_moved=total_moved,
            instructions=instructions,
            unfunded_deficits=unfunded,
        )
