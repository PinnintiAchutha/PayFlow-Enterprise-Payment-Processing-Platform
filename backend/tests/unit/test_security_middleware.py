"""Unit tests for rate limiting, security headers, CSRF validation, and API telemetry."""

from collections.abc import Generator

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Environment
from app.core.database import get_db
from app.main import create_app
from app.models.finance_compliance import APIUsageLog


def test_security_headers_and_rate_limiter_enforced(db_session: Session) -> None:
    """Rate limiter blocks bursts with 429 and security headers are set on every response."""
    cfg = Settings(
        environment=Environment.TESTING,
        database_url="sqlite:///:memory:",
        secret_key="test-secret-key-for-payflow-suite-min-32-chars",
        rate_limit_enabled=True,
        auth_rate_limit_per_minute=2,
        rate_limit_requests_per_minute=10,
        log_format="text",
    )
    app = create_app(settings=cfg)

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[type(cfg)] = lambda: cfg

    with TestClient(app) as c:
        r1 = c.post("/api/v1/auth/login", json={"email_or_username": "x", "password": "bad"})
        assert r1.headers["X-Content-Type-Options"] == "nosniff"
        assert r1.headers["X-Frame-Options"] == "DENY"
        assert r1.headers["Cache-Control"] == "no-store"
        assert r1.headers["X-RateLimit-Limit"] == "2"

        r2 = c.post("/api/v1/auth/login", json={"email_or_username": "x", "password": "bad"})
        assert r2.headers["X-RateLimit-Remaining"] == "0"

        r3 = c.post("/api/v1/auth/login", json={"email_or_username": "x", "password": "bad"})
        assert r3.status_code == 429
        assert r3.json()["error"]["error_code"] == "RATE_LIMIT_EXCEEDED"

    # APIUsageTelemetryMiddleware recorded all 2 handled requests before 429 short-circuit
    assert db_session.query(APIUsageLog).count() >= 2


def test_csrf_protection_enforced_when_cookie_present(client: TestClient) -> None:
    """Mutating request with CSRF cookie without matching X-CSRF-Token returns 403."""
    client.cookies.set("payflow_csrf_token", "expected-token-123")
    res_bad = client.post(
        "/api/v1/auth/login",
        json={"email_or_username": "x", "password": "bad"},
    )
    assert res_bad.status_code == 403
    assert res_bad.json()["error"]["error_code"] == "CSRF_VALIDATION_FAILED"

    res_ok = client.post(
        "/api/v1/auth/login",
        json={"email_or_username": "x", "password": "bad"},
        headers={"X-CSRF-Token": "expected-token-123"},
    )
    assert res_ok.status_code != 403
