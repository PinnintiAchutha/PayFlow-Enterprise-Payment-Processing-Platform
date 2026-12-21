"""Integration tests for Jinja2 web UI templates and static assets."""

from fastapi.testclient import TestClient


def test_auth_pages_and_static_assets_serve_cleanly(client: TestClient) -> None:
    """Login, registration, CSS, JS, and SVG logo endpoints respond with valid content."""
    root_res = client.get("/", follow_redirects=False)
    assert root_res.status_code == 302
    assert root_res.headers["location"] == "/login"

    login_res = client.get("/login")
    assert login_res.status_code == 200
    assert "Welcome to PayFlow" in login_res.text
    assert "pf-login-form" in login_res.text

    reg_res = client.get("/register")
    assert reg_res.status_code == 200
    assert "Create PayFlow Account" in reg_res.text
    assert "pf-register-form" in reg_res.text

    assert client.get("/static/css/payflow.css").status_code == 200
    assert client.get("/static/js/api.js").status_code == 200
    assert client.get("/static/js/auth.js").status_code == 200
    assert client.get("/static/js/dashboards.js").status_code == 200
    assert client.get("/static/js/operations.js").status_code == 200
    assert client.get("/static/images/payflow-mark.svg").status_code == 200


def test_role_dashboard_pages_render_html(client: TestClient) -> None:
    """Admin, merchant, and customer portal routes render responsive templates."""
    for path, marker in [
        ("/admin", "admin-dashboard-root"),
        ("/merchant", "merchant-dashboard-root"),
        ("/customer", "customer-dashboard-root"),
    ]:
        res = client.get(path)
        assert res.status_code == 200
        assert marker in res.text
        assert "pf-sidebar" in res.text


def test_all_operations_frontend_pages_render(client: TestClient) -> None:
    """All operational fintech UI pages render valid HTML with expected containers."""
    for path, marker in [
        ("/payments", "payments-page-root"),
        ("/transactions", "transactions-page-root"),
        ("/refunds", "refunds-page-root"),
        ("/wallets", "wallets-page-root"),
        ("/fraud", "fraud-page-root"),
        ("/settlements", "settlements-page-root"),
        ("/analytics", "analytics-page-root"),
        ("/settings", "settings-page-root"),
    ]:
        res = client.get(path)
        assert res.status_code == 200
        assert marker in res.text
        assert "operations.js" in res.text
