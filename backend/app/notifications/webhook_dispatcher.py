"""HMAC-SHA256 webhook payload signer and simulated outbound delivery engine."""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.constants import NotificationChannel, NotificationStatus
from app.core.identifiers import generate_reference
from app.models.finance_compliance import Notification

DEFAULT_RETRY_BACKOFF_SECONDS = (30, 120, 600, 3600)


@dataclass(frozen=True, slots=True)
class WebhookSignatureResult:
    """Signed webhook header and canonical payload string."""

    event_id: str
    timestamp: int
    signature_header: str
    payload_json: str


@dataclass(frozen=True, slots=True)
class WebhookDeliveryReceipt:
    """Simulated outbound delivery attempt result."""

    delivery_id: str
    event_type: str
    target_url: str
    delivered: bool
    http_status_simulated: int
    signature_header: str
    next_retry_at: datetime | None = None


class WebhookPayloadSigner:
    """Generates and verifies Stripe-style ``t=<ts>,v1=<hmac>`` webhook signatures."""

    @staticmethod
    def sign_payload(
        *,
        secret: str,
        payload: dict[str, Any],
        event_id: str | None = None,
        timestamp: int | None = None,
    ) -> WebhookSignatureResult:
        """Produce canonical JSON and HMAC-SHA256 signature header."""
        ts = timestamp if timestamp is not None else int(time.time())
        evt = event_id or generate_reference("evt")
        envelope = {
            "event_id": evt,
            "created": ts,
            "data": payload,
        }
        canonical = json.dumps(envelope, sort_keys=True, separators=(",", ":"), default=str)
        signed_message = f"{ts}.{canonical}".encode()
        digest = hmac.new(secret.encode("utf-8"), signed_message, hashlib.sha256).hexdigest()
        header = f"t={ts},v1={digest}"
        return WebhookSignatureResult(
            event_id=evt,
            timestamp=ts,
            signature_header=header,
            payload_json=canonical,
        )

    @staticmethod
    def verify_signature(
        *,
        secret: str,
        payload_json: str,
        signature_header: str,
        tolerance_seconds: int = 300,
        now_ts: int | None = None,
    ) -> bool:
        """Verify HMAC signature digest and timestamp replay window in constant time."""
        parts: dict[str, str] = {}
        for chunk in signature_header.split(","):
            if "=" in chunk:
                k, v = chunk.split("=", 1)
                parts[k.strip()] = v.strip()

        raw_ts = parts.get("t")
        provided_sig = parts.get("v1")
        if not raw_ts or not provided_sig:
            return False
        try:
            ts = int(raw_ts)
        except ValueError:
            return False

        current = now_ts if now_ts is not None else int(time.time())
        if abs(current - ts) > tolerance_seconds:
            return False

        expected = hmac.new(
            secret.encode("utf-8"),
            f"{ts}.{payload_json}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, provided_sig)


class SimulatedWebhookDispatcher:
    """Dispatches signed simulated merchant webhooks and persists Notification audit logs."""

    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def compute_next_retry(attempt: int, *, base_time: datetime | None = None) -> datetime | None:
        """Calculate exponential retry timestamp or None once retry schedule is exhausted."""
        if attempt < 1 or attempt > len(DEFAULT_RETRY_BACKOFF_SECONDS):
            return None
        now = base_time or datetime.now(UTC)
        return now + timedelta(seconds=DEFAULT_RETRY_BACKOFF_SECONDS[attempt - 1])

    def dispatch_event(
        self,
        *,
        user_id: str,
        merchant_id: str,
        target_url: str,
        event_type: str,
        payload: dict[str, Any],
        signing_secret: str,
        simulate_fail: bool = False,
        attempt: int = 1,
    ) -> WebhookDeliveryReceipt:
        """Sign event payload, simulate delivery outcome, and store webhook notification."""
        signed = WebhookPayloadSigner.sign_payload(
            secret=signing_secret,
            payload={"event_type": event_type, "payload": payload},
        )
        delivery_id = generate_reference("whd")
        delivered = not simulate_fail and not target_url.startswith("https://fail.")
        http_code = 200 if delivered else 503
        next_retry = None if delivered else self.compute_next_retry(attempt)

        notif = Notification(
            user_id=user_id,
            merchant_id=merchant_id,
            channel=NotificationChannel.WEBHOOK_SIM.value,
            category="webhook",
            title=f"Webhook {event_type} ({'Delivered' if delivered else 'Retry Scheduled'})",
            message=f"Simulated HTTP {http_code} to {target_url}",
            payload_json=json.dumps(
                {
                    "delivery_id": delivery_id,
                    "event_id": signed.event_id,
                    "event_type": event_type,
                    "http_status": http_code,
                    "signature_header": signed.signature_header,
                }
            ),
            status=(
                NotificationStatus.READ.value
                if delivered
                else NotificationStatus.UNREAD.value
            ),
        )
        self.session.add(notif)
        self.session.flush()

        return WebhookDeliveryReceipt(
            delivery_id=delivery_id,
            event_type=event_type,
            target_url=target_url,
            delivered=delivered,
            http_status_simulated=http_code,
            signature_header=signed.signature_header,
            next_retry_at=next_retry,
        )
