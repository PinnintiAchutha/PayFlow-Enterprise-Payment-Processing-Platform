"""Performance, pagination consistency, caching, and rate-limiter recovery tests."""

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.cache import CacheManager, InMemoryTTLCache
from app.core.config import Settings
from app.core.constants import Currency, Environment, MerchantStatus, UserRole
from app.core.pagination import CursorPaginator
from app.core.seeder import EnterpriseSeeder
from app.middleware.rate_limit import SlidingWindowRateLimiter
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.service import PaymentService
from app.schemas.auth import RegisterRequest
from app.schemas.payments import PaymentInitiateRequest
from app.services.auth_service import AuthService
from app.simulation.benchmarks import BenchmarkSuite


def test_offset_and_cursor_pagination_completeness_at_scale(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Walk 65 created payments across paginated API responses with zero skips or duplicates."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="perf_admin@example.com",
            username="perf_admin",
            password="AdminPass!2026",
            full_name="Perf Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    cust = db_session.query(User).filter(User.username == "alice_buyer").first()
    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert cust is not None and merch is not None

    pay_svc = PaymentService(db_session, settings=test_settings)
    created_ids: list[str] = []
    for idx in range(65):
        pay, _ = pay_svc.initiate_payment(
            customer_user_id=cust.id,
            payload=PaymentInitiateRequest(
                merchant_id=merch.id,
                amount=Decimal(f"{10 + (idx % 15)}.00"),
                currency=Currency.USD,
                description=f"Scale batch #{idx:02d}",
            ),
            idempotency_key=f"perf-pay-{idx:03d}",
        )
        created_ids.append(pay.id)

    admin_hdr = {"Authorization": f"Bearer {admin_tok.access_token}"}
    observed_ids: list[str] = []
    page_num = 1
    started = time.perf_counter()
    while True:
        res = client.get(
            f"/api/v1/payments?page={page_num}&page_size=20",
            headers=admin_hdr,
        )
        assert res.status_code == 200
        body = res.json()
        observed_ids.extend(item["id"] for item in body["items"])
        if not body["meta"]["has_next"]:
            assert body["meta"]["total_items"] == 65
            assert body["meta"]["total_pages"] == 4
            break
        page_num += 1

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    assert len(observed_ids) == 65
    assert set(observed_ids) == set(created_ids)
    assert elapsed_ms < 5000.0

    # Keyset CursorPaginator traversal over 65 items (limit=17) yields exact full partition
    paginator = CursorPaginator("perf-cursor-secret-0123456789")
    base_dt = datetime(2026, 1, 1, tzinfo=UTC)
    records = [
        {"id": f"item_{i:02d}", "created_at": base_dt + timedelta(seconds=i)}
        for i in range(65)
    ]
    walked_ids: list[str] = []
    offset = 0
    while offset < len(records):
        window = records[offset : offset + 18]  # limit + 1 lookahead
        page = paginator.build_page(window, limit=17)
        walked_ids.extend(r["id"] for r in page.items)
        if not page.has_more:
            assert page.next_cursor is None
            break
        decoded = paginator.decode(page.next_cursor or "")
        assert decoded.record_id == page.items[-1]["id"]
        offset += 17

    assert len(walked_ids) == 65
    assert set(walked_ids) == {r["id"] for r in records}


def test_lru_cache_eviction_hit_ratio_rate_limiter_and_benchmarks(
    test_settings: Settings,
) -> None:
    """Verify TTL cache LRU bounds, monotonic rate-limit recovery, and CPU throughput."""
    backend = InMemoryTTLCache(max_entries=5)
    cache_cfg = Settings(
        environment=Environment.TESTING,
        database_url=test_settings.database_url,
        secret_key=test_settings.secret_key,
        cache_enabled=True,
    )
    cache = CacheManager(settings=cache_cfg, backend=backend)

    # Insert 8 items into max_entries=5 cache -> oldest 3 evicted cleanly
    for idx in range(8):
        cache.set_json(f"k:{idx}", {"idx": idx}, ttl_seconds=30)

    assert backend.size() == 5
    assert cache.get_json("k:0") is None
    assert cache.get_json("k:7") == {"idx": 7}

    # Repeated cache reads improve hit ratio
    for _ in range(10):
        assert cache.get_json("k:6") == {"idx": 6}
    stats = cache.stats()
    assert stats.hits >= 11
    assert stats.hit_rate_percent >= 80.0

    cleared = cache.invalidate_prefix("k:")
    assert cleared == 5

    # Sliding-window rate limiter enforces quota and recovers cleanly after 60s
    limiter = SlidingWindowRateLimiter(window_seconds=60)
    t0 = 1000.0
    for offset in (0.0, 1.0, 2.0):
        allowed, _ = limiter.allow("client:1.2.3.4", limit=3, now=t0 + offset)
        assert allowed is True

    blocked, rem = limiter.allow("client:1.2.3.4", limit=3, now=t0 + 5.0)
    assert blocked is False
    assert rem == 0

    recovered, rem_after = limiter.allow("client:1.2.3.4", limit=3, now=t0 + 61.0)
    assert recovered is True
    assert rem_after >= 1

    # Standard CPU benchmark throughput assertions
    metrics = BenchmarkSuite.run_standard_suite(iterations=150)
    assert len(metrics) == 3
    for metric in metrics:
        assert metric.iterations == 150
        assert metric.ops_per_second > 1000.0
        assert metric.p95_ms < 50.0
