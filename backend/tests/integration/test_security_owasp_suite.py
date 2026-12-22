"""Comprehensive OWASP security integration suite covering Auth/JWT, CSRF, SQLi, CSV, Rate Limit."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import jwt as pyjwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Currency, MerchantStatus, PaymentMethod, UserRole
from app.core.database import get_db
from app.core.seeder import EnterpriseSeeder
from app.main import create_app
from app.middleware.security_headers import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.service import PaymentService
from app.schemas.auth import RegisterRequest
from app.schemas.payments import PaymentInitiateRequest
from app.services.auth_service import AuthService


def test_security_headers_and_csrf_double_submit_guard(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify hardening headers on API responses and CSRF cookie protection on mutations."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()

    health_res = client.get("/api/v1/health")
    assert health_res.status_code == 200
    assert health_res.headers["X-Content-Type-Options"] == "nosniff"
    assert health_res.headers["X-Frame-Options"] == "DENY"
    assert health_res.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "geolocation=()" in health_res.headers["Permissions-Policy"]
    assert health_res.headers["Cache-Control"] == "no-store"

    # Cookie-bearing POST without Authorization and without X-CSRF-Token must fail with 403
    no_hdr = client.post(
        "/api/v1/auth/logout",
        cookies={CSRF_COOKIE_NAME: "valid-csrf-token-123"},
        json={},
    )
    assert no_hdr.status_code == 403
    assert no_hdr.json()["error"]["error_code"] == "CSRF_VALIDATION_FAILED"

    # Mismatched CSRF header must also fail with 403
    bad_hdr = client.post(
        "/api/v1/auth/logout",
        cookies={CSRF_COOKIE_NAME: "valid-csrf-token-123"},
        headers={CSRF_HEADER_NAME: "wrong-token"},
        json={},
    )
    assert bad_hdr.status_code == 403

    # Matching CSRF header passes middleware cleanly (reaches auth dependency -> 401/422)
    matching_hdr = client.post(
        "/api/v1/auth/logout",
        cookies={CSRF_COOKIE_NAME: "valid-csrf-token-123"},
        headers={CSRF_HEADER_NAME: "valid-csrf-token-123"},
        json={},
    )
    assert matching_hdr.status_code != 403


def test_jwt_tampering_alg_none_expired_and_token_type_confusion(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Reject unsigned alg=none, wrong-secret, expired, and refresh-as-access JWTs."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    user, tokens = auth.register_user(
        RegisterRequest(
            email="jwt_sec@example.com",
            username="jwt_sec",
            password="SecPass!2026",
            full_name="JWT Security User",
        )
    )

    now = datetime.now(UTC)
    base_claims = {
        "sub": user.id,
        "jti": "jti_test_forged",
        "type": "access",
        "sid": tokens.session_id,
        "roles": ["super_admin"],
        "perms": ["admin:dashboard"],
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=15)).timestamp()),
    }

    # 1. alg=none forgery
    alg_none = pyjwt.encode(base_claims, key="", algorithm="none")
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {alg_none}"}).status_code
        == 401
    )

    # 2. Wrong signing secret (>= 32 bytes)
    wrong_secret = pyjwt.encode(
        base_claims,
        key="attacker-forged-secret-key-0123456789",
        algorithm="HS256",
    )
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {wrong_secret}"}
        ).status_code
        == 401
    )

    # 3. Expired token signed with real key
    expired_claims = dict(base_claims)
    expired_claims["exp"] = int((now - timedelta(minutes=5)).timestamp())
    expired_tok = pyjwt.encode(
        expired_claims,
        key=test_settings.secret_key,
        algorithm=test_settings.jwt_algorithm,
    )
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_tok}"}
        ).status_code
        == 401
    )

    # 4. Refresh token cannot be used as Bearer access token
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tokens.refresh_token}"},
        ).status_code
        == 401
    )

    # 5. Logout revokes session -> refresh token reuse fails
    logout_res = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {tokens.access_token}"},
        json={"refresh_token": tokens.refresh_token},
    )
    assert logout_res.status_code == 200
    reuse_res = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens.refresh_token},
    )
    assert reuse_res.status_code == 401


@pytest.mark.parametrize(
    "sqli_payload",
    [
        "' OR '1'='1",
        "'; DROP TABLE payments; --",
        '" UNION SELECT id, password_hash FROM users --',
        "1%27%20OR%201%3D1--",
    ],
)
def test_sql_injection_strings_safely_parameterized_across_search_apis(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    sqli_payload: str,
) -> None:
    """Confirm SQLAlchemy bound queries prevent injection across all search endpoints."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    admin, admin_tokens = auth.register_user(
        RegisterRequest(
            email="sqli_admin@example.com",
            username="sqli_admin",
            password="AdminPass!2026",
            full_name="SQLi Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)
    hdr = {"Authorization": f"Bearer {admin_tokens.access_token}"}

    for path, param_name in (
        ("/api/v1/payments", "query"),
        ("/api/v1/transactions", "query"),
        ("/api/v1/users", "search"),
        ("/api/v1/merchants", "query"),
    ):
        res = client.get(path, params={param_name: sqli_payload}, headers=hdr)
        assert res.status_code == 200
        assert res.json()["items"] == []


def test_csv_formula_injection_neutralization_and_pci_absence(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify CSV exports neutralize spreadsheet formulas and responses never expose PAN/CVV."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    admin, admin_tokens = auth.register_user(
        RegisterRequest(
            email="csv_admin@example.com",
            username="csv_admin",
            password="AdminPass!2026",
            full_name="CSV Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    cust = db_session.query(User).filter(User.username == "alice_buyer").first()
    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert cust is not None and merch is not None

    pay_svc = PaymentService(db_session, settings=test_settings)
    payment, _ = pay_svc.initiate_payment(
        customer_user_id=cust.id,
        payload=PaymentInitiateRequest(
            merchant_id=merch.id,
            amount=Decimal("25.00"),
            currency=Currency.USD,
            payment_method=PaymentMethod.SIMULATED_CARD,
            simulated_token="tok_sim_9999",
            description='=CMD("calc")',
        ),
        idempotency_key="sec_csv_formula_001",
    )
    # Never expose raw card numbers or CVV keys in serialized API payloads
    dumped_keys = set(payment.model_dump().keys())
    assert not (dumped_keys & {"card_number", "pan", "cvv", "cvc", "pin"})
    assert payment.simulated_instrument_last4 == "9999"

    hdr = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    export_res = client.get("/api/v1/transactions/export", headers=hdr)
    assert export_res.status_code == 200
    csv_text = export_res.text
    assert "'=CMD(" in csv_text or "\"'=CMD(" in csv_text


def test_rate_limit_middleware_blocks_auth_burst(
    db_session: Session, test_settings: Settings
) -> None:
    """Confirm sliding-window rate limiter emits 429 and Retry-After on auth bursts."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    limited_cfg = Settings(
        secret_key=test_settings.secret_key,
        environment="testing",
        rate_limit_enabled=True,
        auth_rate_limit_per_minute=2,
        rate_limit_requests_per_minute=20,
        bcrypt_rounds=4,
    )
    limited_app = create_app(settings=limited_cfg)

    def _override_db():
        yield db_session

    limited_app.dependency_overrides[get_db] = _override_db
    with TestClient(limited_app) as limited_client:
        body = {"email_or_username": "nobody@example.com", "password": "BadPassword!123"}
        r1 = limited_client.post("/api/v1/auth/login", json=body)
        r2 = limited_client.post("/api/v1/auth/login", json=body)
        r3 = limited_client.post("/api/v1/auth/login", json=body)

        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r3.status_code == 429
        assert r3.json()["error"]["error_code"] == "RATE_LIMIT_EXCEEDED"
        assert r3.headers["Retry-After"] == "60"
        assert r3.headers["X-RateLimit-Remaining"] == "0"
