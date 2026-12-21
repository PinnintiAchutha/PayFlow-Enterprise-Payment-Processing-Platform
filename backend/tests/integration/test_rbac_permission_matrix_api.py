"""Exhaustive RBAC permission matrix unit and HTTP integration tests across all 7 roles."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Currency, UserRole
from app.core.seeder import EnterpriseSeeder
from app.models.auth import User
from app.schemas.auth import LoginRequest
from app.security.passwords import hash_password
from app.security.rbac import (
    ALL_PERMISSIONS,
    DEFAULT_ROLE_PERMISSIONS,
    PermissionCode,
    resolve_permissions_for_roles,
    role_has_permission,
)
from app.services.auth_service import AuthService


def test_rbac_catalog_invariants_and_role_resolution() -> None:
    """Verify static RBAC catalog invariants for all seven enterprise roles."""
    assert set(DEFAULT_ROLE_PERMISSIONS.keys()) == set(UserRole)
    assert DEFAULT_ROLE_PERMISSIONS[UserRole.SUPER_ADMIN] == ALL_PERMISSIONS
    assert (
        DEFAULT_ROLE_PERMISSIONS[UserRole.ADMIN]
        == ALL_PERMISSIONS - {PermissionCode.LEDGER_ADJUST.value}
    )
    assert not role_has_permission(UserRole.ADMIN, PermissionCode.LEDGER_ADJUST)
    assert role_has_permission(UserRole.SUPER_ADMIN, PermissionCode.LEDGER_ADJUST)
    assert role_has_permission(UserRole.AUDITOR, PermissionCode.AUDIT_READ)
    assert not role_has_permission(UserRole.AUDITOR, PermissionCode.SETTLEMENTS_EXECUTE)
    assert not role_has_permission(UserRole.CUSTOMER, PermissionCode.ADMIN_DASHBOARD)

    combined = resolve_permissions_for_roles(
        [UserRole.CUSTOMER.value, "unknown_ghost_role", UserRole.AUDITOR.value]
    )
    expected = sorted(
        DEFAULT_ROLE_PERMISSIONS[UserRole.CUSTOMER]
        | DEFAULT_ROLE_PERMISSIONS[UserRole.AUDITOR]
    )
    assert combined == expected


def _build_role_headers(
    db_session: Session,
    test_settings: Settings,
) -> dict[UserRole, dict[str, str]]:
    """Provision one isolated single-role user per UserRole and return Authorization headers."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    headers_by_role: dict[UserRole, dict[str, str]] = {}
    for role in UserRole:
        email = f"rbac_{role.value}@example.com"
        user = User(
            email=email,
            username=f"rbac_{role.value}",
            password_hash=hash_password("MatrixPass!2026", rounds=test_settings.bcrypt_rounds),
            full_name=f"Role {role.value}",
            is_active=True,
            is_verified=True,
        )
        db_session.add(user)
        db_session.flush()
        role_obj = auth.roles.get_by_name(role.value)
        assert role_obj is not None
        auth.roles.assign_role_to_user(user=user, role=role_obj)
        db_session.commit()

        _, tokens = auth.login(
            LoginRequest(
                email_or_username=email,
                password="MatrixPass!2026",
            )
        )
        headers_by_role[role] = {"Authorization": f"Bearer {tokens.access_token}"}
    return headers_by_role


# Endpoint -> set of roles permitted to receive 200 OK; all other roles must receive 403
ENDPOINT_ROLE_MATRIX: list[tuple[str, frozenset[UserRole]]] = [
    (
        "/api/v1/dashboards/admin",
        frozenset({UserRole.SUPER_ADMIN, UserRole.ADMIN}),
    ),
    (
        "/api/v1/dashboards/merchant",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.RISK_ANALYST,
                UserRole.MERCHANT,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/dashboards/customer",
        frozenset(UserRole),
    ),
    (
        "/api/v1/users",
        frozenset({UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.AUDITOR}),
    ),
    (
        "/api/v1/api-clients",
        frozenset({UserRole.SUPER_ADMIN, UserRole.ADMIN, UserRole.MERCHANT}),
    ),
    (
        "/api/v1/payments",
        frozenset(UserRole),
    ),
    (
        "/api/v1/transactions",
        frozenset(UserRole),
    ),
    (
        "/api/v1/refunds",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.FINANCE_OPERATOR,
                UserRole.MERCHANT,
                UserRole.CUSTOMER,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/wallets",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.MERCHANT,
                UserRole.CUSTOMER,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/ledger/trial-balance",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.FINANCE_OPERATOR,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/fraud/alerts",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.RISK_ANALYST,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/settlements/liquidity-forecast",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.FINANCE_OPERATOR,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/reconciliation/batches",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.FINANCE_OPERATOR,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/reports/daily",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.RISK_ANALYST,
                UserRole.FINANCE_OPERATOR,
                UserRole.MERCHANT,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/audit/logs",
        frozenset(
            {
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.RISK_ANALYST,
                UserRole.AUDITOR,
            }
        ),
    ),
    (
        "/api/v1/ops/cache/stats",
        frozenset({UserRole.SUPER_ADMIN, UserRole.ADMIN}),
    ),
    (
        "/api/v1/notifications",
        frozenset(UserRole) - frozenset({UserRole.AUDITOR}),
    ),
]


def test_http_endpoint_rbac_matrix_across_all_seven_roles(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Assert 200 vs 403 across 17 endpoints x 7 roles plus unauthenticated 401 checks."""
    headers_by_role = _build_role_headers(db_session, test_settings)

    for path, allowed_roles in ENDPOINT_ROLE_MATRIX:
        # Unauthenticated request must return 401
        unauth = client.get(path)
        assert unauth.status_code == 401, f"{path} returned {unauth.status_code} without auth"

        for role, headers in headers_by_role.items():
            resp = client.get(path, headers=headers)
            expected_status = 200 if role in allowed_roles else 403
            assert resp.status_code == expected_status, (
                f"Role {role.value} calling {path} returned {resp.status_code}, "
                f"expected {expected_status}: {resp.text}"
            )

    # Admin lacks LEDGER_ADJUST while Super Admin can create manual ledger accounts
    acct_payload = {
        "account_code": "ASSET_RBAC_TEST_USD",
        "account_name": "RBAC Privilege Verification Asset",
        "account_type": "asset",
        "currency": Currency.USD.value,
    }
    admin_create = client.post(
        "/api/v1/ledger/accounts",
        headers=headers_by_role[UserRole.ADMIN],
        json=acct_payload,
    )
    assert admin_create.status_code == 403

    super_create = client.post(
        "/api/v1/ledger/accounts",
        headers=headers_by_role[UserRole.SUPER_ADMIN],
        json=acct_payload,
    )
    assert super_create.status_code == 201


@pytest.mark.parametrize(
    "blocked_role",
    [
        UserRole.ADMIN,
        UserRole.RISK_ANALYST,
        UserRole.FINANCE_OPERATOR,
        UserRole.MERCHANT,
        UserRole.CUSTOMER,
        UserRole.AUDITOR,
    ],
)
def test_non_super_admin_roles_blocked_from_ledger_adjust(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    blocked_role: UserRole,
) -> None:
    """Explicitly guard manual double-entry ledger adjustments to super_admin only."""
    headers_by_role = _build_role_headers(db_session, test_settings)
    res = client.post(
        "/api/v1/ledger/accounts",
        headers=headers_by_role[blocked_role],
        json={
            "account_code": "EXP_UNAUTH_PROBE",
            "account_name": "Unauthorized Account",
            "account_type": "expense",
            "currency": Currency.USD.value,
        },
    )
    assert res.status_code == 403
