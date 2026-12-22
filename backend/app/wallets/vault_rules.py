"""Customer wallet savings sub-vaults, round-up auto-sweeps, and rolling velocity controls."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.constants import Currency
from app.core.exceptions import (
    ConflictError,
    InsufficientFundsError,
    LimitExceededError,
    ValidationError,
)
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


@dataclass
class SavingsVault:
    """Dedicated goal-based savings pocket funded by transfers or card round-ups."""

    vault_reference: str
    wallet_id: str
    title: str
    currency: Currency
    target_amount: Decimal
    current_balance: Decimal
    is_locked: bool
    auto_round_up: bool
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def progress_percent(self) -> Decimal:
        """Compute goal attainment percentage capped cleanly at 100.00%."""
        if self.target_amount <= Decimal("0"):
            return Decimal("100.00")
        raw = (self.current_balance / self.target_amount) * Decimal("100")
        return min(Decimal("100.00"), raw.quantize(Decimal("0.01")))


@dataclass(frozen=True, slots=True)
class VelocityPolicy:
    """Multi-horizon rolling outflow count and spend caps enforced on a wallet."""

    hourly_max_amount: Decimal
    hourly_max_count: int
    daily_max_amount: Decimal
    weekly_max_amount: Decimal


@dataclass(frozen=True, slots=True)
class OutflowEvent:
    """Recorded historical debit event used for sliding-window velocity evaluation."""

    amount: Decimal
    occurred_at: datetime


class WalletVaultAndVelocityManager:
    """Manages customer wallet savings sub-vaults, spare-change sweeps & velocity guards."""

    def __init__(self) -> None:
        self._vaults: dict[str, SavingsVault] = {}
        self._outflows: dict[str, list[OutflowEvent]] = {}

    def create_vault(
        self,
        *,
        wallet_id: str,
        title: str,
        currency: Currency,
        target_amount: Decimal,
        is_locked: bool = False,
        auto_round_up: bool = True,
        now: datetime | None = None,
    ) -> SavingsVault:
        """Create a goal-oriented savings sub-vault inside a customer wallet."""
        if len(title.strip()) < 2:
            raise ValidationError("Savings vault title must be at least 2 characters.")
        q_target = validate_positive_amount(target_amount, currency)
        ts = now or datetime.now(UTC)

        vault = SavingsVault(
            vault_reference=generate_reference("sav"),
            wallet_id=wallet_id,
            title=title.strip(),
            currency=currency,
            target_amount=q_target,
            current_balance=quantize_amount(Decimal("0"), currency),
            is_locked=is_locked,
            auto_round_up=auto_round_up,
            created_at=ts,
            updated_at=ts,
        )
        self._vaults[vault.vault_reference] = vault
        return vault

    def deposit_to_vault(
        self,
        vault_reference: str,
        *,
        amount: Decimal,
        now: datetime | None = None,
    ) -> SavingsVault:
        """Deposit funds into a savings vault updating progress and timestamp."""
        vault = self._vaults[vault_reference]
        amt = validate_positive_amount(amount, vault.currency)
        vault.current_balance = quantize_amount(vault.current_balance + amt, vault.currency)
        vault.updated_at = now or datetime.now(UTC)
        return vault

    def withdraw_from_vault(
        self,
        vault_reference: str,
        *,
        amount: Decimal,
        now: datetime | None = None,
    ) -> SavingsVault:
        """Withdraw from an unlocked savings vault enforcing balance availability."""
        vault = self._vaults[vault_reference]
        if vault.is_locked:
            raise ConflictError("Savings vault is locked and cannot be withdrawn from yet.")
        amt = validate_positive_amount(amount, vault.currency)
        if amt > vault.current_balance:
            raise InsufficientFundsError("Insufficient savings vault balance.")
        vault.current_balance = quantize_amount(vault.current_balance - amt, vault.currency)
        vault.updated_at = now or datetime.now(UTC)
        return vault

    def unlock_vault(self, vault_reference: str, *, now: datetime | None = None) -> SavingsVault:
        """Unlock a goal-locked savings vault for withdrawal."""
        vault = self._vaults[vault_reference]
        vault.is_locked = False
        vault.updated_at = now or datetime.now(UTC)
        return vault

    @staticmethod
    def compute_round_up_spare_change(
        purchase_amount: Decimal,
        currency: Currency,
    ) -> Decimal:
        """Compute spare change rounded up to nearest whole currency unit (USD/EUR -> $1)."""
        amt = validate_positive_amount(purchase_amount, currency)
        whole_ceiling = Decimal(int(amt))
        if amt > whole_ceiling:
            whole_ceiling += Decimal("1")
        spare = quantize_amount(whole_ceiling - amt, currency)
        return spare

    def record_outflow_and_check(
        self,
        *,
        wallet_id: str,
        amount: Decimal,
        currency: Currency,
        policy: VelocityPolicy,
        occurred_at: datetime | None = None,
    ) -> dict[str, Decimal | int]:
        """Validate sliding 1h / 24h / 7d spending velocity caps before committing debit."""
        amt = validate_positive_amount(amount, currency)
        ts = occurred_at or datetime.now(UTC)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)

        history = self._outflows.setdefault(wallet_id, [])
        h1_cutoff = ts - timedelta(hours=1)
        d1_cutoff = ts - timedelta(days=1)
        w1_cutoff = ts - timedelta(days=7)

        h1_events = [e for e in history if e.occurred_at > h1_cutoff]
        d1_sum = sum((e.amount for e in history if e.occurred_at > d1_cutoff), start=Decimal("0"))
        w1_sum = sum((e.amount for e in history if e.occurred_at > w1_cutoff), start=Decimal("0"))
        h1_sum = sum((e.amount for e in h1_events), start=Decimal("0"))

        if len(h1_events) + 1 > policy.hourly_max_count:
            raise LimitExceededError(
                "Hourly transaction frequency limit exceeded.",
                details={"hourly_max_count": policy.hourly_max_count},
            )
        if h1_sum + amt > policy.hourly_max_amount:
            raise LimitExceededError("Hourly spending volume limit exceeded.")
        if d1_sum + amt > policy.daily_max_amount:
            raise LimitExceededError("Rolling 24-hour spending volume limit exceeded.")
        if w1_sum + amt > policy.weekly_max_amount:
            raise LimitExceededError("Rolling 7-day spending volume limit exceeded.")

        history.append(OutflowEvent(amount=amt, occurred_at=ts))
        return {
            "hourly_count": len(h1_events) + 1,
            "hourly_volume": quantize_amount(h1_sum + amt, currency),
            "daily_volume": quantize_amount(d1_sum + amt, currency),
            "weekly_volume": quantize_amount(w1_sum + amt, currency),
        }
