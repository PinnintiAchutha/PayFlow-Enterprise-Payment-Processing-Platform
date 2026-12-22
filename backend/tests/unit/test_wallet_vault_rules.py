"""Unit tests for Wallet Savings Sub-Vaults, Spare-Change Roundups, and Rolling Velocity."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, InsufficientFundsError, LimitExceededError
from app.wallets.vault_rules import VelocityPolicy, WalletVaultAndVelocityManager


def test_savings_vault_goal_progress_lock_and_roundups() -> None:
    """Verify savings vault deposits, lock withdrawal guard, unlock, and spare-change calc."""
    mgr = WalletVaultAndVelocityManager()
    vault = mgr.create_vault(
        wallet_id="wal_cust_1",
        title="Emergency Buffer",
        currency=Currency.USD,
        target_amount=Decimal("200.00"),
        is_locked=True,
    )
    mgr.deposit_to_vault(vault.vault_reference, amount=Decimal("100.00"))
    assert vault.progress_percent == Decimal("50.00")

    with pytest.raises(ConflictError, match="locked"):
        mgr.withdraw_from_vault(vault.vault_reference, amount=Decimal("20.00"))

    mgr.unlock_vault(vault.vault_reference)
    with pytest.raises(InsufficientFundsError):
        mgr.withdraw_from_vault(vault.vault_reference, amount=Decimal("150.00"))

    mgr.withdraw_from_vault(vault.vault_reference, amount=Decimal("25.00"))
    assert vault.current_balance == Decimal("75.00")

    assert (
        mgr.compute_round_up_spare_change(Decimal("14.37"), Currency.USD)
        == Decimal("0.63")
    )
    assert (
        mgr.compute_round_up_spare_change(Decimal("20.00"), Currency.USD)
        == Decimal("0.00")
    )


def test_rolling_multi_window_velocity_guards() -> None:
    """Verify 1h count/amount, 24h amount, and 7d cumulative sliding limits."""
    mgr = WalletVaultAndVelocityManager()
    policy = VelocityPolicy(
        hourly_max_amount=Decimal("150.00"),
        hourly_max_count=2,
        daily_max_amount=Decimal("250.00"),
        weekly_max_amount=Decimal("320.00"),
    )
    t0 = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)

    mgr.record_outflow_and_check(
        wallet_id="w_v",
        amount=Decimal("60.00"),
        currency=Currency.USD,
        policy=policy,
        occurred_at=t0,
    )
    mgr.record_outflow_and_check(
        wallet_id="w_v",
        amount=Decimal("60.00"),
        currency=Currency.USD,
        policy=policy,
        occurred_at=t0 + timedelta(minutes=10),
    )

    # 3rd tx inside 1 hour violates hourly_max_count=2
    with pytest.raises(LimitExceededError, match="frequency"):
        mgr.record_outflow_and_check(
            wallet_id="w_v",
            amount=Decimal("10.00"),
            currency=Currency.USD,
            policy=policy,
            occurred_at=t0 + timedelta(minutes=20),
        )

    # After 2 hours, hourly resets; 120 + 140 > 250 daily limit fails cleanly
    with pytest.raises(LimitExceededError, match="24-hour"):
        mgr.record_outflow_and_check(
            wallet_id="w_v",
            amount=Decimal("140.00"),
            currency=Currency.USD,
            policy=policy,
            occurred_at=t0 + timedelta(hours=2),
        )

    # $120 fits daily cap (total $240), then day 2 $100 exceeds 7-day cap (340 > 320)
    mgr.record_outflow_and_check(
        wallet_id="w_v",
        amount=Decimal("120.00"),
        currency=Currency.USD,
        policy=policy,
        occurred_at=t0 + timedelta(hours=2),
    )
    with pytest.raises(LimitExceededError, match="7-day"):
        mgr.record_outflow_and_check(
            wallet_id="w_v",
            amount=Decimal("100.00"),
            currency=Currency.USD,
            policy=policy,
            occurred_at=t0 + timedelta(days=2),
        )
