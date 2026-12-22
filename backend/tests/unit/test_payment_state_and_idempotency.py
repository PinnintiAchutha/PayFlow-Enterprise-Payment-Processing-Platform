"""Unit tests for PaymentStateMachine and IdempotencyService."""

import pytest
from sqlalchemy.orm import Session

from app.core.constants import PaymentStatus
from app.core.exceptions import ConflictError, IdempotencyConflictError
from app.payments.idempotency import IdempotencyService
from app.payments.state_machine import PaymentStateMachine


def test_payment_state_machine_transitions() -> None:
    """Valid transitions succeed and invalid transitions raise ConflictError."""
    assert (
        PaymentStateMachine.assert_transition(PaymentStatus.INITIATED, PaymentStatus.AUTHORIZED)
        == PaymentStatus.AUTHORIZED
    )
    assert (
        PaymentStateMachine.assert_transition(PaymentStatus.AUTHORIZED, PaymentStatus.CAPTURED)
        == PaymentStatus.CAPTURED
    )
    assert (
        PaymentStateMachine.assert_transition(
            PaymentStatus.CAPTURED, PaymentStatus.PARTIALLY_REFUNDED
        )
        == PaymentStatus.PARTIALLY_REFUNDED
    )
    assert PaymentStateMachine.is_terminal(PaymentStatus.REFUNDED) is True
    assert PaymentStateMachine.is_terminal(PaymentStatus.CAPTURED) is False

    with pytest.raises(ConflictError):
        PaymentStateMachine.assert_transition(PaymentStatus.CANCELLED, PaymentStatus.CAPTURED)

    with pytest.raises(ConflictError):
        PaymentStateMachine.assert_transition(PaymentStatus.FAILED, PaymentStatus.AUTHORIZED)


def test_idempotency_service_replay_and_conflict(db_session: Session) -> None:
    """Matching payload replays cached response; mismatched payload raises 409 conflict."""
    svc = IdempotencyService(db_session)
    payload_a = {"merchant_id": "m1", "amount": "100.00", "currency": "USD"}

    assert (
        svc.check_or_replay(
            actor_id="u1",
            endpoint="/api/v1/payments",
            idempotency_key="key-001",
            request_payload=payload_a,
        )
        is None
    )

    svc.save_response(
        actor_id="u1",
        endpoint="/api/v1/payments",
        idempotency_key="key-001",
        request_payload=payload_a,
        status_code=201,
        response_body={"payment_reference": "pay_123"},
        resource_reference="pay_123",
    )
    db_session.commit()

    replayed = svc.check_or_replay(
        actor_id="u1",
        endpoint="/api/v1/payments",
        idempotency_key="key-001",
        request_payload={"currency": "USD", "amount": "100.00", "merchant_id": "m1"},
    )
    assert replayed is not None
    assert replayed.status_code == 201
    assert replayed.resource_reference == "pay_123"

    with pytest.raises(IdempotencyConflictError):
        svc.check_or_replay(
            actor_id="u1",
            endpoint="/api/v1/payments",
            idempotency_key="key-001",
            request_payload={"merchant_id": "m1", "amount": "200.00", "currency": "USD"},
        )
