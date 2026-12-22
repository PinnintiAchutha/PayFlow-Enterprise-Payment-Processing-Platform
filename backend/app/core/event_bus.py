"""In-process domain event bus and transactional outbox with subscriber error isolation."""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from app.core.identifiers import generate_reference
from app.core.logging import get_logger

logger = get_logger(__name__)


class OutboxStatus(StrEnum):
    """Delivery status for queued transactional outbox events."""

    PENDING = "pending"
    DISPATCHED = "dispatched"
    PARTIAL_FAILURE = "partial_failure"


@dataclass(frozen=True, slots=True)
class DomainEvent:
    """Typed immutable business domain event emitted by PayFlow services."""

    event_reference: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    payload: dict[str, Any]
    correlation_id: str | None = None
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class OutboxRecord:
    """Outbox envelope storing delivery attempts and isolated listener errors."""

    event: DomainEvent
    status: OutboxStatus = OutboxStatus.PENDING
    attempts: int = 0
    delivered_handlers: list[str] = field(default_factory=list)
    failed_handlers: dict[str, str] = field(default_factory=dict)
    dispatched_at: datetime | None = None


EventHandler = Callable[[DomainEvent], None]


class DomainEventBus:
    """Thread-safe publish/subscribe domain event dispatcher backed by an outbox queue."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[tuple[str, EventHandler]]] = {}
        self._outbox: dict[str, OutboxRecord] = {}

    def subscribe(
        self,
        event_pattern: str,
        handler: EventHandler,
        *,
        handler_name: str | None = None,
    ) -> str:
        """Register a named listener for exact event names, wildcards, or ``*``."""
        name = handler_name or getattr(handler, "__name__", "anonymous_handler")
        with self._lock:
            self._subscribers.setdefault(event_pattern, []).append((name, handler))
        return name

    def publish(
        self,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: dict[str, Any],
        correlation_id: str | None = None,
        dispatch_immediately: bool = False,
    ) -> OutboxRecord:
        """Enqueue a DomainEvent into the outbox and optionally dispatch synchronously."""
        evt = DomainEvent(
            event_reference=generate_reference("evt"),
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload=dict(payload),
            correlation_id=correlation_id,
        )
        rec = OutboxRecord(event=evt)
        with self._lock:
            self._outbox[evt.event_reference] = rec

        if dispatch_immediately:
            self.dispatch_event(evt.event_reference)
        return rec

    def _matching_handlers(self, event_type: str) -> list[tuple[str, EventHandler]]:
        prefix = f"{event_type.split('.', 1)[0]}.*"
        matched: list[tuple[str, EventHandler]] = []
        with self._lock:
            for pattern in (event_type, prefix, "*"):
                matched.extend(self._subscribers.get(pattern, []))
        return matched

    def dispatch_event(self, event_reference: str) -> OutboxRecord:
        """Deliver an outbox event isolating subscriber failures cleanly."""
        with self._lock:
            rec = self._outbox[event_reference]
        handlers = self._matching_handlers(rec.event.event_type)

        rec.attempts += 1
        rec.failed_handlers.clear()
        for name, fn in handlers:
            if name in rec.delivered_handlers:
                continue
            try:
                fn(rec.event)
                rec.delivered_handlers.append(name)
            except Exception as exc:  # noqa: BLE001 - isolate subscriber exceptions cleanly
                logger.warning(
                    "Event subscriber '%s' failed for %s: %s",
                    name,
                    event_reference,
                    exc,
                )
                rec.failed_handlers[name] = str(exc)

        if rec.failed_handlers:
            rec.status = OutboxStatus.PARTIAL_FAILURE
        else:
            rec.status = OutboxStatus.DISPATCHED
            rec.dispatched_at = datetime.now(UTC)
        return rec

    def drain_pending(self) -> list[OutboxRecord]:
        """Dispatch all PENDING and PARTIAL_FAILURE outbox events."""
        with self._lock:
            refs = [
                ref
                for ref, rec in self._outbox.items()
                if rec.status in {OutboxStatus.PENDING, OutboxStatus.PARTIAL_FAILURE}
            ]
        return [self.dispatch_event(ref) for ref in refs]

    def get_outbox_stats(self) -> dict[str, int]:
        """Return counts of queued, dispatched, and partial-failure outbox entries."""
        with self._lock:
            records = list(self._outbox.values())
        return {
            "total": len(records),
            "pending": sum(1 for r in records if r.status == OutboxStatus.PENDING),
            "dispatched": sum(1 for r in records if r.status == OutboxStatus.DISPATCHED),
            "partial_failure": sum(
                1 for r in records if r.status == OutboxStatus.PARTIAL_FAILURE
            ),
        }
