# Changelog

All notable changes to PayFlow are documented in this file.

## [Unreleased]

### Added
- **Phase 1 (Architecture & Foundation)**:
  - Environment-driven Pydantic Settings, domain enums, and structured JSON/text logging with redaction.
  - Centralized `PayFlowError` exception hierarchy, standardized API envelopes, and correlation middleware.
  - Decimal-safe `Money` engine, prefixed reference generators, idempotency hashing, and PII masking helpers.
  - SQLAlchemy engine/session factory, `BaseRepository`, `BaseService`, FastAPI app factory, and health/readiness endpoints.
  - Docker container definitions and initial architecture/installation documentation.
