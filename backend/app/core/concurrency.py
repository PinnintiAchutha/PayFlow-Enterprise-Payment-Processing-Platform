"""Cooperative advisory locking, optimistic-lock retry execution, and idempotency cleanup."""

import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.models.payments_wallets import IdempotencyRecord


class AdvisoryLockRegistry:
    """Thread-safe keyed mutual-exclusion lock manager preventing concurrent mutations."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def _get_lock(self, resource_key: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(resource_key)
            if lock is None:
                lock = threading.Lock()
                self._locks[resource_key] = lock
            return lock

    @contextmanager
    def acquire(
        self,
        resource_key: str,
        *,
        timeout_seconds: float = 2.0,
    ) -> Generator[None, None, None]:
        """Acquire keyed mutex lock raising ConflictError on timeout contention."""
        lock = self._get_lock(resource_key)
        acquired = lock.acquire(timeout=timeout_seconds)
        if not acquired:
            raise ConflictError(
                f"Resource '{resource_key}' is currently locked by another operation.",
                details={"resource_key": resource_key},
            )
        try:
            yield
        finally:
            lock.release()


def execute_with_optimistic_retry[T](
    operation: Callable[[], T],
    *,
    max_attempts: int = 3,
    backoff_seconds: float = 0.01,
) -> T:
    """Retry an operation when transient optimistic-lock ``ConflictError`` occurs."""
    last_exc: ConflictError | None = None
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            return operation()
        except ConflictError as exc:
            last_exc = exc
            if attempt >= max_attempts:
                break
            if backoff_seconds > 0:
                time.sleep(backoff_seconds * attempt)
    assert last_exc is not None
    raise last_exc


class IdempotencyJanitor:
    """Compacts expired IdempotencyRecord rows to prevent unbounded cache table growth."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def count_expired(self, *, as_of: datetime | None = None) -> int:
        """Count expired idempotency records."""
        cutoff = as_of or datetime.now(UTC)
        stmt = (
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(IdempotencyRecord.expires_at < cutoff)
        )
        return int(self.session.execute(stmt).scalar_one())

    def purge_expired(self, *, as_of: datetime | None = None) -> int:
        """Delete expired idempotency rows safely using fetch session synchronization."""
        cutoff = as_of or datetime.now(UTC)
        stmt = (
            delete(IdempotencyRecord)
            .where(IdempotencyRecord.expires_at < cutoff)
            .execution_options(synchronize_session="fetch")
        )
        res = self.session.execute(stmt)
        self.session.flush()
        return int(res.rowcount or 0)
