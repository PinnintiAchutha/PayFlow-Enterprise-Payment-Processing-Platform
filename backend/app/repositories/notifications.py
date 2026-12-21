"""Repository for user and merchant notifications."""

from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.constants import NotificationChannel, NotificationStatus
from app.models.finance_compliance import Notification
from app.repositories.base import BaseRepository


class NotificationRepository(BaseRepository[Notification]):
    """Data access layer for in-app, webhook, and simulated email notifications."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Notification)

    def list_for_user(
        self,
        *,
        user_id: str,
        offset: int = 0,
        limit: int = 20,
        status: NotificationStatus | None = None,
        category: str | None = None,
        channel: NotificationChannel | None = None,
    ) -> tuple[list[Notification], int]:
        """List notifications belonging to a specific user with optional filters."""
        filters: list[object] = [Notification.user_id == user_id]
        if status is not None:
            filters.append(Notification.status == status.value)
        if category is not None:
            filters.append(Notification.category == category)
        if channel is not None:
            filters.append(Notification.channel == channel.value)

        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=Notification.created_at.desc(),
        )

    def list_for_merchant(
        self,
        *,
        merchant_id: str,
        offset: int = 0,
        limit: int = 20,
        status: NotificationStatus | None = None,
    ) -> tuple[list[Notification], int]:
        """List merchant-scoped operational notifications."""
        filters: list[object] = [Notification.merchant_id == merchant_id]
        if status is not None:
            filters.append(Notification.status == status.value)
        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=Notification.created_at.desc(),
        )

    def count_unread(self, user_id: str) -> int:
        """Return count of unread notifications for a user."""
        stmt = (
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.user_id == user_id,
                Notification.status == NotificationStatus.UNREAD.value,
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def mark_all_read(self, user_id: str) -> int:
        """Mark all unread notifications for ``user_id`` as read."""
        now = datetime.now(UTC)
        stmt = (
            update(Notification)
            .where(
                Notification.user_id == user_id,
                Notification.status == NotificationStatus.UNREAD.value,
            )
            .values(status=NotificationStatus.READ.value, read_at=now, updated_at=now)
        )
        result = self.session.execute(stmt)
        self.session.flush()
        return int(result.rowcount or 0)
