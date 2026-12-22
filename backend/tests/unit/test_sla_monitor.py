"""Unit tests for Fraud Investigation SLA monitoring, load balancing, and deduplication."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.constants import FraudAlertStatus, RiskLevel
from app.fraud.sla_monitor import FraudSLAMonitor, SLABreachLevel, TrackedAlert


def test_sla_breach_tiers_warning_thresholds_and_resolved_exemptions() -> None:
    """Evaluate ON_TRACK, WARNING (>=75%), BREACHED, and resolved SLA exemptions."""
    monitor = FraudSLAMonitor()
    now = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)

    crit_breached = TrackedAlert(
        alert_reference="frd_crit_1",
        risk_level=RiskLevel.CRITICAL,
        status=FraudAlertStatus.OPEN,
        merchant_id="mrc_1",
        assigned_analyst_id=None,
        fingerprint="fp_velocity_mrc1",
        created_at=now - timedelta(minutes=25),  # SLA=15m -> breached
    )
    high_warning = TrackedAlert(
        alert_reference="frd_high_1",
        risk_level=RiskLevel.HIGH,
        status=FraudAlertStatus.INVESTIGATING,
        merchant_id="mrc_1",
        assigned_analyst_id="analyst_a",
        fingerprint="fp_velocity_mrc1",
        created_at=now - timedelta(minutes=48),  # SLA=60m, 75%=45m -> warning
    )
    med_ok = TrackedAlert(
        alert_reference="frd_med_1",
        risk_level=RiskLevel.MEDIUM,
        status=FraudAlertStatus.OPEN,
        merchant_id="mrc_2",
        assigned_analyst_id=None,
        fingerprint="fp_geo_mrc2",
        created_at=now - timedelta(minutes=30),  # SLA=240m -> on_track
    )
    resolved_old = TrackedAlert(
        alert_reference="frd_old_1",
        risk_level=RiskLevel.CRITICAL,
        status=FraudAlertStatus.CONFIRMED_FRAUD,
        merchant_id="mrc_1",
        assigned_analyst_id="analyst_b",
        fingerprint="fp_velocity_mrc1",
        created_at=now - timedelta(hours=10),
    )

    r_crit = monitor.evaluate_alert(crit_breached, as_of=now)
    assert r_crit.breach_level == SLABreachLevel.BREACHED
    assert r_crit.escalate_to_tier2 is True
    assert r_crit.remaining_minutes == -10

    r_warn = monitor.evaluate_alert(high_warning, as_of=now)
    assert r_warn.breach_level == SLABreachLevel.WARNING
    assert r_warn.escalate_to_tier2 is False

    r_ok = monitor.evaluate_alert(med_ok, as_of=now)
    assert r_ok.breach_level == SLABreachLevel.ON_TRACK

    assert monitor.evaluate_alert(resolved_old, as_of=now).breach_level == SLABreachLevel.ON_TRACK

    report = monitor.generate_sla_report(
        [crit_breached, high_warning, med_ok, resolved_old],
        as_of=now,
    )
    assert report.total_active_alerts == 3
    assert report.breached_count == 1
    assert report.warning_count == 1
    assert report.on_track_count == 1
    assert report.deduplicated_clusters == 1
    assert report.sla_compliance_percent == Decimal("66.67")
    assert [e.alert_reference for e in report.escalations] == ["frd_crit_1"]


def test_analyst_workload_balancing_and_empty_analyst_guard() -> None:
    """Assign unassigned alerts least-loaded-first with CRITICAL prioritized first."""
    monitor = FraudSLAMonitor()
    now = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)

    alerts = [
        TrackedAlert(
            "frd_existing_1",
            RiskLevel.HIGH,
            FraudAlertStatus.INVESTIGATING,
            "mrc_1",
            "analyst_a",
            "fp_1",
            now - timedelta(minutes=20),
        ),
        TrackedAlert(
            "frd_existing_2",
            RiskLevel.MEDIUM,
            FraudAlertStatus.INVESTIGATING,
            "mrc_1",
            "analyst_a",
            "fp_2",
            now - timedelta(minutes=15),
        ),
        TrackedAlert(
            "frd_unassigned_low",
            RiskLevel.LOW,
            FraudAlertStatus.OPEN,
            "mrc_2",
            None,
            "fp_3",
            now - timedelta(minutes=10),
        ),
        TrackedAlert(
            "frd_unassigned_crit",
            RiskLevel.CRITICAL,
            FraudAlertStatus.OPEN,
            "mrc_3",
            None,
            "fp_4",
            now - timedelta(minutes=5),
        ),
    ]

    assert monitor.balance_unassigned_alerts(alerts, active_analysts=[]) == []

    assignments = monitor.balance_unassigned_alerts(
        alerts,
        active_analysts=["analyst_a", "analyst_b"],
    )
    assert len(assignments) == 2
    # CRITICAL routed first to least-loaded analyst_b (0 open alerts)
    assert assignments[0].alert_reference == "frd_unassigned_crit"
    assert assignments[0].recommended_analyst_id == "analyst_b"
    assert assignments[0].current_open_count == 0
    # LOW routed second to analyst_b (1 open alert < analyst_a's 2)
    assert assignments[1].alert_reference == "frd_unassigned_low"
    assert assignments[1].recommended_analyst_id == "analyst_b"
