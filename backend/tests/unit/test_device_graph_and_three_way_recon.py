"""Unit tests for DeviceGraphAnalyzer ring detection & ThreeWayReconciliationEngine."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.fraud.device_graph import DeviceGraphAnalyzer, TelemetrySignal
from app.reconciliation.three_way_matcher import (
    ThreeWayReconciliationEngine,
    ThreeWayRecordInput,
    ThreeWayStatus,
)


def test_device_graph_uncovers_collusion_ring_and_card_testing_probes() -> None:
    """Detect linked multi-account ring sharing devices and rapid micro-probe attacks."""
    analyzer = DeviceGraphAnalyzer(ring_min_linked_users=3, card_testing_probe_threshold=5)
    t0 = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)

    # Normal benign isolated user
    analyzer.ingest_signal(
        TelemetrySignal(
            "u_benign", "dev_clean_1", "10.1.0.0/24", "4242", Decimal("120.00"), True, t0
        )
    )

    # Connected 3-user collusion ring with 5 declined micro-probes
    ring_events = [
        TelemetrySignal(
            "u_ring_1", "dev_shared_x", "198.51.100.0/24", "1111", Decimal("1.00"), False, t0
        ),
        TelemetrySignal(
            "u_ring_2",
            "dev_shared_x",
            "198.51.100.0/24",
            "2222",
            Decimal("1.50"),
            False,
            t0 + timedelta(minutes=1),
        ),
        TelemetrySignal(
            "u_ring_2",
            "dev_bridge",
            "203.0.113.0/24",
            "3333",
            Decimal("2.00"),
            False,
            t0 + timedelta(minutes=2),
        ),
        TelemetrySignal(
            "u_ring_3",
            "dev_bridge",
            "192.0.2.0/24",
            "4444",
            Decimal("2.50"),
            False,
            t0 + timedelta(minutes=3),
        ),
        TelemetrySignal(
            "u_ring_3",
            "dev_bridge",
            "192.0.2.0/24",
            "5555",
            Decimal("1.00"),
            False,
            t0 + timedelta(minutes=4),
        ),
    ]
    for sig in ring_events:
        analyzer.ingest_signal(sig)

    findings = analyzer.detect_collusion_rings(
        window_hours=24, as_of=t0 + timedelta(minutes=10)
    )
    assert len(findings) == 1
    ring = findings[0]
    assert ring.linked_user_ids == ["u_ring_1", "u_ring_2", "u_ring_3"]
    assert ring.card_testing_suspected is True
    assert ring.ring_risk_score == 100


def test_three_way_reconciliation_tie_out_statuses_and_variances() -> None:
    """Verify matched, gateway_variance, bank_shortfall, unfunded, and missing states."""
    engine = ThreeWayReconciliationEngine(tolerance=Decimal("0.01"))
    report = engine.reconcile(
        [
            ThreeWayRecordInput(
                "stl_1", Currency.USD, Decimal("500.00"), Decimal("500.00"), Decimal("500.00")
            ),
            ThreeWayRecordInput(
                "stl_2", Currency.USD, Decimal("300.00"), Decimal("295.00"), Decimal("295.00")
            ),
            ThreeWayRecordInput(
                "stl_3", Currency.USD, Decimal("200.00"), Decimal("200.00"), Decimal("185.00")
            ),
            ThreeWayRecordInput(
                "stl_4", Currency.USD, Decimal("100.00"), Decimal("100.00"), None
            ),
            ThreeWayRecordInput("stl_5", Currency.USD, Decimal("50.00"), None, None),
        ],
        currency=Currency.USD,
    )
    assert report.total_checked == 5
    assert report.reconciled_count == 1
    assert report.exception_count == 4
    assert [f.status for f in report.findings] == [
        ThreeWayStatus.FULLY_RECONCILED,
        ThreeWayStatus.GATEWAY_VARIANCE,
        ThreeWayStatus.BANK_DEPOSIT_SHORTFALL,
        ThreeWayStatus.UNFUNDED_IN_BANK,
        ThreeWayStatus.MISSING_IN_GATEWAY,
    ]
    assert report.net_unexplained_bank_variance == Decimal("-170.00")

    with pytest.raises(ValidationError):
        engine.reconcile([])
