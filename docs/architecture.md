# PayFlow System Architecture

## Architectural Style

PayFlow follows a clean layered architecture designed for maintainability, testability, and financial integrity:

1. **API Layer (`backend/app/api/`)**: FastAPI routers, request validation, dependency injection, OpenAPI documentation, and standardized JSON envelopes (`SuccessResponse`, `PaginatedResponse`, `ErrorResponse`).
2. **Middleware Layer (`backend/app/middleware/`)**: Request correlation (`X-Request-ID`), execution timing, centralized exception handling, security headers, and rate limiting.
3. **Service Layer (`backend/app/services/`, `backend/app/payments/`, `backend/app/wallets/`, etc.)**: Domain business logic, state machines, idempotency enforcement, double-entry ledger coordination, and fraud rule evaluation.
4. **Repository Layer (`backend/app/repositories/`)**: Encapsulated SQLAlchemy 2.0 data access built upon `BaseRepository` with soft-delete and pagination support.
5. **Model Layer (`backend/app/models/`)**: Normalized relational tables using `Numeric(18, 4)` for decimal-safe money storage, UUID primary keys, timestamps, and optimistic locking.

## Monetary Safety Guarantees

- Floating-point (`float`) arithmetic is strictly rejected by `app.core.money.to_decimal`.
- Every currency honors ISO-4217 minor unit rules via `CURRENCY_MINOR_UNITS`.
- Splits and allocations use largest-remainder distribution so totals always balance to the exact minor unit.

## Simulation Boundary

All payment authorizations, captures, settlements, and reconciliations execute against PayFlow's internal simulated gateway. Real card numbers, CVVs, and banking credentials are never accepted or stored.
