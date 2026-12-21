# Security Policy

## Scope & Simulation Guarantees

PayFlow is an enterprise payment processing **simulation** platform:
- Never stores real PAN/card numbers, CVVs, PINs, or banking credentials.
- All payment authorizations, captures, and settlements execute against an internal simulated gateway.

## Implemented Controls

- Bcrypt password hashing with per-user salts.
- Signed JWT access & refresh tokens with session revocation support.
- Role-based access control (RBAC) with granular permission checks.
- Decimal-safe monetary arithmetic (`Decimal` with `ROUND_HALF_UP`).
- Sensitive data masking in logs, API responses, and audit records.
- Parameterized SQLAlchemy ORM queries to prevent SQL injection.
- Rate limiting and security response headers.
