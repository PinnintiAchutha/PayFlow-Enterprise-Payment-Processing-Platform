"""Unit tests for SimulatedPayoutRouter and RollingReserveManager."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.settlements.hold_manager import RollingReserveManager
from app.settlements.payout_router import SimulatedPayoutRail, SimulatedPayoutRouter


def test_payout_router_rail_selection_and_masking() -> None:
    router = SimulatedPayoutRouter()

    ach = router.build_instruction(
        settlement_reference="stl_1",
        currency=Currency.USD,
        payout_amount=Decimal("500.00"),
        destination_account="SIM-ACCT-99887766",
    )
    assert ach.rail == SimulatedPayoutRail.SIM_ACH
    assert ach.net_disbursement == Decimal("499.50")
    assert "7766" in ach.masked_destination
    assert "9988" not in ach.masked_destination

    sepa = router.build_instruction(
        settlement_reference="stl_2",
        currency=Currency.EUR,
        payout_amount=Decimal("1000.00"),
        destination_account="DE89370400440532013000",
    )
    assert sepa.rail == SimulatedPayoutRail.SIM_SEPA

    wire = router.build_instruction(
        settlement_reference="stl_3",
        currency=Currency.USD,
        payout_amount=Decimal("150000.00"),
        destination_account="SIM-WIRE-4455",
    )
    assert wire.rail == SimulatedPayoutRail.SIM_WIRE
    assert wire.rail_fee == Decimal("15.00")

    with pytest.raises(ValidationError):
        router.build_instruction(
            settlement_reference="stl_4",
            currency=Currency.USD,
            payout_amount=Decimal("10.00"),
            destination_account="SIM-WIRE-4455",
            urgent=True,
        )


def test_rolling_reserve_holdback_and_maturity_release() -> None:
    mgr = RollingReserveManager(hold_days=14)
    t0 = datetime(2026, 6, 1, tzinfo=UTC)

    split = mgr.apply_holdback(
        merchant_id="mrc_1",
        settlement_reference="stl_10",
        net_payable=Decimal("1000.00"),
        currency=Currency.USD,
        reserve_rate=Decimal("0.10"),
        now=t0,
    )
    assert split.held_reserve_amount == Decimal("100.00")
    assert split.releasable_payout_amount == Decimal("900.00")
    assert split.held_reserve_amount + split.releasable_payout_amount == split.gross_net_payable

    # Not yet matured at day 10
    released_early, total_early = mgr.release_matured(
        merchant_id="mrc_1", as_of=t0 + timedelta(days=10)
    )
    assert len(released_early) == 0
    assert total_early == Decimal("0.00")

    # Matures at day 14
    released, total = mgr.release_matured(merchant_id="mrc_1", as_of=t0 + timedelta(days=15))
    assert len(released) == 1
    assert total == Decimal("100.00")

    # Re-running release is idempotent (already released)
    released_again, total_again = mgr.release_matured(
        merchant_id="mrc_1", as_of=t0 + timedelta(days=20)
    )
    assert len(released_again) == 0
    assert total_again == Decimal("0.00")
