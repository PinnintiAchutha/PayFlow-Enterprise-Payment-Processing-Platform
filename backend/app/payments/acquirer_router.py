"""Multi-acquirer simulated payment routing, circuit breakers, and cost-aware failover."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, ValidationError


class CircuitState(StrEnum):
    """Circuit breaker state for a simulated downstream acquiring bank endpoint."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class AcquirerEndpoint:
    """Configuration and rolling telemetry state of a simulated card acquirer."""

    acquirer_code: str
    display_name: str
    supported_currencies: frozenset[Currency]
    priority: int
    cost_bps: int
    failure_threshold: int = 3
    cooldown_seconds: int = 60
    consecutive_failures: int = 0
    total_successes: int = 0
    total_failures: int = 0
    circuit_state: CircuitState = CircuitState.CLOSED
    opened_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    """Selected primary and fallback simulated acquirer chain for a payment attempt."""

    selected_acquirer: str
    fallback_chain: list[str]
    estimated_cost_bps: int
    currency: Currency
    reason: str


class SmartAcquirerRouter:
    """Selects healthy simulated acquirers using cost, priority, and circuit breakers."""

    def __init__(self, endpoints: list[AcquirerEndpoint] | None = None) -> None:
        default_eps = endpoints or [
            AcquirerEndpoint(
                acquirer_code="SIM_ACQ_US_PRIME",
                display_name="PayFlow US Primary Simulator",
                supported_currencies=frozenset({Currency.USD, Currency.CAD}),
                priority=1,
                cost_bps=125,
            ),
            AcquirerEndpoint(
                acquirer_code="SIM_ACQ_GLOBAL_FLEX",
                display_name="PayFlow Global Multi-Currency Simulator",
                supported_currencies=frozenset(Currency),
                priority=2,
                cost_bps=145,
            ),
            AcquirerEndpoint(
                acquirer_code="SIM_ACQ_EU_SEPA_CARD",
                display_name="PayFlow Europe Acquiring Simulator",
                supported_currencies=frozenset({Currency.EUR, Currency.GBP, Currency.USD}),
                priority=1,
                cost_bps=115,
            ),
        ]
        self._endpoints: dict[str, AcquirerEndpoint] = {
            ep.acquirer_code: ep for ep in default_eps
        }

    def get_endpoint(self, acquirer_code: str) -> AcquirerEndpoint:
        """Fetch registered simulated acquirer endpoint."""
        ep = self._endpoints.get(acquirer_code)
        if ep is None:
            raise ValidationError(f"Unknown simulated acquirer '{acquirer_code}'.")
        return ep

    def refresh_circuit(self, acquirer_code: str, *, now: datetime | None = None) -> CircuitState:
        """Transition OPEN circuit breakers to HALF_OPEN once cooldown expires."""
        ep = self.get_endpoint(acquirer_code)
        ts = now or datetime.now(UTC)
        if ep.circuit_state == CircuitState.OPEN and ep.opened_until is not None:
            if ts >= ep.opened_until:
                ep.circuit_state = CircuitState.HALF_OPEN
        return ep.circuit_state

    def select_acquirer(
        self,
        *,
        currency: Currency,
        amount: Decimal,
        prefer_lowest_cost: bool = True,
        now: datetime | None = None,
    ) -> RoutingDecision:
        """Choose optimal healthy acquirer plus ordered failover candidates."""
        if amount <= Decimal("0"):
            raise ValidationError("Routing amount must be greater than zero.")
        ts = now or datetime.now(UTC)

        eligible: list[AcquirerEndpoint] = []
        for code, ep in self._endpoints.items():
            if currency not in ep.supported_currencies:
                continue
            state = self.refresh_circuit(code, now=ts)
            if state != CircuitState.OPEN:
                eligible.append(ep)

        if not eligible:
            raise ConflictError(
                f"No healthy simulated acquirer available for currency '{currency.value}'."
            )

        if prefer_lowest_cost:
            eligible.sort(key=lambda ep: (ep.cost_bps, ep.priority, ep.acquirer_code))
        else:
            eligible.sort(key=lambda ep: (ep.priority, ep.cost_bps, ep.acquirer_code))

        primary = eligible[0]
        fallbacks = [ep.acquirer_code for ep in eligible[1:]]
        mode = "lowest_cost_healthy" if prefer_lowest_cost else "priority_healthy"
        return RoutingDecision(
            selected_acquirer=primary.acquirer_code,
            fallback_chain=fallbacks,
            estimated_cost_bps=primary.cost_bps,
            currency=currency,
            reason=f"Selected via {mode} ({primary.circuit_state.value}).",
        )

    def record_success(self, acquirer_code: str) -> AcquirerEndpoint:
        """Reset failure streak and close HALF_OPEN circuit breakers on success."""
        ep = self.get_endpoint(acquirer_code)
        ep.consecutive_failures = 0
        ep.total_successes += 1
        ep.circuit_state = CircuitState.CLOSED
        ep.opened_until = None
        return ep

    def record_failure(
        self,
        acquirer_code: str,
        *,
        now: datetime | None = None,
    ) -> AcquirerEndpoint:
        """Increment failure count and trip OPEN circuit breaker when threshold is hit."""
        ep = self.get_endpoint(acquirer_code)
        ts = now or datetime.now(UTC)
        ep.total_failures += 1
        ep.consecutive_failures += 1
        if (
            ep.circuit_state == CircuitState.HALF_OPEN
            or ep.consecutive_failures >= ep.failure_threshold
        ):
            ep.circuit_state = CircuitState.OPEN
            ep.opened_until = ts + timedelta(seconds=ep.cooldown_seconds)
        return ep

    def health_snapshot(self, *, now: datetime | None = None) -> list[dict[str, object]]:
        """Return health metrics and circuit state across all registered acquirers."""
        ts = now or datetime.now(UTC)
        rows: list[dict[str, object]] = []
        for code in sorted(self._endpoints):
            state = self.refresh_circuit(code, now=ts)
            ep = self._endpoints[code]
            total = ep.total_successes + ep.total_failures
            success_rate = round((ep.total_successes / total) * 100.0, 2) if total > 0 else 100.0
            rows.append(
                {
                    "acquirer_code": ep.acquirer_code,
                    "circuit_state": state.value,
                    "consecutive_failures": ep.consecutive_failures,
                    "success_rate_percent": success_rate,
                    "cost_bps": ep.cost_bps,
                }
            )
        return rows
