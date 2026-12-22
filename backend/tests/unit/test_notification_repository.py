"""Unit tests for NotificationRepository and notification schemas."""

from sqlalchemy.orm import Session

from app.core.constants import NotificationChannel, NotificationStatus
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.finance_compliance import Notification
from app.repositories.notifications import NotificationRepository
from app.schemas.notifications import NotificationResponse
from app.security.passwords import hash_password


def test_notification_repository_queries_and_mark_all_read(db_session: Session) -> None:
    suffix = generate_reference("nt")
    user_a = User(
        email=f"nt_a_{suffix}@example.com",
        username=f"nt_a_{suffix}",
        password_hash=hash_password("NotifyPass!2026"),
        full_name="User A",
        is_active=True,
        is_verified=True,
    )
    user_b = User(
        email=f"nt_b_{suffix}@example.com",
        username=f"nt_b_{suffix}",
        password_hash=hash_password("NotifyPass!2026"),
        full_name="User B",
        is_active=True,
        is_verified=True,
    )
    db_session.add_all([user_a, user_b])
    db_session.flush()

    repo = NotificationRepository(db_session)
    n1 = repo.create(
        Notification(
            user_id=user_a.id,
            channel=NotificationChannel.IN_APP.value,
            category="payment",
            title="Payment Captured",
            message="Payment of $100.00 completed.",
            payload_json='{"reference": "pay_123"}',
            status=NotificationStatus.UNREAD.value,
        )
    )
    repo.create(
        Notification(
            user_id=user_a.id,
            channel=NotificationChannel.IN_APP.value,
            category="refund",
            title="Refund Requested",
            message="Refund requested.",
            status=NotificationStatus.UNREAD.value,
        )
    )
    repo.create(
        Notification(
            user_id=user_b.id,
            channel=NotificationChannel.IN_APP.value,
            category="payment",
            title="Other User Notification",
            message="Only for user B.",
            status=NotificationStatus.UNREAD.value,
        )
    )

    assert repo.count_unread(user_a.id) == 2
    assert repo.count_unread(user_b.id) == 1

    items, total = repo.list_for_user(user_id=user_a.id, category="payment")
    assert total == 1
    parsed = NotificationResponse.from_orm_model(items[0])
    assert parsed.payload == {"reference": "pay_123"}

    updated = repo.mark_all_read(user_a.id)
    assert updated == 2
    assert repo.count_unread(user_a.id) == 0
    assert repo.count_unread(user_b.id) == 1
    db_session.refresh(n1)
    assert n1.status == NotificationStatus.READ.value
