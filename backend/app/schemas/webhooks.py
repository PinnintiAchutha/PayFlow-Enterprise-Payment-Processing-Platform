"""Pydantic schemas for webhook subscriptions, delivery attempts, and Dead-Letter Queue."""

from datetime import datetime
from typing import Any

from pydantic import Field

from app.notifications.dlq import DeliveryStatus
from app.schemas.common import PayFlowBaseSchema


class WebhookSubscriptionCreateRequest(PayFlowBaseSchema):
    """Register a simulated webhook subscriber endpoint."""

    merchant_id: str | None = Field(default=None, max_length=36)
    target_url: str = Field(..., min_length=10, max_length=500)
    event_types: list[str] = Field(
        default_factory=lambda: ["payment.captured", "refund.completed"]
    )


class WebhookSubscriptionResponse(PayFlowBaseSchema):
    """Public metadata for a webhook subscription (omits signing secret)."""

    subscription_reference: str
    owner_user_id: str
    merchant_id: str | None = None
    target_url: str
    event_types: list[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class WebhookSubscriptionSecretResponse(WebhookSubscriptionResponse):
    """Returned once on registration or secret rotation with HMAC secret."""

    signing_secret: str


class WebhookDispatchRequest(PayFlowBaseSchema):
    """Trigger simulated event fanout across matching active subscriptions."""

    event_type: str = Field(..., min_length=3, max_length=64)
    merchant_id: str | None = Field(default=None, max_length=36)
    data: dict[str, Any] = Field(default_factory=dict)
    max_attempts: int = Field(default=3, ge=1, le=10)


class WebhookDeliveryAttemptRequest(PayFlowBaseSchema):
    """Record simulated endpoint HTTP outcome for a queued delivery."""

    http_status: int = Field(..., ge=100, le=599)
    error_message: str | None = Field(default=None, max_length=500)


class WebhookDeliveryResponse(PayFlowBaseSchema):
    """Serialized webhook delivery record and retry/DLQ state."""

    delivery_reference: str
    subscription_reference: str
    merchant_id: str | None = None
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
    created_at: datetime
