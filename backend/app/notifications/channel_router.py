"""Multi-channel notification router with quiet hours, preference opt-outs, and digests."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from enum import StrEnum

from app.core.constants import NotificationChannel
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference


class AlertPriority(StrEnum):
    """Urgency tier controlling whether quiet-hours or digest batching apply."""

    LOW = "low"
    NORMAL = "normal"
    CRITICAL = "critical"


@dataclass
class ChannelPreference:
    """User or merchant channel opt-in settings and local UTC quiet window."""

    owner_id: str
    muted_channels: set[NotificationChannel] = field(default_factory=set)
    muted_categories: set[str] = field(default_factory=set)
    digest_mode_enabled: bool = False
    quiet_start_utc: time | None = None
    quiet_end_utc: time | None = None


@dataclass(frozen=True, slots=True)
class RoutingEnvelope:
    """Notification dispatch request submitted to NotificationChannelRouter."""

    recipient_id: str
    category: str
    priority: AlertPriority
    preferred_channel: NotificationChannel
    title: str
    body: str
    locale: str = "en-US"


@dataclass(frozen=True, slots=True)
class DispatchDecision:
    """Auditable routing resolution indicating immediate delivery, queuing, or suppression."""

    decision_reference: str
    action: str  # send_now, defer_digest, defer_quiet_hours, suppressed
    resolved_channel: NotificationChannel | None
    rendered_title: str
    reason: str
    decided_at: datetime


class NotificationChannelRouter:
    """Routes outbound notifications across in-app, webhook, and email channels cleanly."""

    LOCALIZED_PREFIX: dict[str, str] = {
        "en-US": "",
        "en-GB": "",
        "de-DE": "[DE] ",
        "fr-FR": "[FR] ",
        "ja-JP": "[JP] ",
    }

    def __init__(self) -> None:
        self._preferences: dict[str, ChannelPreference] = {}
        self._digest_buffer: dict[str, list[RoutingEnvelope]] = {}
        self._quiet_buffer: dict[str, list[RoutingEnvelope]] = {}

    def set_preference(self, pref: ChannelPreference) -> None:
        """Persist or overwrite routing preferences for a user or merchant."""
        self._preferences[pref.owner_id] = pref

    def get_preference(self, owner_id: str) -> ChannelPreference:
        """Fetch existing preferences or default opt-in configuration."""
        return self._preferences.get(owner_id, ChannelPreference(owner_id=owner_id))

    @staticmethod
    def _is_within_quiet_hours(now_time: time, start: time, end: time) -> bool:
        if start <= end:
            return start <= now_time < end
        return now_time >= start or now_time < end

    def route(
        self,
        envelope: RoutingEnvelope,
        *,
        now: datetime | None = None,
    ) -> DispatchDecision:
        """Determine channel routing honoring opt-outs, quiet hours & critical bypass."""
        if not envelope.title.strip() or not envelope.body.strip():
            raise ValidationError("Notification title and body cannot be empty.")

        ts = now or datetime.now(UTC)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)

        pref = self.get_preference(envelope.recipient_id)
        prefix = self.LOCALIZED_PREFIX.get(envelope.locale, "")
        title = f"{prefix}{envelope.title.strip()}"

        # Critical security/fraud alerts bypass non-critical suppression and quiet hours
        if envelope.priority == AlertPriority.CRITICAL:
            channel = (
                envelope.preferred_channel
                if envelope.preferred_channel not in pref.muted_channels
                else NotificationChannel.IN_APP
            )
            return DispatchDecision(
                decision_reference=generate_reference("ndc"),
                action="send_now",
                resolved_channel=channel,
                rendered_title=title,
                reason="Critical priority bypassed quiet hours and digest batching.",
                decided_at=ts,
            )

        if envelope.category in pref.muted_categories:
            return DispatchDecision(
                decision_reference=generate_reference("ndc"),
                action="suppressed",
                resolved_channel=None,
                rendered_title=title,
                reason=f"Category '{envelope.category}' muted by recipient preference.",
                decided_at=ts,
            )

        if envelope.preferred_channel in pref.muted_channels:
            fallback = NotificationChannel.IN_APP
            if fallback in pref.muted_channels:
                return DispatchDecision(
                    decision_reference=generate_reference("ndc"),
                    action="suppressed",
                    resolved_channel=None,
                    rendered_title=title,
                    reason="Preferred and fallback channels are both muted.",
                    decided_at=ts,
                )
            resolved_channel = fallback
        else:
            resolved_channel = envelope.preferred_channel

        if (
            pref.quiet_start_utc is not None
            and pref.quiet_end_utc is not None
            and self._is_within_quiet_hours(
                ts.timetz().replace(tzinfo=None),
                pref.quiet_start_utc,
                pref.quiet_end_utc,
            )
        ):
            self._quiet_buffer.setdefault(envelope.recipient_id, []).append(envelope)
            return DispatchDecision(
                decision_reference=generate_reference("ndc"),
                action="defer_quiet_hours",
                resolved_channel=resolved_channel,
                rendered_title=title,
                reason="Recipient currently inside configured UTC quiet-hours window.",
                decided_at=ts,
            )

        if pref.digest_mode_enabled and envelope.priority == AlertPriority.LOW:
            self._digest_buffer.setdefault(envelope.recipient_id, []).append(envelope)
            return DispatchDecision(
                decision_reference=generate_reference("ndc"),
                action="defer_digest",
                resolved_channel=resolved_channel,
                rendered_title=title,
                reason="Queued into daily low-priority digest buffer.",
                decided_at=ts,
            )

        return DispatchDecision(
            decision_reference=generate_reference("ndc"),
            action="send_now",
            resolved_channel=resolved_channel,
            rendered_title=title,
            reason="Immediate dispatch permitted.",
            decided_at=ts,
        )

    def flush_digest_for_recipient(self, recipient_id: str) -> list[RoutingEnvelope]:
        """Drain and return buffered digest items ready for consolidated delivery."""
        return self._digest_buffer.pop(recipient_id, [])

    def drain_quiet_buffer(self, recipient_id: str) -> list[RoutingEnvelope]:
        """Drain items deferred during quiet hours once morning window opens."""
        return self._quiet_buffer.pop(recipient_id, [])
