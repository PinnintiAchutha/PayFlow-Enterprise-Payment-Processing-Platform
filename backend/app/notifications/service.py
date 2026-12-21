"""Notification dispatching, lifecycle management, and domain event hooks."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.constants import NotificationChannel, NotificationStatus
from app.core.exceptions import AuthorizationError
from app.models.finance_compliance import Notification
from app.notifications.templates import (
    render_fraud_notification,
    render_payment_notification,
    render_refund_notification,
    render_settlement_notification,
)
from app.repositories.notifications import NotificationRepository
from app.schemas.notifications import (
    NotificationBulkReadResponse,
    NotificationResponse,
    NotificationSendRequest,
    NotificationUnreadCountResponse,
)
from app.services.base import BaseService


class NotificationService(BaseService):
    """Creates, dispatches, and manages lifecycle transitions of user notifications."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.notifications = NotificationRepository(session)

    def send_notification(
        self,
        *,
        user_id: str,
        merchant_id: str | None = None,
        channel: NotificationChannel = NotificationChannel.IN_APP,
        category: str,
        title: str,
        message: str,
        payload: dict[str, Any] | None = None,
        commit: bool = False,
    ) -> NotificationResponse:
        """Persist a new notification entry in the active database session."""
        entry = Notification(
            user_id=user_id,
            merchant_id=merchant_id,
            channel=channel.value,
            category=category,
            title=title,
            message=message,
            payload_json=json.dumps(payload or {}, default=str),
            status=NotificationStatus.UNREAD.value,
        )
        self.notifications.create(entry)
        if commit:
            self.session.commit()
        return NotificationResponse.from_orm_model(entry)

    def send_custom(
        self,
        request: NotificationSendRequest,
        *,
        commit: bool = True,
    ) -> NotificationResponse:
        """Dispatch an explicit admin/system notification from an API request."""
        return self.send_notification(
            user_id=request.user_id,
            merchant_id=request.merchant_id,
            channel=request.channel,
            category=request.category,
            title=request.title,
            message=request.message,
            payload=request.payload,
            commit=commit,
        )

    def notify_payment_status(
        self,
        *,
        customer_user_id: str,
        merchant_owner_user_id: str | None,
        merchant_id: str,
        payment_reference: str,
        amount: Decimal,
        currency: str,
        status: str,
    ) -> None:
        """Notify customer (and merchant owner when captured) of payment status."""
        cust_tpl = render_payment_notification(
            payment_reference=payment_reference,
            amount=amount,
            currency=currency,
            status=status,
            recipient_role="customer",
        )
        meta = {"payment_reference": payment_reference, "status": status, "amount": str(amount)}
        self.send_notification(
            user_id=customer_user_id,
            merchant_id=merchant_id,
            category=cust_tpl.category,
            title=cust_tpl.title,
            message=cust_tpl.message,
            payload=meta,
            commit=False,
        )
        if merchant_owner_user_id and merchant_owner_user_id != customer_user_id:
            merch_tpl = render_payment_notification(
                payment_reference=payment_reference,
                amount=amount,
                currency=currency,
                status=status,
                recipient_role="merchant",
            )
            self.send_notification(
                user_id=merchant_owner_user_id,
                merchant_id=merchant_id,
                category=merch_tpl.category,
                title=merch_tpl.title,
                message=merch_tpl.message,
                payload=meta,
                commit=False,
            )

    def notify_refund_status(
        self,
        *,
        customer_user_id: str,
        merchant_owner_user_id: str | None,
        merchant_id: str,
        refund_reference: str,
        payment_reference: str,
        amount: Decimal,
        currency: str,
        status: str,
    ) -> None:
        """Notify customer and merchant of refund progression."""
        tpl = render_refund_notification(
            refund_reference=refund_reference,
            payment_reference=payment_reference,
            amount=amount,
            currency=currency,
            status=status,
        )
        meta = {
            "refund_reference": refund_reference,
            "payment_reference": payment_reference,
            "status": status,
        }
        self.send_notification(
            user_id=customer_user_id,
            merchant_id=merchant_id,
            category=tpl.category,
            title=tpl.title,
            message=tpl.message,
            payload=meta,
            commit=False,
        )
        if merchant_owner_user_id and merchant_owner_user_id != customer_user_id:
            self.send_notification(
                user_id=merchant_owner_user_id,
                merchant_id=merchant_id,
                category=tpl.category,
                title=tpl.title,
                message=tpl.message,
                payload=meta,
                commit=False,
            )

    def notify_settlement_status(
        self,
        *,
        merchant_owner_user_id: str,
        merchant_id: str,
        settlement_reference: str,
        net_payout_amount: Decimal,
        currency: str,
        status: str,
        failure_reason: str | None = None,
    ) -> None:
        """Notify merchant owner when a settlement payout succeeds or fails."""
        tpl = render_settlement_notification(
            settlement_reference=settlement_reference,
            net_payout_amount=net_payout_amount,
            currency=currency,
            status=status,
            failure_reason=failure_reason,
        )
        self.send_notification(
            user_id=merchant_owner_user_id,
            merchant_id=merchant_id,
            category=tpl.category,
            title=tpl.title,
            message=tpl.message,
            payload={"settlement_reference": settlement_reference, "status": status},
            commit=False,
        )

    def notify_fraud_alert(
        self,
        *,
        recipient_user_id: str,
        merchant_id: str | None,
        alert_reference: str,
        risk_score: int,
        risk_level: str,
    ) -> None:
        """Notify recipient about a high-risk fraud alert."""
        tpl = render_fraud_notification(
            alert_reference=alert_reference,
            risk_score=risk_score,
            risk_level=risk_level,
        )
        self.send_notification(
            user_id=recipient_user_id,
            merchant_id=merchant_id,
            category=tpl.category,
            title=tpl.title,
            message=tpl.message,
            payload={"alert_reference": alert_reference, "risk_score": risk_score},
            commit=False,
        )

    def list_user_notifications(
        self,
        *,
        user_id: str,
        offset: int = 0,
        limit: int = 20,
        status: NotificationStatus | None = None,
        category: str | None = None,
    ) -> tuple[list[NotificationResponse], int]:
        """List notifications belonging to ``user_id``."""
        rows, total = self.notifications.list_for_user(
            user_id=user_id,
            offset=offset,
            limit=limit,
            status=status,
            category=category,
        )
        return [NotificationResponse.from_orm_model(r) for r in rows], total

    def get_unread_count(self, user_id: str) -> NotificationUnreadCountResponse:
        """Return unread badge count for ``user_id``."""
        return NotificationUnreadCountResponse(
            unread_count=self.notifications.count_unread(user_id)
        )

    def mark_read(
        self,
        notification_id: str,
        *,
        actor_user_id: str,
        commit: bool = True,
    ) -> NotificationResponse:
        """Mark a single notification as read after checking ownership."""
        entry = self.notifications.get_or_404(notification_id, resource_name="Notification")
        if entry.user_id != actor_user_id:
            raise AuthorizationError("Cannot modify another user's notification.")
        if entry.status == NotificationStatus.UNREAD.value:
            entry.status = NotificationStatus.READ.value
            entry.read_at = datetime.now(UTC)
            self.notifications.save(entry)
        if commit:
            self.session.commit()
        return NotificationResponse.from_orm_model(entry)

    def mark_all_read(
        self,
        *,
        actor_user_id: str,
        commit: bool = True,
    ) -> NotificationBulkReadResponse:
        """Mark all unread notifications for ``actor_user_id`` as read."""
        updated = self.notifications.mark_all_read(actor_user_id)
        if commit:
            self.session.commit()
        return NotificationBulkReadResponse(updated_count=updated)

    def archive_notification(
        self,
        notification_id: str,
        *,
        actor_user_id: str,
        commit: bool = True,
    ) -> NotificationResponse:
        """Archive a user notification after checking ownership."""
        entry = self.notifications.get_or_404(notification_id, resource_name="Notification")
        if entry.user_id != actor_user_id:
            raise AuthorizationError("Cannot archive another user's notification.")
        entry.status = NotificationStatus.ARCHIVED.value
        if entry.read_at is None:
            entry.read_at = datetime.now(UTC)
        self.notifications.save(entry)
        if commit:
            self.session.commit()
        return NotificationResponse.from_orm_model(entry)
