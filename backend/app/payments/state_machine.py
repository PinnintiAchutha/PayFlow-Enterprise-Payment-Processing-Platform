"""Strict finite-state machine governing PayFlow payment status transitions."""

from app.core.constants import PaymentStatus
from app.core.exceptions import ConflictError

VALID_PAYMENT_TRANSITIONS: dict[PaymentStatus, frozenset[PaymentStatus]] = {
    PaymentStatus.INITIATED: frozenset(
        {
            PaymentStatus.AUTHORIZED,
            PaymentStatus.CAPTURED,
            PaymentStatus.FAILED,
            PaymentStatus.CANCELLED,
        }
    ),
    PaymentStatus.AUTHORIZED: frozenset(
        {
            PaymentStatus.CAPTURED,
            PaymentStatus.CANCELLED,
            PaymentStatus.FAILED,
        }
    ),
    PaymentStatus.CAPTURED: frozenset(
        {
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }
    ),
    PaymentStatus.PARTIALLY_REFUNDED: frozenset(
        {
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }
    ),
    PaymentStatus.FAILED: frozenset(),
    PaymentStatus.CANCELLED: frozenset(),
    PaymentStatus.REFUNDED: frozenset(),
}


class PaymentStateMachine:
    """Enforces valid lifecycle transitions on Payment entities."""

    @staticmethod
    def can_transition(current: PaymentStatus | str, target: PaymentStatus | str) -> bool:
        """Return True if transitioning from ``current`` to ``target`` is permitted."""
        curr_enum = PaymentStatus(current)
        tgt_enum = PaymentStatus(target)
        return tgt_enum in VALID_PAYMENT_TRANSITIONS.get(curr_enum, frozenset())

    @staticmethod
    def assert_transition(
        current: PaymentStatus | str, target: PaymentStatus | str
    ) -> PaymentStatus:
        """Validate transition or raise ConflictError."""
        curr_enum = PaymentStatus(current)
        tgt_enum = PaymentStatus(target)
        if not PaymentStateMachine.can_transition(curr_enum, tgt_enum):
            raise ConflictError(
                f"Invalid payment state transition from '{curr_enum.value}' to '{tgt_enum.value}'.",
                details={"current_status": curr_enum.value, "target_status": tgt_enum.value},
            )
        return tgt_enum

    @staticmethod
    def is_terminal(status: PaymentStatus | str) -> bool:
        """Return True when payment is in a terminal non-mutable state."""
        return len(VALID_PAYMENT_TRANSITIONS.get(PaymentStatus(status), frozenset())) == 0
