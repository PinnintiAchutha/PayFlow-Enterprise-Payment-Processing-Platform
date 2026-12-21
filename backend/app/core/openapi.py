"""Custom OpenAPI schema generator adding enterprise security schemes and tag taxonomy."""

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from app.core.config import Settings

OPENAPI_TAGS: list[dict[str, str]] = [
    {"name": "Health", "description": "Service liveness and database readiness probes."},
    {
        "name": "Authentication & RBAC",
        "description": "JWT issuance, refresh rotation, verification, and role assignments.",
    },
    {
        "name": "Users & Customer Profiles",
        "description": "User profiles, customer KYC tiers, and administrative account controls.",
    },
    {
        "name": "Merchant Management",
        "description": "Merchant onboarding, KYC checklist review, and payout preferences.",
    },
    {
        "name": "Developer & API Clients",
        "description": "Hashed API key issuance, rotation, and revocation.",
    },
    {
        "name": "Payment Processing",
        "description": "Simulated payment authorization, capture, voiding, and idempotency.",
    },
    {
        "name": "Transaction Management",
        "description": "Multi-criteria search, filtering, summaries, and formula-safe exports.",
    },
    {
        "name": "Refund Management",
        "description": "Full/partial refunds, approval workflows, and refund analytics.",
    },
    {
        "name": "Wallet Management",
        "description": "Optimistic-locked virtual wallets, transfers, limits, and statements.",
    },
    {
        "name": "Ledger & Accounting",
        "description": "Double-entry Chart of Accounts, balanced journals, and trial balances.",
    },
    {
        "name": "Fraud Detection & Risk",
        "description": "Deterministic risk scoring rules, alert queue, and analyst triage.",
    },
    {
        "name": "Settlement Processing",
        "description": (
            "Merchant settlement batching, payout simulation, retries, and ledger clearing."
        ),
    },
    {
        "name": "Reconciliation Engine",
        "description": "Gateway feed matching, discrepancy detection, and resolution.",
    },
    {
        "name": "Notification Management",
        "description": "In-app notifications, badge counts, and event dispatch.",
    },
    {
        "name": "Dashboards",
        "description": "Role-scoped executive telemetry for Admin, Merchant, and Customer portals.",
    },
    {
        "name": "Reporting & Analytics",
        "description": (
            "Daily/monthly analytics, merchant scorecards, and CSV/ReportLab PDF exports."
        ),
    },
    {
        "name": "Security & Audit Management",
        "description": (
            "Tamper-evident SHA-256 audit chains, login history, retention, and API telemetry."
        ),
    },
    {
        "name": "Platform Operations",
        "description": "Cache telemetry, background sweep jobs, and webhook signature tooling.",
    },
]


def configure_openapi(app: FastAPI, settings: Settings) -> None:
    """Attach customized OpenAPI schema builder to the FastAPI application."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=settings.app_name,
            version=settings.app_version,
            description=(
                "Enterprise-grade payment processing simulation platform with strict Decimal "
                "financial calculations, double-entry accounting, optimistic-locked wallets, "
                "rule-based fraud scoring, settlements, reconciliation, and tamper-evident audits."
            ),
            routes=app.routes,
            tags=OPENAPI_TAGS,
        )
        components = schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})
        security_schemes["BearerAuth"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "Access JWT obtained from /api/v1/auth/login.",
        }
        security_schemes["APIKeyAuth"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
            "description": "Simulated developer API key managed via /api/v1/api-clients.",
        }
        schema["info"]["x-simulation-notice"] = (
            "PayFlow uses internal simulated payment gateways only; "
            "no real card numbers or funds are processed."
        )
        app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
