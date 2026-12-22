"""Unit tests for NotificationService dispatching, templates, and ownership checks."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import NotificationStatus
from app.core.exceptions import AuthorizationError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.notifications.service import NotificationService
from app.security.passwords import hash_password


def _make_user(db: Session, prefix: str) -> User:
    suffix = generate_reference(prefix)
    user = User(
        email=f"{suffix}@example.com",
        username=suffix,
        password_hash=hash_password("NotifySvc!2026"),
        full_name="Test User",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    db.flush()
    return user


def test_notification_service_dispatch_and_lifecycle(db_session: Session) -> None:
    customer = _make_user(db_session, "nc")
    merchant_owner = _make_user(db_session, "nm")
    svc = NotificationService(db_session)

    svc.notify_payment_status(
        customer_user_id=customer.id,
        merchant_owner_user_id=merchant_owner.id,
        merchant_id="mrc_dummy_1",
        payment_reference="pay_001",
        amount=Decimal("250.00"),
        currency="USD",
        status="captured",
    )
    svc.notify_settlement_status(
        merchant_owner_user_id=merchant_owner.id,
        merchant_id="mrc_dummy_1",
        settlement_reference="stl_001",
        net_payout_amount=Decimal("243.45"),
        currency="USD",
        status="settled",
    )

    assert svc.get_unread_count(customer.id).unread_count == 1
    assert svc.get_unread_count(merchant_owner.id).unread_count == 2

    cust_rows, _ = svc.list_user_notifications(user_id=customer.id)
    assert cust_rows[0].title == "Payment Confirmed"

    # Cross-user protection
    with pytest.raises(AuthorizationError):
        svc.mark_read(cust_rows[0].id, actor_user_id=merchant_owner.id, commit=False)

    marked = svc.mark_read(cust_rows[0].id, actor_user_id=customer.id, commit=False)
    assert marked.status == NotificationStatus.READ
    assert svc.get_unread_count(customer.id).unread_count == 0

    archived = svc.archive_notification(cust_rows[0].id, actor_user_id=customer.id, commit=False)
    assert archived.status == NotificationStatus.ARCHIVED

    bulk = svc.mark_all_read(actor_user_id=merchant_owner.id, commit=False)
    assert bulk.updated_count == 2
