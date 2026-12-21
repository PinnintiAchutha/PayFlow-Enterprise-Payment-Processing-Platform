"""Unit tests for the internal SimulatedPaymentGateway."""

from decimal import Decimal

from app.core.constants import Currency, PaymentMethod
from app.payments.gateway import GatewayAuthRequest, SimulatedPaymentGateway


def test_gateway_authorization_capture_void_and_signature() -> None:
    """Simulated gateway authorizes, captures, voids, and validates HMAC signatures."""
    gw = SimulatedPaymentGateway()
    auth_res = gw.authorize(
        GatewayAuthRequest(
            payment_reference="pay_test_001",
            merchant_code="mrc_001",
            amount=Decimal("150.00"),
            currency=Currency.USD,
            payment_method=PaymentMethod.SIMULATED_CARD,
            simulated_token="tok_sim_visa_4242",
        )
    )
    assert auth_res.approved is True
    assert auth_res.status_code == "AUTHORIZED"
    assert gw.verify_signature(auth_res, Decimal("150.00")) is True

    cap_res = gw.capture(gateway_auth_ref=auth_res.gateway_reference, amount=Decimal("150.00"))
    assert cap_res.approved is True
    assert cap_res.status_code == "CAPTURED"

    void_res = gw.void(gateway_auth_ref=auth_res.gateway_reference, amount=Decimal("150.00"))
    assert void_res.approved is True
    assert void_res.status_code == "VOIDED"

    ref_res = gw.refund(gateway_capture_ref=cap_res.gateway_reference, amount=Decimal("50.00"))
    assert ref_res.approved is True
    assert ref_res.status_code == "REFUNDED"


def test_gateway_deterministic_decline_and_timeout_simulations() -> None:
    """Deterministic simulation tokens and outcome flags trigger expected failure codes."""
    gw = SimulatedPaymentGateway()
    declined = gw.authorize(
        GatewayAuthRequest(
            payment_reference="pay_dec_1",
            merchant_code="mrc_001",
            amount=Decimal("99.00"),
            currency=Currency.USD,
            payment_method=PaymentMethod.SIMULATED_CARD,
            simulated_token="tok_sim_decline",
        )
    )
    assert declined.approved is False
    assert declined.reason_code == "SIM_DO_NOT_HONOR"

    timeout = gw.authorize(
        GatewayAuthRequest(
            payment_reference="pay_to_1",
            merchant_code="mrc_001",
            amount=Decimal("99.00"),
            currency=Currency.USD,
            payment_method=PaymentMethod.SIMULATED_CARD,
            simulate_outcome="timeout",
        )
    )
    assert timeout.approved is False
    assert timeout.reason_code == "SIM_TIMEOUT"

    insufficient = gw.authorize(
        GatewayAuthRequest(
            payment_reference="pay_ins_1",
            merchant_code="mrc_001",
            amount=Decimal("99.00"),
            currency=Currency.USD,
            payment_method=PaymentMethod.SIMULATED_CARD,
            simulated_token="tok_sim_insufficient",
        )
    )
    assert insufficient.approved is False
    assert insufficient.reason_code == "SIM_INSUFFICIENT_FUNDS"
