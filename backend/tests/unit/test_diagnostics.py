"""Unit and endpoint tests for SystemDiagnosticsRunner and /api/v1/ops/diagnostics."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.core.diagnostics import SystemDiagnosticsRunner
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_diagnostics_runner_and_endpoint(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    report = SystemDiagnosticsRunner(db_session, settings=test_settings).run_all()
    assert report.overall_healthy is True
    assert len(report.components) == 5
    assert all(c.healthy for c in report.components)

    auth = AuthService(db_session, settings=test_settings)
    admin_user, admin_tokens = auth.register_user(
        RegisterRequest(
            email="diag_admin@example.com",
            username="diag_admin",
            password="AdminPass!2026",
            full_name="Diag Admin",
        )
    )
    auth.assign_role(
        target_user_id=admin_user.id,
        role_name=UserRole.ADMIN,
        actor_id=admin_user.id,
    )

    res = client.get(
        "/api/v1/ops/diagnostics",
        headers={"Authorization": f"Bearer {admin_tokens.access_token}"},
    )
    assert res.status_code == 200
    assert res.json()["data"]["overall_healthy"] is True
