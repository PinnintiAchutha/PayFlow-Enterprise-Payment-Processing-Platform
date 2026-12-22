"""Unit tests for DomainEventBus, wildcard routing, outbox drain, and error isolation."""

from app.core.event_bus import DomainEvent, DomainEventBus, OutboxStatus


def test_event_bus_wildcard_routing_outbox_drain_and_fault_isolation() -> None:
    """Verify exact/prefix/global handlers, failure isolation, and partial-retry convergence."""
    bus = DomainEventBus()
    seen_audit: list[str] = []
    seen_payments: list[str] = []
    flaky_calls = 0

    def audit_listener(evt: DomainEvent) -> None:
        seen_audit.append(f"{evt.event_type}:{evt.aggregate_id}")

    def payment_listener(evt: DomainEvent) -> None:
        seen_payments.append(evt.event_reference)

    def flaky_webhook_listener(_evt: DomainEvent) -> None:
        nonlocal flaky_calls
        flaky_calls += 1
        if flaky_calls == 1:
            raise RuntimeError("Transient downstream socket reset")

    bus.subscribe("*", audit_listener, handler_name="audit_sink")
    bus.subscribe("payment.*", payment_listener, handler_name="payment_metrics")
    bus.subscribe("payment.captured", flaky_webhook_listener, handler_name="flaky_webhook")

    # Immediate dispatch fails flaky_webhook while still executing audit_sink and payment_metrics
    rec = bus.publish(
        event_type="payment.captured",
        aggregate_type="payment",
        aggregate_id="pay_evt_01",
        payload={"amount": "125.00"},
        correlation_id="req_abc",
        dispatch_immediately=True,
    )
    assert rec.status == OutboxStatus.PARTIAL_FAILURE
    assert seen_audit == ["payment.captured:pay_evt_01"]
    assert len(seen_payments) == 1
    assert "flaky_webhook" in rec.failed_handlers

    # Queued deferred event + retry drain recovers flaky handler without re-invoking succeeded ones
    bus.publish(
        event_type="refund.completed",
        aggregate_type="refund",
        aggregate_id="ref_evt_02",
        payload={"amount": "25.00"},
        dispatch_immediately=False,
    )
    stats_before = bus.get_outbox_stats()
    assert stats_before["pending"] == 1
    assert stats_before["partial_failure"] == 1

    drained = bus.drain_pending()
    assert len(drained) == 2
    assert rec.status == OutboxStatus.DISPATCHED
    assert len(seen_audit) == 2
    assert len(seen_payments) == 1  # Already-delivered payment_metrics was not duplicated

    stats_after = bus.get_outbox_stats()
    assert stats_after == {"total": 2, "pending": 0, "dispatched": 2, "partial_failure": 0}
