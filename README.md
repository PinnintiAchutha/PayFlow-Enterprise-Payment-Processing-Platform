# PayFlow – Enterprise Payment Processing Platform

PayFlow is a production-style enterprise payment processing simulation platform built with Python 3.12+, FastAPI, Pydantic, SQLAlchemy, Alembic, and Bootstrap 5.

> **Simulation Notice**: PayFlow uses an internal simulated payment gateway, virtual wallets, and simulated merchant settlements. It does not connect to real banking networks, store real card numbers/CVVs, or process real customer funds.

## Core Capabilities

- **User & Account Management**: Registration, login/logout, bcrypt password hashing, JWT auth, RBAC, session tracking, account verification.
- **Payment Processing Engine**: Payment initiation, simulated authorization & capture, cancellation, failure handling, idempotency protection, transaction references.
- **Transaction & Refund Management**: Search, filtering, pagination, exports, full & partial refunds with cumulative validation.
- **Wallet & Double-Entry Ledger**: Virtual wallets, atomic credit/debit with double-spending prevention, balanced double-entry accounting ledger.
- **Fraud Detection & Risk Scoring**: Rule-based risk evaluation, velocity checks, anomaly detection, alert workflow, manual investigation.
- **Settlement & Reconciliation**: Scheduled merchant payout simulation, batch reconciliation, discrepancy resolution.
- **Dashboards, Analytics & Audit**: Admin, Merchant, and Customer dashboards, CSV/PDF reports, hash-chained audit logs, API usage analytics.

## Quick Start

```bash
pip install -r requirements.txt
uvicorn app.main:app --app-dir backend --reload
```

Run tests:

```bash
pytest
```
