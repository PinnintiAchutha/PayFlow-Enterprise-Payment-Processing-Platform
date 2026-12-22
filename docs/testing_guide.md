# PayFlow Automated Testing & Verification Guide

## Test Suite Taxonomy (`backend/tests/`)

- **Unit Tests (`backend/tests/unit/`)**: Isolated domain engine, Decimal math, masking, security boundary, constraint/Alembic migration, repository, cache, CLI, SDK, ISO 20022 XML, BAI2/MT940 parser, aging, underwriting, and negative edge suites.
- **Integration Tests (`backend/tests/integration/`)**: FastAPI `TestClient` end-to-end API coverage across RBAC permissions (7 roles), OWASP security controls, 404/422 HTTP contracts, escrow split-orders, webhooks DLQ, payment links, dual-control governance, treasury operations, checkout 3DS2, analytics, and multi-currency wallet FX conversions.
- **End-to-End Tests (`backend/tests/e2e/`)**: Complete multi-actor merchant -> customer wallet/payment -> refund -> settlement -> reconciliation -> double-entry invariant journeys.
- **Performance Tests (`backend/tests/performance/`)**: Pagination, query timing, and benchmark harness throughput verification.

## Running Tests & Coverage

Run the entire suite from repository root with `backend` on `PYTHONPATH`:

```bash
# Run all tests with line/branch coverage report
pytest backend/tests --cov=backend/app --cov-report=term-missing

# Static linting
python -m ruff check backend scripts migrations/versions/a1b2c3d4e5f6_add_payments_wallet_id_index.py

# Static security AST & PCI field hygiene check
python scripts/security_audit_scan.py

# End-to-end Alembic migration, double seed, invariant & AST audit check
python scripts/verify_release.py
```

All tests use SQLite (`:memory:` or temporary SQLite files) and offline simulated gateways; zero network access or external credentials are required.
