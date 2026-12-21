"""Sliding multi-window behavioral velocity and merchant-spread tracker."""

import threading
from collections import defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class VelocityEvent:
    """Compact telemetry observation recorded for velocity tracking."""

    timestamp_epoch: float
    amount: Decimal
    merchant_id: str
    currency: str
    succeeded: bool


@dataclass(frozen=True, slots=True)
class VelocitySnapshot:
    """Real-time behavioral burst and fan-out snapshot for a customer."""

    count_1m: int
    count_5m: int
    count_1h: int
    failed_5m: int
    distinct_merchants_1h: int
    volume_1h: Decimal
    fanout_alert: bool


class MultiWindowVelocityTracker:
    """Thread-safe in-memory tracker across 1m, 5m, and 1h transaction windows."""

    def __init__(
        self,
        *,
        max_distinct_merchants_1h: int = 4,
        retention_seconds: float = 3600.0,
    ) -> None:
        self.max_distinct_merchants_1h = max_distinct_merchants_1h
        self.retention_seconds = retention_seconds
        self._events: dict[str, deque[VelocityEvent]] = defaultdict(deque)
        self._lock = threading.Lock()

    def record(
        self,
        *,
        actor_key: str,
        amount: Decimal,
        merchant_id: str,
        currency: str,
        succeeded: bool,
        timestamp_epoch: float,
    ) -> VelocitySnapshot:
        """Append event, evict stale entries, and return current multi-window snapshot."""
        with self._lock:
            dq = self._events[actor_key]
            dq.append(
                VelocityEvent(
                    timestamp_epoch=timestamp_epoch,
                    amount=amount,
                    merchant_id=merchant_id,
                    currency=currency,
                    succeeded=succeeded,
                )
            )
            self._prune(dq, timestamp_epoch)
            return self._compute_snapshot(dq, timestamp_epoch)

    def inspect(self, actor_key: str, *, now_epoch: float) -> VelocitySnapshot:
        """Compute current snapshot without adding a new event."""
        with self._lock:
            dq = self._events[actor_key]
            self._prune(dq, now_epoch)
            return self._compute_snapshot(dq, now_epoch)

    def _prune(self, dq: deque[VelocityEvent], now_epoch: float) -> None:
        cutoff = now_epoch - self.retention_seconds
        while dq and dq[0].timestamp_epoch < cutoff:
            dq.popleft()

    def _compute_snapshot(self, dq: deque[VelocityEvent], now_epoch: float) -> VelocitySnapshot:
        c1m = 0
        c5m = 0
        c1h = 0
        f5m = 0
        vol1h = Decimal("0.00")
        merchants_1h: set[str] = set()

        for evt in dq:
            age = now_epoch - evt.timestamp_epoch
            if age <= 3600.0:
                c1h += 1
                vol1h += evt.amount
                merchants_1h.add(evt.merchant_id)
            if age <= 300.0:
                c5m += 1
                if not evt.succeeded:
                    f5m += 1
            if age <= 60.0:
                c1m += 1

        return VelocitySnapshot(
            count_1m=c1m,
            count_5m=c5m,
            count_1h=c1h,
            failed_5m=f5m,
            distinct_merchants_1h=len(merchants_1h),
            volume_1h=vol1h,
            fanout_alert=len(merchants_1h) >= self.max_distinct_merchants_1h,
        )
