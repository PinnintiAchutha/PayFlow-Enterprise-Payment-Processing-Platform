"""Unit tests for NotificationChannelRouter quiet hours, opt-outs & digest batching."""

from datetime import UTC, datetime, time

import pytest

from app.core.constants import NotificationChannel
from app.core.exceptions import ValidationError
from app.notifications.channel_router import (
    AlertPriority,
    ChannelPreference,
    NotificationChannelRouter,
    RoutingEnvelope,
)


def test_notification_router_quiet_hours_digest_and_critical_bypass() -> None:
    """Verify quiet-hour overnight spans, digest deferral, channel fallback & critical bypass."""
    router = NotificationChannelRouter()
    router.set_preference(
        ChannelPreference(
            owner_id="usr_pref_1",
            muted_channels={NotificationChannel.EMAIL_SIM},
            muted_categories={"marketing_promo"},
            digest_mode_enabled=True,
            quiet_start_utc=time(22, 0),
            quiet_end_utc=time(6, 0),
        )
    )

    # 1. Muted category -> suppressed during daytime
    t_day = datetime(2026, 11, 15, 14, 0, tzinfo=UTC)
    d_mute = router.route(
        RoutingEnvelope(
            recipient_id="usr_pref_1",
            category="marketing_promo",
            priority=AlertPriority.LOW,
            preferred_channel=NotificationChannel.IN_APP,
            title="New Feature",
            body="Check out analytics",
        ),
        now=t_day,
    )
    assert d_mute.action == "suppressed"

    # 2. Low priority email during day -> muted email falls back to IN_APP & queues in digest
    d_digest = router.route(
        RoutingEnvelope(
            recipient_id="usr_pref_1",
            category="settlement_report",
            priority=AlertPriority.LOW,
            preferred_channel=NotificationChannel.EMAIL_SIM,
            title="Daily Settlement",
            body="Batch #12 settled.",
            locale="de-DE",
        ),
        now=t_day,
    )
    assert d_digest.action == "defer_digest"
    assert d_digest.resolved_channel == NotificationChannel.IN_APP
    assert d_digest.rendered_title == "[DE] Daily Settlement"
    assert len(router.flush_digest_for_recipient("usr_pref_1")) == 1
    assert router.flush_digest_for_recipient("usr_pref_1") == []

    # 3. Normal priority at 23:30 UTC -> inside overnight quiet hours -> defer_quiet_hours
    t_night = datetime(2026, 11, 15, 23, 30, tzinfo=UTC)
    d_quiet = router.route(
        RoutingEnvelope(
            recipient_id="usr_pref_1",
            category="payment_receipt",
            priority=AlertPriority.NORMAL,
            preferred_channel=NotificationChannel.WEBHOOK_SIM,
            title="Payment Captured",
            body="$50.00 captured",
        ),
        now=t_night,
    )
    assert d_quiet.action == "defer_quiet_hours"
    assert len(router.drain_quiet_buffer("usr_pref_1")) == 1

    # 4. Critical alert at 23:30 UTC bypasses quiet hours immediately
    d_crit = router.route(
        RoutingEnvelope(
            recipient_id="usr_pref_1",
            category="fraud_alert",
            priority=AlertPriority.CRITICAL,
            preferred_channel=NotificationChannel.WEBHOOK_SIM,
            title="Account Compromised",
            body="Unusual velocity detected",
        ),
        now=t_night,
    )
    assert d_crit.action == "send_now"
    assert d_crit.resolved_channel == NotificationChannel.WEBHOOK_SIM

    with pytest.raises(ValidationError):
        router.route(
            RoutingEnvelope(
                recipient_id="usr_pref_1",
                category="test",
                priority=AlertPriority.NORMAL,
                preferred_channel=NotificationChannel.IN_APP,
                title="",
                body="msg",
            )
        )
