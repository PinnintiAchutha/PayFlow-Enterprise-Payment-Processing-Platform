"""Unit tests covering middleware security, rate limiting, logging, caching, and jobs."""

import json
import logging
import sys
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.cache import (
    CacheManager,
    InMemoryTTLCache,
    RedisCacheAdapter,
    get_cache_manager,
    reset_cache_manager,
)
from app.core.config import Settings
from app.core.constants import Environment
from app.core.diagnostics import SystemDiagnosticsRunner
from app.core.logging import (
    ContextFilter,
    JsonLogFormatter,
    clear_request_context,
    redact_sensitive_data,
    set_request_context,
)
from app.core.seeder import EnterpriseSeeder
from app.middleware.rate_limit import RateLimitMiddleware, SlidingWindowRateLimiter
from app.middleware.request_context import RequestContextMiddleware
from app.middleware.security_headers import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    CSRFProtectionMiddleware,
    SecurityHeadersMiddleware,
)
from app.services.job_runner import (
    BackgroundJobRunner,
    JobStatus,
    get_job_runner,
    run_audit_retention_sweep,
    run_reconciliation_sweep,
    run_settlement_sweep,
)


def _test_settings(**overrides: object) -> Settings:
    base = dict(
        environment=Environment.TESTING,
        database_url="sqlite:///:memory:",
        secret_key="unit-test-secret-key-min-thirty-two-bytes-ok",
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=3,
        auth_rate_limit_per_minute=2,
        cache_enabled=True,
        cache_default_ttl_seconds=30,
    )
    base.update(overrides)
    return Settings(**base)


def test_sliding_window_rate_limiter_and_middleware_exemptions() -> None:
    """Verify sliding window eviction, auth quota vs general quota, and exemptions."""
    limiter = SlidingWindowRateLimiter(window_seconds=60)
    ok1, rem1 = limiter.allow("client:1", limit=2, now=100.0)
    ok2, rem2 = limiter.allow("client:1", limit=2, now=110.0)
    ok3, rem3 = limiter.allow("client:1", limit=2, now=120.0)
    ok4, rem4 = limiter.allow("client:1", limit=2, now=161.0)
    assert (ok1, rem1) == (True, 1)
    assert (ok2, rem2) == (True, 0)
    assert (ok3, rem3) == (False, 0)
    assert (ok4, rem4) == (True, 0)
    assert limiter.allow("client:1", limit=2, now=222.0) == (True, 1)

    app = FastAPI()
    cfg = _test_settings()
    app.add_middleware(RateLimitMiddleware, settings=cfg)

    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"ok": "yes"}

    @app.get("/api/v1/items")
    def _items() -> dict[str, str]:
        return {"items": "ok"}

    @app.post("/api/v1/auth/login")
    def _login() -> dict[str, str]:
        return {"token": "ok"}

    tc = TestClient(app)
    for _ in range(5):
        assert tc.get("/health").status_code == 200

    # Auth bucket limit = 2
    assert tc.post("/api/v1/auth/login").status_code == 200
    assert tc.post("/api/v1/auth/login").status_code == 200
    limited = tc.post("/api/v1/auth/login")
    assert limited.status_code == 429
    assert limited.json()["error"]["error_code"] == "RATE_LIMIT_EXCEEDED"
    assert limited.headers["X-RateLimit-Remaining"] == "0"
    assert limited.headers["Retry-After"] == "60"

    # Separate API scope limit = 3
    for idx in range(3):
        r = tc.get("/api/v1/items")
        assert r.status_code == 200
        assert r.headers["X-RateLimit-Remaining"] == str(2 - idx)
    assert tc.get("/api/v1/items").status_code == 429


def test_security_headers_csrf_and_request_context_middlewares() -> None:
    """Verify HTTP security headers, double-submit CSRF enforcement, and correlation IDs."""
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(CSRFProtectionMiddleware)

    @app.get("/api/v1/ping")
    def _ping() -> JSONResponse:
        return JSONResponse({"ok": True})

    @app.post("/api/v1/mutate")
    def _mutate() -> JSONResponse:
        return JSONResponse({"mutated": True})

    tc = TestClient(app)
    ping_res = tc.get("/api/v1/ping", headers={"X-Request-ID": "req_custom_123"})
    assert ping_res.status_code == 200
    assert ping_res.headers["X-Request-ID"] == "req_custom_123"
    assert "X-Process-Time-Ms" in ping_res.headers
    assert ping_res.headers["X-Content-Type-Options"] == "nosniff"
    assert ping_res.headers["X-Frame-Options"] == "DENY"
    assert ping_res.headers["Cache-Control"] == "no-store"

    # Cookie + missing header -> 403 CSRF failure
    tc.cookies.set(CSRF_COOKIE_NAME, "csrf_secret_abc")
    bad_csrf = tc.post("/api/v1/mutate")
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["error"]["error_code"] == "CSRF_VALIDATION_FAILED"

    # Mismatched CSRF header -> 403
    mismatch = tc.post("/api/v1/mutate", headers={CSRF_HEADER_NAME: "wrong_value"})
    assert mismatch.status_code == 403

    # Matching CSRF header -> 200
    valid = tc.post("/api/v1/mutate", headers={CSRF_HEADER_NAME: "csrf_secret_abc"})
    assert valid.status_code == 200

    # Bearer header exempts CSRF cookie requirement cleanly
    bearer_ok = tc.post("/api/v1/mutate", headers={"Authorization": "Bearer jwt_tok_123"})
    assert bearer_ok.status_code == 200


def test_structured_logging_redaction_and_json_formatter() -> None:
    """Confirm nested secret keys and Bearer tokens are redacted in JSON log output."""
    sample = {
        "user": "alice",
        "password": "my-secret-password",
        "nested": [{"api_key": "pk_live_123", "cvv": "999", "note": "safe"}],
        "header": "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
    }
    redacted = redact_sensitive_data(sample)
    assert redacted["password"] == "***REDACTED***"
    assert redacted["nested"][0]["api_key"] == "***REDACTED***"
    assert redacted["nested"][0]["cvv"] == "***REDACTED***"
    assert redacted["nested"][0]["note"] == "safe"
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted["header"]
    assert "***REDACTED***" in redacted["header"]

    set_request_context(request_id="req_test_77", user_id="usr_test_88")
    try:
        record = logging.LogRecord(
            name="payflow.audit",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Auth header Bearer secret.jwt.token",
            args=(),
            exc_info=None,
        )
        record.extra_data = {"secret_key": "top_secret", "amount": "50.00"}
        assert ContextFilter().filter(record) is True
        formatted = json.loads(JsonLogFormatter().format(record))
        assert formatted["request_id"] == "req_test_77"
        assert formatted["user_id"] == "usr_test_88"
        assert "secret.jwt.token" not in formatted["message"]
        assert formatted["context"]["secret_key"] == "***REDACTED***"
        assert formatted["context"]["amount"] == "50.00"
    finally:
        clear_request_context()


def test_ttl_cache_manager_redis_adapter_and_disabled_mode(monkeypatch: object) -> None:
    """Verify LRU eviction, TTL expiration, CacheManager metrics, and RedisCacheAdapter."""
    lru = InMemoryTTLCache(max_entries=2)
    lru.set("k1", '{"v": 1}', ttl_seconds=60)
    lru.set("k2", '{"v": 2}', ttl_seconds=60)
    assert lru.get("k1") == '{"v": 1}'  # k1 becomes MRU
    lru.set("k3", '{"v": 3}', ttl_seconds=60)  # evicts k2
    assert lru.get("k2") is None
    assert lru.evictions >= 1
    assert lru.delete("k1") is True
    assert lru.delete("missing") is False
    assert lru.delete_prefix("k") == 1
    assert lru.size() == 0

    mgr = CacheManager(settings=_test_settings(), backend=InMemoryTTLCache(max_entries=16))
    calls = 0

    def loader() -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"count": 42}

    assert mgr.get_or_compute("stats:daily", loader) == {"count": 42}
    assert mgr.get_or_compute("stats:daily", loader) == {"count": 42}
    assert calls == 1
    snap = mgr.stats()
    assert snap.hits == 1 and snap.misses == 1 and snap.writes == 1
    assert snap.hit_rate_percent == 50.0
    assert mgr.invalidate_prefix("stats:") == 1

    disabled_mgr = CacheManager(settings=_test_settings(cache_enabled=False))
    disabled_mgr.set_json("disabled:k", {"a": 1})
    assert disabled_mgr.get_json("disabled:k") is None

    reset_cache_manager()
    singleton = get_cache_manager(_test_settings())
    assert singleton is get_cache_manager()
    reset_cache_manager()

    # Fake Redis client via monkeypatch so no Redis server is needed
    backing: dict[str, str] = {}

    class _FakeRedis:
        def get(self, k: str) -> str | None:
            return backing.get(k)

        def setex(self, k: str, _ttl: int, v: str) -> None:
            backing[k] = v

        def delete(self, *ks: str) -> int:
            removed = 0
            for k in ks:
                if k in backing:
                    del backing[k]
                    removed += 1
            return removed

        def scan_iter(self, *, match: str, count: int = 200) -> list[str]:
            prefix = match[:-1] if match.endswith("*") else match
            return [k for k in list(backing.keys()) if k.startswith(prefix)]

    fake_redis_mod = SimpleNamespace(
        Redis=SimpleNamespace(from_url=lambda *_a, **_kw: _FakeRedis())
    )
    monkeypatch.setitem(sys.modules, "redis", fake_redis_mod)  # type: ignore[attr-defined]
    adapter = RedisCacheAdapter("redis://localhost:6379/0", prefix="pf:")
    adapter.set("alpha", "one", ttl_seconds=10)
    adapter.set("alpha_two", "two", ttl_seconds=10)
    assert adapter.get("alpha") == "one"
    assert adapter.size() == 2
    assert adapter.delete_prefix("alpha_") == 1
    assert adapter.delete("alpha") is True
    adapter.clear()
    assert adapter.size() == 0


def test_background_job_runner_diagnostics_and_sweeps(
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Exercise BackgroundJobRunner retry/failure history, sweeps, and deep diagnostics."""
    runner = BackgroundJobRunner(max_history=3)
    attempt_counter = 0

    def flaky() -> dict[str, str]:
        nonlocal attempt_counter
        attempt_counter += 1
        if attempt_counter == 1:
            raise RuntimeError("transient lock")
        return {"status": "ok"}

    ok_rec = runner.run_job("flaky_sweep", flaky, max_retries=2)
    assert ok_rec.status == JobStatus.COMPLETED
    assert ok_rec.attempts == 2

    def _always_boom() -> dict[str, str]:
        raise ValueError("boom")

    fail_rec = runner.run_job("always_fail", _always_boom, max_retries=2)
    assert fail_rec.status == JobStatus.FAILED
    assert fail_rec.attempts == 2
    assert "boom" in (fail_rec.error_message or "")

    # Exceed max_history=3
    runner.run_job("ok1", lambda: {"i": 1})
    runner.run_job("ok2", lambda: {"i": 2})
    history = runner.list_history(limit=10)
    assert len(history) == 3
    assert history[0].job_name == "ok2"
    assert get_job_runner() is not None

    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    from app.simulation.workload import SyntheticWorkloadGenerator

    SyntheticWorkloadGenerator(db_session, seed=99).generate(
        merchant_count=1,
        customer_count=1,
        payments_per_customer=1,
    )
    stl_res = run_settlement_sweep(db_session, execute_immediately=False)
    assert "merchants_scanned" in stl_res
    rec_res = run_reconciliation_sweep(db_session, lookback_hours=48)
    assert rec_res["batch_reference"].startswith("rcn_")
    purged = run_audit_retention_sweep(db_session)
    assert purged["purged_entries"] >= 0

    diag = SystemDiagnosticsRunner(db_session, settings=test_settings).run_all()
    assert diag.overall_healthy is True
    assert len(diag.components) == 5
