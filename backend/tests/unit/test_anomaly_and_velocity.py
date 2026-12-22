"""Unit tests for SpendingAnomalyDetector and MultiWindowVelocityTracker."""

from decimal import Decimal

from app.fraud.anomaly_detector import SpendingAnomalyDetector
from app.fraud.velocity_tracker import MultiWindowVelocityTracker


def test_spending_anomaly_detector_identifies_statistical_spikes() -> None:
    detector = SpendingAnomalyDetector(min_samples=5)
    baseline = detector.build_baseline(
        [
            Decimal("45.00"),
            Decimal("50.00"),
            Decimal("52.00"),
            Decimal("48.00"),
            Decimal("55.00"),
            Decimal("49.00"),
        ]
    )
    assert baseline.sample_size == 6

    normal = detector.evaluate(candidate_amount=Decimal("54.00"), baseline=baseline)
    assert normal.is_anomalous is False
    assert normal.risk_contribution == 0

    spike = detector.evaluate(candidate_amount=Decimal("850.00"), baseline=baseline)
    assert spike.is_anomalous is True
    assert spike.z_score >= Decimal("5.0")
    assert spike.risk_contribution == 35

    # Insufficient sample baseline safely returns non-anomalous
    tiny = detector.build_baseline([Decimal("20.00")])
    assert (
        detector.evaluate(candidate_amount=Decimal("500.00"), baseline=tiny).is_anomalous
        is False
    )


def test_multi_window_velocity_tracker_fanout_and_eviction() -> None:
    tracker = MultiWindowVelocityTracker(max_distinct_merchants_1h=3)
    base_ts = 1_700_000_000.0

    tracker.record(
        actor_key="user_1",
        amount=Decimal("25.00"),
        merchant_id="m1",
        currency="USD",
        succeeded=False,
        timestamp_epoch=base_ts,
    )
    tracker.record(
        actor_key="user_1",
        amount=Decimal("25.00"),
        merchant_id="m2",
        currency="USD",
        succeeded=False,
        timestamp_epoch=base_ts + 20,
    )
    snap = tracker.record(
        actor_key="user_1",
        amount=Decimal("25.00"),
        merchant_id="m3",
        currency="USD",
        succeeded=True,
        timestamp_epoch=base_ts + 40,
    )
    assert snap.count_1m == 3
    assert snap.failed_5m == 2
    assert snap.distinct_merchants_1h == 3
    assert snap.fanout_alert is True
    assert snap.volume_1h == Decimal("75.00")

    # Advancing 2 hours prunes stale events
    later = tracker.inspect("user_1", now_epoch=base_ts + 7200.0)
    assert later.count_1h == 0
    assert later.fanout_alert is False
