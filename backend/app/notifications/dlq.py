"""Webhook subscription registry, exponential-backoff scheduler, and Dead-Letter Queue."""

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.notifications.webhook_dispatcher import WebhookPayloadSigner


class DeliveryStatus(StrEnum):
    """Lifecycle states of a simulated outbound webhook delivery."""

    PENDING = "pending"
    RETRYING = "retrying"
    DELIVERED = "delivered"
    DEAD_LETTER = "dead_letter"


@dataclass
class WebhookSubscription:
    """Merchant or developer webhook endpoint configuration."""

    subscription_reference: str
    owner_user_id: str
    merchant_id: str | None
    target_url: str
    event_types: list[str]
    signing_secret: str
    is_active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def matches_event(self, event_type: str) -> bool:
        """Return True if this subscription accepts ``event_type``."""
        if not self.is_active:
            return False
        if "*" in self.event_types or event_type in self.event_types:
            return True
        prefix = event_type.split(".", 1)[0]
        return f"{prefix}.*" in self.event_types


@dataclass
class WebhookDeliveryRecord:
    """Tracks outbound webhook delivery attempts, backoff timestamps, and DLQ state."""

    delivery_reference: str
    subscription_reference: str
    merchant_id: str | None
    event_id: str
    event_type: str
    payload_json: str
    signature_header: str
    status: DeliveryStatus
    attempt_count: int
    max_attempts: int
    next_attempt_at: datetime
    last_http_status: int | None = None
    last_error: str | None = None
    delivered_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class WebhookSubscriptionManager:
    """Manages webhook endpoint subscriptions, signed queueing, retries, and DLQ replays."""

    BACKOFF_SECONDS: tuple[int, ...] = (10, 60, 300, 1800, 3600)

    def __init__(self, *, default_max_attempts: int = 3) -> None:
        self.default_max_attempts = max(1, default_max_attempts)
        self._subscriptions: dict[str, WebhookSubscription] = {}
        self._deliveries: dict[str, WebhookDeliveryRecord] = {}

    @staticmethod
    def _validate_target_url(target_url: str) -> str:
        cleaned = target_url.strip()
        if not cleaned.startswith(("https://", "http://")):
            raise ValidationError("Webhook target_url must start with 'https://' or 'http://'.")
        return cleaned

    def register_subscription(
        self,
        *,
        owner_user_id: str,
        merchant_id: str | None,
        target_url: str,
        event_types: list[str],
        now: datetime | None = None,
    ) -> WebhookSubscription:
        """Create an active webhook subscription with a fresh HMAC signing secret."""
        clean_url = self._validate_target_url(target_url)
        clean_events = [evt.strip() for evt in event_types if evt.strip()]
        if not clean_events:
            raise ValidationError("At least one subscribed event type is required.")

        ts = now or datetime.now(UTC)
        sub = WebhookSubscription(
            subscription_reference=generate_reference("whsub"),
            owner_user_id=owner_user_id,
            merchant_id=merchant_id,
            target_url=clean_url,
            event_types=clean_events,
            signing_secret=f"whsec_sim_{secrets.token_urlsafe(24)}",
            is_active=True,
            created_at=ts,
            updated_at=ts,
        )
        self._subscriptions[sub.subscription_reference] = sub
        return sub

    def get_subscription(self, subscription_reference: str) -> WebhookSubscription:
        """Fetch subscription by reference or raise NotFoundError."""
        sub = self._subscriptions.get(subscription_reference)
        if sub is None:
            raise NotFoundError(
                "WebhookSubscription not found.",
                details={"subscription_reference": subscription_reference},
            )
        return sub

    def list_subscriptions(self, *, owner_user_id: str | None = None) -> list[WebhookSubscription]:
        """List registered webhook subscriptions optionally scoped by owner."""
        subs = list(self._subscriptions.values())
        if owner_user_id is not None:
            subs = [s for s in subs if s.owner_user_id == owner_user_id]
        return sorted(subs, key=lambda s: s.created_at, reverse=True)

    def rotate_secret(
        self,
        subscription_reference: str,
        *,
        now: datetime | None = None,
    ) -> WebhookSubscription:
        """Generate a new HMAC signing secret for an existing webhook subscription."""
        sub = self.get_subscription(subscription_reference)
        sub.signing_secret = f"whsec_sim_{secrets.token_urlsafe(24)}"
        sub.updated_at = now or datetime.now(UTC)
        return sub

    def enqueue_event(
        self,
        *,
        event_type: str,
        data: dict[str, Any],
        merchant_id: str | None = None,
        max_attempts: int | None = None,
        now: datetime | None = None,
    ) -> list[WebhookDeliveryRecord]:
        """Sign and queue webhook deliveries for every matching active subscription."""
        ts = now or datetime.now(UTC)
        queued: list[WebhookDeliveryRecord] = []
        attempts_cap = max(1, max_attempts or self.default_max_attempts)

        for sub in self._subscriptions.values():
            if merchant_id is not None and sub.merchant_id not in (None, merchant_id):
                continue
            if not sub.matches_event(event_type):
                continue

            signed = WebhookPayloadSigner.sign_payload(
                secret=sub.signing_secret,
                payload={"event_type": event_type, "data": data},
                timestamp=int(ts.timestamp()),
            )
            delivery = WebhookDeliveryRecord(
                delivery_reference=generate_reference("whd"),
                subscription_reference=sub.subscription_reference,
                merchant_id=sub.merchant_id,
                event_id=signed.event_id,
                event_type=event_type,
                payload_json=signed.payload_json,
                signature_header=signed.signature_header,
                status=DeliveryStatus.PENDING,
                attempt_count=0,
                max_attempts=attempts_cap,
                next_attempt_at=ts,
                created_at=ts,
            )
            self._deliveries[delivery.delivery_reference] = delivery
            queued.append(delivery)
        return queued

    def get_delivery(self, delivery_reference: str) -> WebhookDeliveryRecord:
        """Fetch a queued webhook delivery record or raise NotFoundError."""
        rec = self._deliveries.get(delivery_reference)
        if rec is None:
            raise NotFoundError(
                "WebhookDeliveryRecord not found.",
                details={"delivery_reference": delivery_reference},
            )
        return rec

    def list_due_deliveries(self, *, as_of: datetime | None = None) -> list[WebhookDeliveryRecord]:
        """Return deliveries eligible for immediate or retry dispatch."""
        cutoff = as_of or datetime.now(UTC)
        return [
            d
            for d in self._deliveries.values()
            if d.status in {DeliveryStatus.PENDING, DeliveryStatus.RETRYING}
            and d.next_attempt_at <= cutoff
        ]

    def record_attempt_outcome(
        self,
        delivery_reference: str,
        *,
        http_status: int,
        error_message: str | None = None,
        now: datetime | None = None,
    ) -> WebhookDeliveryRecord:
        """Record an HTTP attempt outcome advancing retries or moving to Dead-Letter Queue."""
        rec = self.get_delivery(delivery_reference)
        if rec.status == DeliveryStatus.DELIVERED:
            raise ConflictError("Delivery has already succeeded.")
        if rec.status == DeliveryStatus.DEAD_LETTER:
            raise ConflictError("Dead-lettered delivery must be explicitly replayed first.")

        ts = now or datetime.now(UTC)
        rec.attempt_count += 1
        rec.last_http_status = http_status

        if 200 <= http_status < 300:
            rec.status = DeliveryStatus.DELIVERED
            rec.last_error = None
            rec.delivered_at = ts
            return rec

        rec.last_error = error_message or f"HTTP {http_status} error from endpoint"
        if rec.attempt_count >= rec.max_attempts:
            rec.status = DeliveryStatus.DEAD_LETTER
            return rec

        backoff_idx = min(rec.attempt_count - 1, len(self.BACKOFF_SECONDS) - 1)
        delay = self.BACKOFF_SECONDS[backoff_idx]
        rec.status = DeliveryStatus.RETRYING
        rec.next_attempt_at = ts + timedelta(seconds=delay)
        return rec

    def list_dead_letters(self, *, merchant_id: str | None = None) -> list[WebhookDeliveryRecord]:
        """List exhausted webhook deliveries awaiting inspection or manual replay."""
        items = [d for d in self._deliveries.values() if d.status == DeliveryStatus.DEAD_LETTER]
        if merchant_id is not None:
            items = [d for d in items if d.merchant_id == merchant_id]
        return sorted(items, key=lambda d: d.created_at, reverse=True)

    def replay_dead_letter(
        self,
        delivery_reference: str,
        *,
        reset_attempts: bool = True,
        now: datetime | None = None,
    ) -> WebhookDeliveryRecord:
        """Re-queue a dead-lettered webhook delivery with refreshed signature timestamp."""
        rec = self.get_delivery(delivery_reference)
        if rec.status != DeliveryStatus.DEAD_LETTER:
            raise ConflictError("Only DEAD_LETTER deliveries can be replayed.")

        sub = self.get_subscription(rec.subscription_reference)
        ts = now or datetime.now(UTC)
        rec.status = DeliveryStatus.PENDING
        rec.next_attempt_at = ts
        rec.last_error = None
        if reset_attempts:
            rec.attempt_count = 0

        # Refresh HMAC signature timestamp cleanly when subscription is still active
        signed = WebhookPayloadSigner.sign_payload(
            secret=sub.signing_secret,
            payload={"event_type": rec.event_type, "replayed": True},
            event_id=rec.event_id,
            timestamp=int(ts.timestamp()),
        )
        rec.signature_header = signed.signature_header
        rec.payload_json = signed.payload_json
        return rec
