"""Pydantic schemas for notifications, dispatch payloads, and read tracking."""

import json
from datetime import datetime
from typing import Any

from pydantic import Field

from app.core.constants import NotificationChannel, NotificationStatus
from app.schemas.common import PayFlowBaseSchema


class NotificationResponse(PayFlowBaseSchema):
    """Serialized notification record returned to users and merchants."""

    id: str
    user_id: str
    merchant_id: str | None = None
    channel: NotificationChannel
    category: str
    title: str
    message: str
    payload: dict[str, Any] = Field(default_factory=dict)
    status: NotificationStatus
    read_at: datetime | None = None
    created_at: datetime

    @classmethod
    def from_orm_model(cls, model: Any) -> "NotificationResponse":
        """Parse serialized JSON payload safely from ORM Notification instance."""
        try:
            payload = json.loads(model.payload_json or "{}")
            if not isinstance(payload, dict):
                payload = {"raw": payload}
        except json.JSONDecodeError:
            payload = {}
        return cls(
            id=model.id,
            user_id=model.user_id,
            merchant_id=model.merchant_id,
            channel=NotificationChannel(model.channel),
            category=model.category,
            title=model.title,
            message=model.message,
            payload=payload,
            status=NotificationStatus(model.status),
            read_at=model.read_at,
            created_at=model.created_at,
        )


class NotificationSendRequest(PayFlowBaseSchema):
    """Admin request to dispatch a custom operational notification to a user."""

    user_id: str
    merchant_id: str | None = None
    channel: NotificationChannel = NotificationChannel.IN_APP
    category: str = Field(default="system_alert", min_length=2, max_length=48)
    title: str = Field(min_length=3, max_length=180)
    message: str = Field(min_length=3, max_length=2000)
    payload: dict[str, Any] = Field(default_factory=dict)


class NotificationUnreadCountResponse(PayFlowBaseSchema):
    """Unread notification count badge payload."""

    unread_count: int


class NotificationBulkReadResponse(PayFlowBaseSchema):
    """Summary count of notifications marked read."""

    updated_count: int
