# PayFlow Enterprise API Documentation

PayFlow exposes a versioned REST API under `/api/v1` with interactive OpenAPI 3.x documentation served at `/docs` (Swagger UI), `/redoc`, and `/openapi.json`. The generated markdown endpoint catalog lives at [api_endpoints_catalog.md](file:///c:/Users/DELL/OneDrive/Desktop/payflow/docs/api_endpoints_catalog.md) (`148` paths, `162` operations).

> [!IMPORTANT]
> PayFlow runs 100% offline using internal simulated payment gateways, FX triangulation, 3DS2 ACS challenges, clearing file generators, and bank statement parsers. **No external banking API keys or third-party payment credentials are required or accepted.**

## Authentication Mechanisms

PayFlow supports two authentication schemes advertised in OpenAPI (`BearerAuth` / `HTTPBearer` and `APIKeyAuth`):

1. **JWT Bearer Authentication (`Authorization: Bearer <token>`)**
   - Obtain access + refresh tokens via `POST /api/v1/auth/register` or `POST /api/v1/auth/login`.
   - Rotate tokens cleanly via `POST /api/v1/auth/refresh` and revoke sessions via `POST /api/v1/auth/logout`.
2. **Programmatic API Keys (`X-API-Key: pf_sim_<...>`)**
   - Provision scoped SHA-256 hashed developer keys via `POST /api/v1/api-clients`.
   - Rotate or revoke keys cleanly without redeploying consumers.

## Cross-Cutting HTTP Contracts

- **API Versioning (`APIVersioningMiddleware`)**: Attaches `X-PayFlow-API-Version: v1`, supports `Accept-Version` negotiation, and rejects unsupported versions cleanly.
- **Correlation & Timing (`RequestContextMiddleware`)**: Echoes or generates `X-Request-ID` and reports `X-Process-Time-Ms`.
- **Rate Limiting (`RateLimitMiddleware`)**: Sliding-window per-IP enforcement (`RATE_LIMIT_EXCEEDED` HTTP `429` with `Retry-After`, `X-RateLimit-Limit`, and `X-RateLimit-Remaining`). Stricter quotas protect `/api/v1/auth/*`.
- **CSRF Double-Submit (`CSRFProtectionMiddleware`)**: Browser mutations bearing session/CSRF cookies require `X-CSRF-Token`; Bearer-authenticated API calls are exempt cleanly.
- **Idempotency (`Idempotency-Key`)**: Payment initiation and replay-sensitive endpoints accept `Idempotency-Key` headers to guarantee deterministic single execution.

## Financial Precision & Envelopes

- **Strict `Decimal` Monetary Fields**: JSON raw floating-point numbers (`12.34`) on monetary fields are rejected with HTTP `422`. Pass exact decimal strings (`"12.34"`).
- **Success Envelope (`SuccessResponse[T]`)**: Returns `{ "success": true, "message": "...", "data": ..., "request_id": "..." }`.
- **Error Envelope (`ErrorResponse`)**: Returns `{ "success": false, "error": { "error_code": "...", "message": "...", "details": ..., "request_id": "..." } }`.
- **Pagination (`PaginatedResponse[T]`)**: Offset pagination validates `page >= 1` and `1 <= page_size <= 100`. Cursor pagination helpers live in `backend/app/core/pagination.py`.
