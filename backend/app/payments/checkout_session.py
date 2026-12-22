"""Hosted checkout session orchestration and simulated 3DS2 challenge engine."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


class CheckoutSessionStatus(StrEnum):
    """Lifecycle states for a hosted PayFlow checkout session."""

    OPEN = "open"
    AWAITING_3DS = "awaiting_3ds"
    AUTHORIZED = "authorized"
    COMPLETED = "completed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class CheckoutLineItem:
    """Line item inside a checkout basket priced strictly with Decimal precision."""

    sku: str
    description: str
    quantity: int
    unit_price: Decimal


@dataclass
class ThreeDSChallengeState:
    """Simulated EMV 3-D Secure v2.2 ACS challenge state."""

    acs_transaction_id: str
    challenge_token_digest: str
    status: str  # "pending" | "authenticated" | "failed"
    attempts: int = 0
    max_attempts: int = 3
    authenticated_at: datetime | None = None


@dataclass
class CheckoutSession:
    """Stateful checkout session enforcing basket total parity and optional 3DS2 step-up."""

    session_reference: str
    merchant_id: str
    customer_user_id: str | None
    currency: Currency
    line_items: list[CheckoutLineItem]
    subtotal_amount: Decimal
    tax_amount: Decimal
    shipping_amount: Decimal
    total_amount: Decimal
    status: CheckoutSessionStatus
    require_3ds: bool
    created_at: datetime
    expires_at: datetime
    challenge: ThreeDSChallengeState | None = None
    payment_reference: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)


class CheckoutSessionEngine:
    """Manages hosted checkout sessions, basket math, and offline 3DS2 ACS challenges."""

    def __init__(self, *, signing_secret: str = "payflow-sim-3ds2-acs-key") -> None:
        self._signing_secret = signing_secret.encode("utf-8")
        self._sessions: dict[str, CheckoutSession] = {}
        self._idempotency: dict[str, str] = {}

    def _compute_challenge_digest(self, session_ref: str, acs_tx_id: str, otp_code: str) -> str:
        msg = f"{session_ref}:{acs_tx_id}:{otp_code}".encode()
        return hmac.new(self._signing_secret, msg, hashlib.sha256).hexdigest()

    def create_session(
        self,
        *,
        merchant_id: str,
        currency: Currency,
        line_items: list[CheckoutLineItem],
        tax_amount: Decimal | str = Decimal("0"),
        shipping_amount: Decimal | str = Decimal("0"),
        customer_user_id: str | None = None,
        ttl_minutes: int = 30,
        three_ds_threshold: Decimal | str = Decimal("250.00"),
        idempotency_key: str | None = None,
        now: datetime | None = None,
    ) -> CheckoutSession:
        """Create a checkout session computing exact subtotal + tax + shipping total."""
        if idempotency_key and idempotency_key in self._idempotency:
            return self._sessions[self._idempotency[idempotency_key]]

        if not line_items:
            raise ValidationError("Checkout session requires at least one line item.")
        if ttl_minutes < 1 or ttl_minutes > 1440:
            raise ValidationError("ttl_minutes must be between 1 and 1440.")

        subtotal = Decimal("0")
        normalized_items: list[CheckoutLineItem] = []
        for item in line_items:
            if item.quantity <= 0:
                raise ValidationError(f"Line item '{item.sku}' quantity must be positive.")
            unit = validate_positive_amount(item.unit_price, currency=currency)
            subtotal = quantize_amount(subtotal + (unit * Decimal(item.quantity)), currency)
            normalized_items.append(
                CheckoutLineItem(
                    sku=item.sku.strip(),
                    description=item.description.strip(),
                    quantity=item.quantity,
                    unit_price=unit,
                )
            )

        tax = quantize_amount(tax_amount, currency)
        shipping = quantize_amount(shipping_amount, currency)
        if tax < Decimal("0") or shipping < Decimal("0"):
            raise ValidationError("Tax and shipping amounts cannot be negative.")

        total = quantize_amount(subtotal + tax + shipping, currency)
        threshold = quantize_amount(three_ds_threshold, currency)
        ts = now or datetime.now(UTC)

        session = CheckoutSession(
            session_reference=generate_reference("chk"),
            merchant_id=merchant_id,
            customer_user_id=customer_user_id,
            currency=currency,
            line_items=normalized_items,
            subtotal_amount=subtotal,
            tax_amount=tax,
            shipping_amount=shipping,
            total_amount=total,
            status=CheckoutSessionStatus.OPEN,
            require_3ds=(total >= threshold),
            created_at=ts,
            expires_at=ts + timedelta(minutes=ttl_minutes),
        )
        self._sessions[session.session_reference] = session
        if idempotency_key:
            self._idempotency[idempotency_key] = session.session_reference
        return session

    def get_session(self, session_reference: str) -> CheckoutSession:
        """Retrieve checkout session or raise NotFoundError."""
        sess = self._sessions.get(session_reference)
        if sess is None:
            raise NotFoundError(
                "CheckoutSession not found.",
                details={"session_reference": session_reference},
            )
        return sess

    def start_3ds_challenge(
        self,
        session_reference: str,
        *,
        simulated_otp: str = "654321",
        now: datetime | None = None,
    ) -> ThreeDSChallengeState:
        """Initiate a simulated 3DS2 ACS challenge when step-up authentication applies."""
        sess = self.get_session(session_reference)
        ts = now or datetime.now(UTC)
        if ts >= sess.expires_at or sess.status == CheckoutSessionStatus.EXPIRED:
            sess.status = CheckoutSessionStatus.EXPIRED
            raise ConflictError("Checkout session has expired.")
        if sess.status not in {CheckoutSessionStatus.OPEN, CheckoutSessionStatus.AWAITING_3DS}:
            raise ConflictError(f"Cannot initiate 3DS in state '{sess.status.value}'.")

        acs_tx_id = generate_reference("acs")
        digest = self._compute_challenge_digest(sess.session_reference, acs_tx_id, simulated_otp)
        sess.challenge = ThreeDSChallengeState(
            acs_transaction_id=acs_tx_id,
            challenge_token_digest=digest,
            status="pending",
        )
        sess.status = CheckoutSessionStatus.AWAITING_3DS
        return sess.challenge

    def verify_3ds_challenge(
        self,
        session_reference: str,
        *,
        submitted_otp: str,
        now: datetime | None = None,
    ) -> CheckoutSession:
        """Verify 3DS2 challenge response enforcing max 3 attempts and constant-time HMAC check."""
        sess = self.get_session(session_reference)
        ts = now or datetime.now(UTC)
        if ts >= sess.expires_at or sess.status == CheckoutSessionStatus.EXPIRED:
            sess.status = CheckoutSessionStatus.EXPIRED
            raise ConflictError("Checkout session expired prior to 3DS verification.")
        if sess.status != CheckoutSessionStatus.AWAITING_3DS or sess.challenge is None:
            raise ConflictError("No active 3DS challenge pending for checkout session.")

        ch = sess.challenge
        if ch.attempts >= ch.max_attempts:
            ch.status = "failed"
            raise ValidationError("Maximum 3DS authentication attempts exceeded.")

        ch.attempts += 1
        expected = self._compute_challenge_digest(
            sess.session_reference, ch.acs_transaction_id, submitted_otp
        )
        if not hmac.compare_digest(expected, ch.challenge_token_digest):
            if ch.attempts >= ch.max_attempts:
                ch.status = "failed"
            raise ValidationError(
                "Invalid 3DS challenge verification code.",
                details={"attempts_remaining": str(ch.max_attempts - ch.attempts)},
            )

        ch.status = "authenticated"
        ch.authenticated_at = ts
        sess.status = CheckoutSessionStatus.AUTHORIZED
        return sess

    def complete_checkout(
        self,
        session_reference: str,
        *,
        payment_reference: str,
        now: datetime | None = None,
    ) -> CheckoutSession:
        """Mark checkout completed once 3DS (if required) and authorization pass."""
        sess = self.get_session(session_reference)
        ts = now or datetime.now(UTC)
        if ts >= sess.expires_at or sess.status == CheckoutSessionStatus.EXPIRED:
            sess.status = CheckoutSessionStatus.EXPIRED
            raise ConflictError("Cannot complete expired checkout session.")
        if sess.status in {CheckoutSessionStatus.CANCELLED, CheckoutSessionStatus.COMPLETED}:
            raise ConflictError(
                f"Checkout session already in terminal state '{sess.status.value}'."
            )
        if sess.require_3ds and sess.status != CheckoutSessionStatus.AUTHORIZED:
            raise ConflictError("Checkout requires completed 3DS2 authentication before capture.")

        sess.payment_reference = payment_reference.strip()
        sess.status = CheckoutSessionStatus.COMPLETED
        return sess

    def expire_stale_sessions(self, *, now: datetime | None = None) -> int:
        """Expire all open/awaiting sessions past their TTL deadline."""
        ts = now or datetime.now(UTC)
        expired_count = 0
        for sess in self._sessions.values():
            if sess.status in {CheckoutSessionStatus.OPEN, CheckoutSessionStatus.AWAITING_3DS}:
                if ts >= sess.expires_at:
                    sess.status = CheckoutSessionStatus.EXPIRED
                    expired_count += 1
        return expired_count
