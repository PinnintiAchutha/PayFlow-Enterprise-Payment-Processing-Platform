# PayFlow – Enterprise Payment Processing Platform

PayFlow is a production-style enterprise payment processing simulation platform built with Python 3.12+, FastAPI, Pydantic, SQLAlchemy, Alembic, and Bootstrap 5.

> **Simulation Notice**: PayFlow uses an internal simulated payment gateway, virtual wallets, and simulated merchant settlements. It does not connect to real banking networks, store real card numbers/CVVs, or process real customer funds.

## Core Capabilities

- **User & Account Management**: Registration, login/logout, bcrypt password hashing, JWT auth, 7-role RBAC matrix, session tracking, account verification, scoped SHA-256 API keys.
- **Payment Processing & Checkout**: Simulated payment authorization & capture, cancellation, idempotency protection, hosted checkout & simulated 3DS2 challenge, payment links, marketplace split escrow, tokenized vault, tiered pricing & tax, FX triangulation.
- **Transaction & Refund Management**: Search, filtering, cursor/offset pagination, CSV/PDF exports, full/partial & BNPL installment refunds.
- **Wallet & Double-Entry Ledger**: Optimistic-locked virtual wallets, velocity limits, cross-currency wallet FX quote lock/execute, double-entry Chart of Accounts, Balance Sheet, Income Statement, GAAP period close, FX revaluation, intercompany eliminations, and accounting invariant verification.
- **Fraud, Chargebacks & Underwriting**: Rule-based risk scoring, velocity & device link graphs, SLA monitoring, evidence compilation, arbitration, Visa/Mastercard dispute tier tracking, and merchant underwriting & rolling reserves.
- **Settlement & Reconciliation**: Batch settlement simulation, NACHA ACH / Fedwire clearing files, zero-balance treasury sweeps, automated gateway matching, 3-way reconciliation, BAI2 & SWIFT MT940 bank statement parsers, and ISO 20022 `pain.001`/`camt.053` XML exporters.
- **Dashboards, Analytics, Audit & SDK**: Admin, Merchant, and Customer Bootstrap 5 portals (`13` UI routes), ReportLab PDF & CSV exports, cohort analytics, 1099-K calculator, tamper-evident SHA-256 audit hash chains, dual-control governance, GDPR workflows, HTTPX Python SDK, and CLI tools.

## Zero External Credentials Design

PayFlow executes all payment gateway, FX rate, 3DS2 challenge, card-network monitoring, clearing file, and bank statement operations via deterministic internal simulators. Zero third-party payment API keys or banking credentials are needed.

## Verification & Documentation

```bash
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --app-dir backend --reload
```

Run tests, linting, security scan, and release verifier:

```bash
pytest backend/tests --cov=backend/app --cov-report=term-missing
python -m ruff check backend scripts migrations/versions/a1b2c3d4e5f6_add_payments_wallet_id_index.py
python scripts/security_audit_scan.py
python scripts/verify_release.py
```

Documentation index:
- [System Architecture](docs/architecture.md) · [Database Schema](docs/database_architecture.md) · [Installation](docs/installation.md)
- [API Guide](docs/api_documentation.md) · [API Catalog](docs/api_endpoints_catalog.md) · [Module Guide](docs/module_documentation.md)
- [Security Guide](docs/security_guide.md) · [Testing Guide](docs/testing_guide.md) · [Deployment Guide](docs/deployment_guide.md)
