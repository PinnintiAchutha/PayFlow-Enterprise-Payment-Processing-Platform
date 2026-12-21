"""Unit tests for CacheManager TTL/LRU behavior and BackgroundJobRunner sweeps."""

import time
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.cache import CacheManager, InMemoryTTLCache
from app.core.config import Settings
from app.core.constants import (
    Environment,
    MerchantStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import Transaction
from app.models.users_merchants import Merchant
from app.security.passwords import hash_password
from app.services.job_runner import BackgroundJobRunner, JobStatus, run_settlement_sweep


def test_in_memory_ttl_cache_lru_prefix_and_metrics() -> None:
    cfg = Settings(
        environment=Environment.TESTING,
        database_url="sqlite:///:memory:",
        secret_key="test-secret-key-for-payflow-suite-min-32-chars",
        cache_enabled=True,
        cache_default_ttl_seconds=5,
    )
    backend = InMemoryTTLCache(max_entries=2)
    cache = CacheManager(settings=cfg, backend=backend)

    calls = 0

    def loader() -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"count": 42}

    first = cache.get_or_compute("dash:admin:v1", loader)
    second = cache.get_or_compute("dash:admin:v1", loader)
    assert first == {"count": 42}
    assert second == {"count": 42}
    assert calls == 1

    # Filling beyond max_entries=2 triggers LRU eviction
    cache.set_json("dash:merch:1", {"v": 1})
    cache.set_json("reports:daily:1", {"v": 2})
    stats = cache.stats()
    assert stats.evictions >= 1
    assert stats.hits == 1

    removed = cache.invalidate_prefix("dash:")
    assert removed == 1

    # Short TTL expiration test
    backend.set("expiring_key", '{"ok":true}', ttl_seconds=1)
    assert backend.get("expiring_key") == '{"ok":true}'
    time.sleep(1.05)
    assert backend.get("expiring_key") is None


def test_background_job_runner_retries_and_settlement_sweep(db_session: Session) -> None:
    runner = BackgroundJobRunner()
    attempts = 0

    def flaky_job() -> dict[str, str]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("Transient error")
        return {"recovered": "yes"}

    rec = runner.run_job("flaky_sweep", flaky_job, max_retries=2)
    assert rec.status == JobStatus.COMPLETED
    assert rec.attempts == 2
    assert rec.result == {"recovered": "yes"}

    always_fail = runner.run_job(
        "dead_job",
        lambda: (_ for _ in ()).throw(ValueError("Fatal")),
        max_retries=1,
    )
    assert always_fail.status == JobStatus.FAILED
    assert "Fatal" in (always_fail.error_message or "")

    # Verify run_settlement_sweep schedules verified merchant transactions
    suffix = generate_reference("jb")
    owner = User(
        email=f"jb_{suffix}@example.com",
        username=f"jb_{suffix}",
        password_hash=hash_password("JobPass!2026"),
        full_name="Job Owner",
        is_active=True,
        is_verified=True,
    )
    db_session.add(owner)
    db_session.flush()
    merchant = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Sweep Store",
        legal_name="Sweep Store LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="sweep@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.flush()
    db_session.add(
        Transaction(
            transaction_reference=generate_reference("txn"),
            merchant_id=merchant.id,
            customer_user_id=owner.id,
            transaction_type=TransactionType.PAYMENT.value,
            status=TransactionStatus.COMPLETED.value,
            amount=Decimal("100.00"),
            fee_amount=Decimal("2.80"),
            net_amount=Decimal("97.20"),
            currency="USD",
            settled=False,
        )
    )
    db_session.flush()

    sweep_rec = runner.run_job(
        "settlement_sweep",
        lambda: run_settlement_sweep(db_session, execute_immediately=True),
    )
    assert sweep_rec.status == JobStatus.COMPLETED
    assert sweep_rec.result["batches_created"] == 1
    assert len(runner.list_history()) == 3
