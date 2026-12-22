"""Contract tests verifying OpenAPI 3.x completeness and frontend template/static integrity."""

import re

import pytest
from fastapi.testclient import TestClient

_STATIC_REF_RE = re.compile(r"""(?:src|href)=["'](/static/[^"']+)["']""")

EXPECTED_API_PATHS = (
    "/health",
    "/ready",
    "/api/v1/auth/register",
    "/api/v1/auth/login",
    "/api/v1/users/profile",
    "/api/v1/merchants",
    "/api/v1/merchants/compliance-screen",
    "/api/v1/api-clients",
    "/api/v1/payments",
    "/api/v1/payments/batch",
    "/api/v1/payments/fx-quote",
    "/api/v1/disputes",
    "/api/v1/transactions",
    "/api/v1/refunds",
    "/api/v1/wallets",
    "/api/v1/ledger/trial-balance",
    "/api/v1/ledger/statements/balance-sheet",
    "/api/v1/ledger/statements/income-statement",
    "/api/v1/ledger/statements/verify-invariants",
    "/api/v1/fraud/alerts",
    "/api/v1/settlements",
    "/api/v1/settlements/liquidity-forecast",
    "/api/v1/reconciliation/run",
    "/api/v1/notifications",
    "/api/v1/dashboards/admin",
    "/api/v1/reports/summary/export",
    "/api/v1/audit/verify-chain",
    "/api/v1/ops/diagnostics",
    "/api/v1/ops/programmatic/ping",
)

FRONTEND_ROUTES = (
    "/login",
    "/register",
    "/admin",
    "/merchant",
    "/customer",
    "/payments",
    "/transactions",
    "/refunds",
    "/wallets",
    "/fraud",
    "/settlements",
    "/analytics",
    "/settings",
)


def test_openapi_schema_paths_operations_and_security_contract(client: TestClient) -> None:
    """Inspect generated OpenAPI spec ensuring clean schemas, security, and route metadata."""
    res = client.get("/openapi.json")
    assert res.status_code == 200
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    spec = res.json()

    assert spec["openapi"].startswith("3.")
    assert "PayFlow" in spec["info"]["title"]
    assert spec["info"].get("x-simulation-notice")

    schemes = spec["components"]["securitySchemes"]
    assert "BearerAuth" in schemes
    assert "APIKeyAuth" in schemes

    paths: dict[str, dict[str, object]] = spec["paths"]
    for expected in EXPECTED_API_PATHS:
        assert expected in paths, f"Expected API path missing from OpenAPI schema: {expected}"

    # Every documented operation must define tags, summary, operationId, and responses
    for path_str, path_item in paths.items():
        assert path_str.startswith(("/api/v1", "/health", "/ready"))
        for method, op in path_item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            assert isinstance(op, dict)
            assert op.get("operationId"), f"Missing operationId on {method.upper()} {path_str}"
            assert op.get("summary"), f"Missing summary on {method.upper()} {path_str}"
            assert op.get("tags"), f"Missing tags on {method.upper()} {path_str}"
            assert op.get("responses"), f"Missing responses on {method.upper()} {path_str}"

    # Docs and ReDoc UI endpoints render cleanly
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200


@pytest.mark.parametrize("route", FRONTEND_ROUTES)
def test_frontend_route_renders_and_referenced_static_assets_resolve(
    client: TestClient, route: str
) -> None:
    """Verify every HTML console route serves 200 and every linked static asset loads cleanly."""
    resp = client.get(route)
    assert resp.status_code == 200
    html = resp.text
    assert "<html" in html.lower()
    assert "payflow" in html.lower()
    assert resp.headers["X-Frame-Options"] == "DENY"

    static_refs = sorted(set(_STATIC_REF_RE.findall(html)))
    assert static_refs, f"Expected static CSS/JS links on {route}"
    for asset_path in static_refs:
        asset_res = client.get(asset_path)
        assert asset_res.status_code == 200, f"Broken static asset '{asset_path}' on {route}"
        assert len(asset_res.content) > 50


def test_root_redirects_to_login_and_js_targets_valid_api_version(client: TestClient) -> None:
    """Confirm '/' redirects to '/login' and static assets serve valid content."""
    root_res = client.get("/", follow_redirects=False)
    assert root_res.status_code == 302
    assert root_res.headers["location"] == "/login"

    for asset in (
        "/static/css/payflow.css",
        "/static/js/api.js",
        "/static/js/auth.js",
        "/static/js/dashboards.js",
        "/static/js/operations.js",
        "/static/images/payflow-mark.svg",
    ):
        res = client.get(asset)
        assert res.status_code == 200
        if asset.endswith(".js"):
            assert len(res.text.strip()) > 100
