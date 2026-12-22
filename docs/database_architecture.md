# PayFlow Database Architecture

## Overview

PayFlow uses a normalized relational schema (26 tables) managed by SQLAlchemy 2.0 and Alembic migrations, supporting PostgreSQL 16 in production and SQLite in local development/testing.

## Core Table Groups

- **Authentication & RBAC**: `users`, `roles`, `permissions`, `role_permissions`, `user_role_assignments`, `user_sessions`
- **Customers, Merchants & Developer Keys**: `customers`, `merchants`, `merchant_verification_reviews`, `api_clients`, `api_usage_logs`
- **Wallets & Payments**: `wallets`, `wallet_transactions`, `payments`, `idempotency_records`, `transactions`, `refunds`
- **Accounting, Risk, Settlement & Compliance**: `ledger_accounts`, `ledger_entries`, `fraud_alerts`, `settlements`, `settlement_items`, `reconciliation_batches`, `reconciliation_records`, `notifications`, `audit_logs`

## Monetary & Integrity Constraints

- All monetary columns use `NUMERIC(18, 4)` (`MoneyColumnType`) with `asdecimal=True`.
- Database `CheckConstraint` guards enforce `available_balance >= 0`, `pending_balance >= 0`, `amount > 0`, and `risk_score BETWEEN 0 AND 100`.
- Optimistic locking (`version`) protects concurrent wallet, payment, refund, ledger account, and settlement updates.

## Running Migrations & Seeding

```bash
python -m alembic upgrade head
python scripts/seed_data.py
```
