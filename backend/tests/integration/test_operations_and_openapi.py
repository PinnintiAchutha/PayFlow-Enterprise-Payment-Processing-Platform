"""Integration tests for OpenAPI enrichment and Platform Operations REST endpoints."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_openapi_schema_and_operations_endpoints(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """OpenAPI defines security schemes and admin operations endpoints execute sweeps."""
    openapi_res = client.get("/openapi.json")
    assert openapi_res.status_code == 200
    doc = openapi_res.json()
    schemes = doc["components"]["securitySchemes"]
    assert "BearerAuth" in schemes
    assert "APIKeyAuth" in schemes
    assert doc["info"]["x-simulation-notice"]

    auth = AuthService(db_session, settings=test_settings)
    admin_user, admin_tokens = auth.register_user(
        RegisterRequest(
            email="ops_admin@example.com",
            username="ops_admin",
            password="AdminPass!2026",
            full_name="Ops Admin",
        )
    )
    auth.assign_role(
        target_user_id=admin_user.id,
        role_name=UserRole.ADMIN,
        actor_id=admin_user.id,
    )
    _, cust_tokens = auth.register_user(
        RegisterRequest(
            email="ops_cust@example.com",
            username="ops_cust",
            password="CustomerPass!2026",
            full_name="Ops Customer",
        )
    )

    admin_headers = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # Customer blocked from ops controls
    assert client.get("/api/v1/ops/cache/stats", headers=cust_headers).status_code == 403

    cache_res = client.get("/api/v1/ops/cache/stats", headers=admin_headers)
    assert cache_res.status_code == 200
    assert "hit_rate_percent" in cache_res.json()["data"]

    inv_res = client.post("/api/v1/ops/cache/invalidate?prefix=dash:", headers=admin_headers)
    assert inv_res.status_code == 200

    sweep_res = client.post("/api/v1/ops/jobs/settlement-sweep", headers=admin_headers)
    assert sweep_res.status_code == 200
    assert sweep_res.json()["data"]["status"] == "completed"

    ret_res = client.post("/api/v1/ops/jobs/retention-sweep", headers=admin_headers)
    assert ret_res.status_code == 200
    assert ret_res.json()["data"]["status"] == "completed"

    hist_res = client.get("/api/v1/ops/jobs/history", headers=admin_headers)
    assert hist_res.status_code == 200
    assert len(hist_res.json()["data"]) >= 2

    sign_res = client.post(
        "/api/v1/ops/webhooks/test-sign",
        json={"secret": "whsec_test_secret_1234", "event_type": "payment.captured"},
        headers=admin_headers,
    )
    assert sign_res.status_code == 200
    assert sign_res.json()["data"]["signature_header"].startswith("t=")
