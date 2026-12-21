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
