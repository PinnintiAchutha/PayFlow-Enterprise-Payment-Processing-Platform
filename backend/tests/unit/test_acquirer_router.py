"""Unit tests for SmartAcquirerRouter cost routing, circuit breaker tripping & recovery."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, ValidationError
from app.payments.acquirer_router import CircuitState, SmartAcquirerRouter


def test_acquirer_routing_circuit_breaker_trip_half_open_and_recovery() -> None:
    """Verify lowest-cost selection, 3-failure circuit opening, cooldown, and recovery."""
    router = SmartAcquirerRouter()
    t0 = datetime(2026, 11, 10, 10, 0, tzinfo=UTC)

    # EU_SEPA_CARD has lowest USD bps (115) vs US_PRIME (125) vs GLOBAL_FLEX (145)
    pick1 = router.select_acquirer(currency=Currency.USD, amount=Decimal("100.00"), now=t0)
    assert pick1.selected_acquirer == "SIM_ACQ_EU_SEPA_CARD"
    assert pick1.fallback_chain == ["SIM_ACQ_US_PRIME", "SIM_ACQ_GLOBAL_FLEX"]

    # Trip EU_SEPA_CARD with 3 consecutive failures -> traffic automatically shifts to US_PRIME
    for offset in range(3):
        ep = router.record_failure("SIM_ACQ_EU_SEPA_CARD", now=t0 + timedelta(seconds=offset))
    assert ep.circuit_state == CircuitState.OPEN

    pick2 = router.select_acquirer(
        currency=Currency.USD,
        amount=Decimal("100.00"),
        now=t0 + timedelta(seconds=10),
    )
    assert pick2.selected_acquirer == "SIM_ACQ_US_PRIME"
    assert "SIM_ACQ_EU_SEPA_CARD" not in pick2.fallback_chain

    # After 60s cooldown, EU_SEPA_CARD transitions to HALF_OPEN and recovers on success
    t_recover = t0 + timedelta(seconds=65)
    assert router.refresh_circuit("SIM_ACQ_EU_SEPA_CARD", now=t_recover) == CircuitState.HALF_OPEN
    pick3 = router.select_acquirer(currency=Currency.USD, amount=Decimal("100.00"), now=t_recover)
    assert pick3.selected_acquirer == "SIM_ACQ_EU_SEPA_CARD"

    recovered = router.record_success("SIM_ACQ_EU_SEPA_CARD")
    assert recovered.circuit_state == CircuitState.CLOSED
    assert recovered.consecutive_failures == 0

    snapshot = router.health_snapshot(now=t_recover)
    assert len(snapshot) == 3


def test_acquirer_routing_all_circuits_open_and_validation() -> None:
    """Reject non-positive amounts and raise ConflictError if every JPY acquirer is OPEN."""
    router = SmartAcquirerRouter()
    t0 = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)

    with pytest.raises(ValidationError):
        router.select_acquirer(currency=Currency.USD, amount=Decimal("0.00"))

    # Only SIM_ACQ_GLOBAL_FLEX supports JPY; trip it -> ConflictError
    for _ in range(3):
        router.record_failure("SIM_ACQ_GLOBAL_FLEX", now=t0)

    with pytest.raises(ConflictError, match="No healthy simulated acquirer"):
        router.select_acquirer(currency=Currency.JPY, amount=Decimal("5000"), now=t0)
