"""Fraud investigation SLA monitor, analyst workload balancer, and deduplication tracker."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import FraudAlertStatus, RiskLevel


class SLABreachLevel(StrEnum):
    """Escalation tier for overdue fraud investigation alerts."""

    ON_TRACK = "on_track"
    WARNING = "warning"
    BREACHED = "breached"


@dataclass(frozen=True, slots=True)
class TrackedAlert:
    """Normalized fraud alert snapshot monitored against response SLA targets."""

    alert_reference: str
    risk_level: RiskLevel
    status: FraudAlertStatus
    merchant_id: str | None
    assigned_analyst_id: str | None
    fingerprint: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class SLAEvaluationResult:
    """SLA evaluation and recommended escalation for a single alert."""

    alert_reference: str
    risk_level: RiskLevel
    breach_level: SLABreachLevel
    elapsed_minutes: int
    target_minutes: int
    remaining_minutes: int
    escalate_to_tier2: bool


@dataclass(frozen=True, slots=True)
class AnalystAssignmentRecommendation:
    """Balanced routing assignment for an unassigned fraud alert."""

    alert_reference: str
    recommended_analyst_id: str
    current_open_count: int


@dataclass(frozen=True, slots=True)
class SLAMonitorReport:
    """Summary metrics across active fraud investigation SLAs and alert deduplication."""

    evaluated_at: datetime
    total_active_alerts: int
    on_track_count: int
    warning_count: int
    breached_count: int
    deduplicated_clusters: int
    sla_compliance_percent: Decimal
    escalations: list[SLAEvaluationResult] = field(default_factory=list)


class FraudSLAMonitor:
    """Computes severity-based SLA compliance, analyst load balancing, and deduplication."""

    DEFAULT_SLA_MINUTES: dict[RiskLevel, int] = {
        RiskLevel.CRITICAL: 15,
        RiskLevel.HIGH: 60,
        RiskLevel.MEDIUM: 240,
        RiskLevel.LOW: 1440,
    }

    TERMINAL_OR_RESOLVED = frozenset(
        {
            FraudAlertStatus.CONFIRMED_FRAUD,
            FraudAlertStatus.FALSE_POSITIVE,
            FraudAlertStatus.RESOLVED,
        }
    )

    def __init__(
        self,
        *,
        sla_minutes_by_level: dict[RiskLevel, int] | None = None,
        warning_ratio: Decimal = Decimal("0.75"),
    ) -> None:
        self.sla_minutes = dict(sla_minutes_by_level or self.DEFAULT_SLA_MINUTES)
        self.warning_ratio = warning_ratio

    def evaluate_alert(
        self,
        alert: TrackedAlert,
        *,
        as_of: datetime | None = None,
    ) -> SLAEvaluationResult:
        """Compute SLA remaining minutes and breach tier for an active fraud alert."""
        now = as_of or datetime.now(UTC)
        created = alert.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)

        elapsed_min = max(0, int((now - created).total_seconds() // 60))
        target_min = self.sla_minutes.get(alert.risk_level, 240)
        remaining_min = target_min - elapsed_min
        warning_cutoff = int(Decimal(target_min) * self.warning_ratio)

        if alert.status in self.TERMINAL_OR_RESOLVED:
            breach = SLABreachLevel.ON_TRACK
        elif elapsed_min > target_min:
            breach = SLABreachLevel.BREACHED
        elif elapsed_min >= warning_cutoff:
            breach = SLABreachLevel.WARNING
        else:
            breach = SLABreachLevel.ON_TRACK

        return SLAEvaluationResult(
            alert_reference=alert.alert_reference,
            risk_level=alert.risk_level,
            breach_level=breach,
            elapsed_minutes=elapsed_min,
            target_minutes=target_min,
            remaining_minutes=remaining_min,
            escalate_to_tier2=(breach == SLABreachLevel.BREACHED),
        )

    def deduplicate_alerts(
        self,
        alerts: list[TrackedAlert],
        *,
        window_minutes: int = 30,
    ) -> dict[str, list[TrackedAlert]]:
        """Group active alerts sharing a fingerprint within ``window_minutes`` into clusters."""
        sorted_alerts = sorted(alerts, key=lambda a: a.created_at)
        clusters: dict[str, list[TrackedAlert]] = {}
        last_seen: dict[str, datetime] = {}

        for alert in sorted_alerts:
            if alert.status in self.TERMINAL_OR_RESOLVED:
                continue
            prev_ts = last_seen.get(alert.fingerprint)
            if prev_ts is not None and (alert.created_at - prev_ts) <= timedelta(
                minutes=window_minutes
            ):
                clusters.setdefault(alert.fingerprint, []).append(alert)
            else:
                clusters[alert.fingerprint] = [alert]
            last_seen[alert.fingerprint] = alert.created_at

        return {fp: items for fp, items in clusters.items() if len(items) > 1}

    def balance_unassigned_alerts(
        self,
        alerts: list[TrackedAlert],
        *,
        active_analysts: list[str],
    ) -> list[AnalystAssignmentRecommendation]:
        """Assign unassigned alerts least-loaded-first prioritizing CRITICAL/HIGH risk."""
        if not active_analysts:
            return []

        load: dict[str, int] = {analyst_id: 0 for analyst_id in active_analysts}
        for alert in alerts:
            if (
                alert.status not in self.TERMINAL_OR_RESOLVED
                and alert.assigned_analyst_id in load
            ):
                load[alert.assigned_analyst_id] += 1

        severity_rank = {
            RiskLevel.CRITICAL: 0,
            RiskLevel.HIGH: 1,
            RiskLevel.MEDIUM: 2,
            RiskLevel.LOW: 3,
        }
        unassigned = [
            a
            for a in alerts
            if a.status not in self.TERMINAL_OR_RESOLVED and a.assigned_analyst_id is None
        ]
        unassigned.sort(key=lambda a: (severity_rank[a.risk_level], a.created_at))

        recommendations: list[AnalystAssignmentRecommendation] = []
        for alert in unassigned:
            chosen = min(active_analysts, key=lambda aid: (load[aid], aid))
            recommendations.append(
                AnalystAssignmentRecommendation(
                    alert_reference=alert.alert_reference,
                    recommended_analyst_id=chosen,
                    current_open_count=load[chosen],
                )
            )
            load[chosen] += 1
        return recommendations

    def generate_sla_report(
        self,
        alerts: list[TrackedAlert],
        *,
        as_of: datetime | None = None,
    ) -> SLAMonitorReport:
        """Produce consolidated SLA compliance percentage and breach list."""
        now = as_of or datetime.now(UTC)
        active = [a for a in alerts if a.status not in self.TERMINAL_OR_RESOLVED]
        results = [self.evaluate_alert(a, as_of=now) for a in active]

        on_track = sum(1 for r in results if r.breach_level == SLABreachLevel.ON_TRACK)
        warning = sum(1 for r in results if r.breach_level == SLABreachLevel.WARNING)
        breached = sum(1 for r in results if r.breach_level == SLABreachLevel.BREACHED)
        clusters = self.deduplicate_alerts(active)

        compliance = (
            (Decimal(on_track + warning) / Decimal(len(results)) * Decimal("100")).quantize(
                Decimal("0.01")
            )
            if results
            else Decimal("100.00")
        )
        return SLAMonitorReport(
            evaluated_at=now,
            total_active_alerts=len(active),
            on_track_count=on_track,
            warning_count=warning,
            breached_count=breached,
            deduplicated_clusters=len(clusters),
            sla_compliance_percent=compliance,
            escalations=[r for r in results if r.escalate_to_tier2],
        )
