"""Unit tests for AdvisoryLockRegistry, optimistic retries, and IdempotencyJanitor."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.concurrency import (
    AdvisoryLockRegistry,
    IdempotencyJanitor,
    execute_with_optimistic_retry,
)
from app.core.exceptions import ConflictError
from app.models.payments_wallets import IdempotencyRecord


def test_advisory_lock_mutual_exclusion_and_retry_convergence() -> None:
    registry = AdvisoryLockRegistry()
    shared_counter = 0

    def increment_safely() -> None:
        nonlocal shared_counter
        with registry.acquire("wallet:w_101", timeout_seconds=1.0):
            current = shared_counter
            shared_counter = current + 1

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(increment_safely) for _ in range(20)]
        for f in futures:
            f.result()
    assert shared_counter == 20

    # Contention timeout test
    with registry.acquire("wallet:busy"):
        with pytest.raises(ConflictError):
            with registry.acquire("wallet:busy", timeout_seconds=0.02):
                pass

    # Optimistic retry succeeds on 3rd attempt
    attempts = 0

    def flaky_update() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConflictError("Version mismatch")
        return "committed"

    result = execute_with_optimistic_retry(flaky_update, max_attempts=3, backoff_seconds=0.0)
    assert result == "committed"


def test_idempotency_janitor_purges_only_expired(db_session: Session) -> None:
    now = datetime.now(UTC)
    db_session.add(
        IdempotencyRecord(
            actor_id="actor_1",
            endpoint="/api/v1/payments",
            idempotency_key="idem_expired",
            request_hash="a" * 64,
            response_status_code=201,
            response_body_json="{}",
            expires_at=now - timedelta(hours=2),
        )
    )
    db_session.add(
        IdempotencyRecord(
            actor_id="actor_1",
            endpoint="/api/v1/payments",
            idempotency_key="idem_active",
            request_hash="b" * 64,
            response_status_code=201,
            response_body_json="{}",
            expires_at=now + timedelta(hours=12),
        )
    )
    db_session.flush()

    janitor = IdempotencyJanitor(db_session)
    assert janitor.count_expired(as_of=now) == 1
    purged = janitor.purge_expired(as_of=now)
    assert purged == 1
    assert janitor.count_expired(as_of=now) == 0
    assert db_session.query(IdempotencyRecord).count() == 1
