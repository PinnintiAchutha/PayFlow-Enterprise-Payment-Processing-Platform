# PayFlow Security Architecture & Compliance Guide

## Core Security Controls

1. **Password Security (`backend/app/security/passwords.py`)**
   - Passwords are hashed using `bcrypt` with per-password random salts.
   - Complexity validator enforces minimum length, uppercase, lowercase, digit, and special character requirements.
2. **JWT Authentication & Session Revocation (`backend/app/security/jwt.py`)**
   - HS256-signed access, refresh, and verification tokens enforce explicit `type` validation (blocking token-type confusion), `alg=none` rejection, and expiration checks.
   - Database-backed user sessions support explicit logout revocation and failed-login lockout protection (`423 ACCOUNT_LOCKED`).
3. **7-Role RBAC Permission Matrix (`backend/app/security/rbac.py`)**
   - Granular permission codes (`PermissionCode`) enforce least privilege across `super_admin`, `admin`, `risk_analyst`, `finance_operator`, `merchant`, `customer`, and `auditor`.
4. **API Key Hygiene (`backend/app/services/api_client_service.py`)**
   - Internal integration keys use `pf_sim_` prefixes; only key prefix + SHA-256 hash are stored in `api_clients`. Raw keys are returned only once upon creation/rotation.
5. **Transport, Injection & CSRF Defenses**
   - `SecurityHeadersMiddleware` injects `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `X-XSS-Protection`, `Referrer-Policy`, `Permissions-Policy`, and `Cache-Control: no-store` on `/api/*`.
   - `CSRFProtectionMiddleware` validates double-submit `payflow_csrf_token` cookie vs `X-CSRF-Token` header on cookie-authenticated mutations.
   - All database access uses SQLAlchemy ORM parameterized queries.
   - CSV formula injection neutralization (`=`, `+`, `-`, `@` prefix escaping) protects transaction/report exports.
6. **Tamper-Evident Audit Chain & Data Protection (`backend/app/audit/`)**
   - Audit logs maintain SHA-256 hash chaining (`verify_hash_chain`), dual-control governance approvals, GDPR data-export/anonymization workflows, and structured log redaction (`redact_sensitive_data`).
   - **Zero Real PCI / Banking Credentials**: PayFlow never stores raw PANs, CVVs, PINs, or third-party processor secrets.

## Automated Static Security Verification

Run the bundled AST & pattern security scanner at any time:

```bash
python scripts/security_audit_scan.py
```
