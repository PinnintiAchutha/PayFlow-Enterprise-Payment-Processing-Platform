"""API v1 route aggregation."""

from fastapi import APIRouter

from app.api.v1.api_clients import router as api_clients_router
from app.api.v1.audit import router as audit_router
from app.api.v1.auth import router as auth_router
from app.api.v1.dashboards import router as dashboards_router
from app.api.v1.disputes import router as disputes_router
from app.api.v1.escrow import router as escrow_router
from app.api.v1.fraud import router as fraud_router
from app.api.v1.governance import router as governance_router
from app.api.v1.health import router as health_router
from app.api.v1.ledger import router as ledger_router
from app.api.v1.merchants import router as merchants_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.operations import router as operations_router
from app.api.v1.payment_links import router as payment_links_router
from app.api.v1.payments import router as payments_router
from app.api.v1.reconciliation import router as reconciliation_router
from app.api.v1.refunds import router as refunds_router
from app.api.v1.reports import router as reports_router
from app.api.v1.risk_analytics import router as risk_analytics_router
from app.api.v1.settlements import router as settlements_router
from app.api.v1.transactions import router as transactions_router
from app.api.v1.treasury_ops import router as treasury_ops_router
from app.api.v1.users import router as users_router
from app.api.v1.wallets import router as wallets_router
from app.api.v1.webhooks import router as webhooks_router

v1_router = APIRouter()
v1_router.include_router(health_router)
v1_router.include_router(auth_router)
v1_router.include_router(users_router)
v1_router.include_router(merchants_router)
v1_router.include_router(api_clients_router)
v1_router.include_router(payments_router)
v1_router.include_router(payment_links_router)
v1_router.include_router(transactions_router)
v1_router.include_router(refunds_router)
v1_router.include_router(risk_analytics_router)
v1_router.include_router(wallets_router)
v1_router.include_router(ledger_router)
v1_router.include_router(fraud_router)
v1_router.include_router(settlements_router)
v1_router.include_router(reconciliation_router)
v1_router.include_router(notifications_router)
v1_router.include_router(dashboards_router)
v1_router.include_router(disputes_router)
v1_router.include_router(escrow_router)
v1_router.include_router(reports_router)
v1_router.include_router(audit_router)
v1_router.include_router(governance_router)
v1_router.include_router(webhooks_router)
v1_router.include_router(treasury_ops_router)
v1_router.include_router(operations_router)
