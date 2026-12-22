"""Jinja2 web UI routes serving the PayFlow enterprise dashboard templates."""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

FRONTEND_DIR = Path(__file__).resolve().parents[3] / "frontend"
TEMPLATES_DIR = FRONTEND_DIR / "templates"
STATIC_DIR = FRONTEND_DIR / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(include_in_schema=False)


def _render(
    request: Request,
    template_name: str,
    *,
    page_title: str,
    active_nav: str,
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context={
            "page_title": page_title,
            "active_nav": active_nav,
        },
    )


@router.get("/")
def root_redirect() -> RedirectResponse:
    """Redirect application root to the login portal."""
    return RedirectResponse(url="/login", status_code=302)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    """Render the PayFlow enterprise login page."""
    return _render(request, "login.html", page_title="Sign In", active_nav="login")


@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request) -> HTMLResponse:
    """Render account registration page for customers and merchants."""
    return _render(request, "register.html", page_title="Create Account", active_nav="register")


@router.get("/admin", response_class=HTMLResponse)
def admin_dashboard_page(request: Request) -> HTMLResponse:
    """Render the Administrator Command Center dashboard."""
    return _render(
        request,
        "dashboards/admin.html",
        page_title="Admin Console",
        active_nav="admin",
    )


@router.get("/merchant", response_class=HTMLResponse)
def merchant_dashboard_page(request: Request) -> HTMLResponse:
    """Render the Merchant Operations dashboard."""
    return _render(
        request,
        "dashboards/merchant.html",
        page_title="Merchant Portal",
        active_nav="merchant",
    )


@router.get("/customer", response_class=HTMLResponse)
def customer_dashboard_page(request: Request) -> HTMLResponse:
    """Render the Customer Hub dashboard."""
    return _render(
        request,
        "dashboards/customer.html",
        page_title="Customer Hub",
        active_nav="customer",
    )


@router.get("/payments", response_class=HTMLResponse)
def payments_page(request: Request) -> HTMLResponse:
    """Render simulated payment initiation and history management page."""
    return _render(request, "pages/payments.html", page_title="Payments", active_nav="payments")


@router.get("/transactions", response_class=HTMLResponse)
def transactions_page(request: Request) -> HTMLResponse:
    """Render searchable, filterable, exportable transaction ledger page."""
    return _render(
        request,
        "pages/transactions.html",
        page_title="Transactions",
        active_nav="transactions",
    )


@router.get("/refunds", response_class=HTMLResponse)
def refunds_page(request: Request) -> HTMLResponse:
    """Render full and partial refund workflow management page."""
    return _render(request, "pages/refunds.html", page_title="Refunds", active_nav="refunds")


@router.get("/wallets", response_class=HTMLResponse)
def wallets_page(request: Request) -> HTMLResponse:
    """Render virtual wallets, transfers, and statements page."""
    return _render(request, "pages/wallets.html", page_title="Wallets", active_nav="wallets")


@router.get("/fraud", response_class=HTMLResponse)
def fraud_page(request: Request) -> HTMLResponse:
    """Render fraud monitoring queue and dry-run risk scoring page."""
    return _render(
        request, "pages/fraud.html", page_title="Fraud Monitoring", active_nav="fraud"
    )


@router.get("/settlements", response_class=HTMLResponse)
def settlements_page(request: Request) -> HTMLResponse:
    """Render merchant settlement batches and gateway reconciliation console."""
    return _render(
        request,
        "pages/settlements.html",
        page_title="Settlements & Reconciliation",
        active_nav="settlements",
    )


@router.get("/analytics", response_class=HTMLResponse)
def analytics_page(request: Request) -> HTMLResponse:
    """Render financial analytics, trial balance, and export center."""
    return _render(
        request,
        "pages/analytics.html",
        page_title="Analytics & Reports",
        active_nav="analytics",
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    """Render profile, password rotation, and developer API client management page."""
    return _render(
        request,
        "pages/settings.html",
        page_title="Settings & API Keys",
        active_nav="settings",
    )
