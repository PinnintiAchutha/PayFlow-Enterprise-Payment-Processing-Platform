"""Internal simulated payment gateway (no real banking or card data)."""

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.core.constants import Currency, PaymentMethod
from app.core.identifiers import generate_reference


@dataclass(frozen=True, slots=True)
class GatewayAuthRequest:
    """Normalized internal authorization request sent to the simulated gateway."""

    payment_reference: str
    merchant_code: str
    amount: Decimal
    currency: Currency
    payment_method: PaymentMethod
    simulated_token: str | None = None
    simulate_outcome: str | None = None  # optional test hook: "decline", "timeout", "insufficient"


@dataclass(frozen=True, slots=True)
class GatewayResponse:
    """Deterministic result returned by the simulated payment gateway."""

    approved: bool
    gateway_reference: str
    status_code: str
    reason_code: str | None = None
    reason_message: str | None = None
    processed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    signature: str = ""


class SimulatedPaymentGateway:
    """Deterministic, zero-external-network payment gateway simulator.

    Supports simulated card tokens, virtual wallet authorizations, simulated
    bank transfers, and simulated UPI flows without storing real credentials.
    """

    def __init__(self, webhook_secret: str = "payflow-sim-gateway-secret") -> None:
        self._webhook_secret = webhook_secret.encode("utf-8")

    def _sign_response(self, gateway_ref: str, status_code: str, amount: Decimal) -> str:
        message = f"{gateway_ref}:{status_code}:{amount}".encode()
        return hmac.new(self._webhook_secret, message, hashlib.sha256).hexdigest()

    def authorize(self, req: GatewayAuthRequest) -> GatewayResponse:
        """Simulate payment authorization against internal gateway rules."""
        gw_ref = generate_reference("gw_auth")

        outcome = (req.simulate_outcome or "").strip().lower()
        token = (req.simulated_token or "").strip().lower()

        # Deterministic simulation triggers for QA and automated integration tests
        if outcome == "timeout" or token == "tok_sim_timeout":
            return GatewayResponse(
                approved=False,
                gateway_reference=gw_ref,
                status_code="GATEWAY_TIMEOUT",
                reason_code="SIM_TIMEOUT",
                reason_message="Simulated upstream processor timeout.",
                signature=self._sign_response(gw_ref, "GATEWAY_TIMEOUT", req.amount),
            )

        if outcome == "insufficient" or token == "tok_sim_insufficient":
            return GatewayResponse(
                approved=False,
                gateway_reference=gw_ref,
                status_code="DECLINED",
                reason_code="SIM_INSUFFICIENT_FUNDS",
                reason_message="Simulated instrument reported insufficient funds.",
                signature=self._sign_response(gw_ref, "DECLINED", req.amount),
            )

        if outcome == "decline" or token == "tok_sim_decline":
            return GatewayResponse(
                approved=False,
                gateway_reference=gw_ref,
                status_code="DECLINED",
                reason_code="SIM_DO_NOT_HONOR",
                reason_message="Simulated authorization declined by issuer.",
                signature=self._sign_response(gw_ref, "DECLINED", req.amount),
            )

        # Simulated per-method ceiling checks
        if req.payment_method == PaymentMethod.SIMULATED_UPI and req.amount > Decimal("200000.00"):
            return GatewayResponse(
                approved=False,
                gateway_reference=gw_ref,
                status_code="DECLINED",
                reason_code="SIM_METHOD_LIMIT_EXCEEDED",
                reason_message="Simulated UPI limit exceeded for single payment.",
                signature=self._sign_response(gw_ref, "DECLINED", req.amount),
            )

        return GatewayResponse(
            approved=True,
            gateway_reference=gw_ref,
            status_code="AUTHORIZED",
            signature=self._sign_response(gw_ref, "AUTHORIZED", req.amount),
        )

    def capture(self, *, gateway_auth_ref: str, amount: Decimal) -> GatewayResponse:
        """Simulate capture of an authorized payment."""
        gw_ref = generate_reference("gw_cap")
        if not gateway_auth_ref:
            return GatewayResponse(
                approved=False,
                gateway_reference=gw_ref,
                status_code="FAILED",
                reason_code="MISSING_AUTH_REF",
                reason_message="Authorization reference is required to capture.",
                signature=self._sign_response(gw_ref, "FAILED", amount),
            )
        return GatewayResponse(
            approved=True,
            gateway_reference=gw_ref,
            status_code="CAPTURED",
            signature=self._sign_response(gw_ref, "CAPTURED", amount),
        )

    def void(self, *, gateway_auth_ref: str, amount: Decimal) -> GatewayResponse:
        """Simulate voiding/cancelling an uncaptured authorization."""
        gw_ref = generate_reference("gw_void")
        return GatewayResponse(
            approved=True,
            gateway_reference=gw_ref,
            status_code="VOIDED",
            signature=self._sign_response(gw_ref, "VOIDED", amount),
        )

    def refund(self, *, gateway_capture_ref: str, amount: Decimal) -> GatewayResponse:
        """Simulate issuing a full or partial refund through the gateway."""
        gw_ref = generate_reference("gw_ref")
        return GatewayResponse(
            approved=True,
            gateway_reference=gw_ref,
            status_code="REFUNDED",
            signature=self._sign_response(gw_ref, "REFUNDED", amount),
        )

    def verify_signature(self, response: GatewayResponse, amount: Decimal) -> bool:
        """Verify HMAC signature on a simulated gateway response."""
        expected = self._sign_response(response.gateway_reference, response.status_code, amount)
        return hmac.compare_digest(expected, response.signature)
