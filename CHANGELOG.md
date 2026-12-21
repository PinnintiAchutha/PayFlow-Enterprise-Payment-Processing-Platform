# Changelog

All notable changes to PayFlow are documented in this file.

## [Unreleased]

### Added
- **Phases 13–15 (Admin, Merchant & Customer Dashboards + Enterprise Bootstrap 5 UI)**:
  - `DashboardService` and `/api/v1/dashboards/{admin,merchant,customer}` endpoints with strict RBAC scoping.
  - Complete responsive HTML5/CSS3/Bootstrap 5/Chart.js frontend served via FastAPI Jinja2 templates across `/login`, `/register`, `/admin`, `/merchant`, `/customer`, `/payments`, `/transactions`, `/refunds`, `/wallets`, `/fraud`, `/settlements`, `/analytics`, and `/settings`.
  - Shared `PayFlow` browser API client (`api.js`, `auth.js`, `dashboards.js`, `operations.js`) with pagination, search/filters, CSV/JSON downloads, notification badge dropdown, and form feedback toasts.
- **Phase 16 (Notification System)**:
  - `NotificationRepository` with filtered pagination, unread badge counting, and bulk mark-read queries.
  - `NotificationService` & message templates hooked automatically into `PaymentService`, `RefundService`, and `SettlementService`.
  - `/api/v1/notifications/*` endpoints (`list`, `unread-count`, `read`, `read-all`, `archive`, admin `send`) and integration tests.
- **Phase 12 (Reconciliation Engine)**:
  - `ReconciliationBatchRepository` and `ReconciliationRecordRepository` querying period transactions and unresolved discrepancies.
  - `ReconciliationMatcher` & `ReconciliationService` comparing internal records against gateway snapshots, flagging `amount_mismatch`, `status_mismatch`, `missing_in_gateway`, and `missing_internally`, and resolving discrepancies cleanly.
  - `/api/v1/reconciliation/*` endpoints and integration tests.
- **Phase 11 (Settlement Processing)**:
  - `SettlementRepository` and `SettlementItemRepository` selecting eligible unsettled completed payment and refund transactions without double-batching.
  - `SettlementService` calculating net payouts (`gross - fees - refunds`), simulating payout execution, handling bounded retries, cancelling/releasing batches, and posting `LedgerService` settlement clearing journals.
  - `/api/v1/settlements/*` endpoints with merchant ownership scoping and integration tests.
- **Phase 10 (Fraud Detection & Risk Management)**:
  - `FraudRuleEngine` with 9 deterministic risk scoring rules (`HighAmountRule`, `VelocitySpikeRule`, `RepeatedFailureBurstRule`, `GeoCountryMismatchRule`, `NewAccountHighValueRule`, `HighRiskMerchantCategoryRule`, `RoundAmountStructuringRule`, `RefundAbuseHistoryRule`, `OffHoursHighValueRule`).
  - `FraudAlertRepository` and `FraudService` supporting behavioral signal extraction, alert escalation, analyst assignment, resolution validation, and risk disposition reporting.
  - `/api/v1/fraud/*` endpoints and automatic `PaymentService` fraud blocking/review hooks.
- **Phase 9 (Ledger & Accounting Engine)**:
  - `LedgerAccountRepository` and `LedgerEntryRepository` with accounting normal-balance rules.
  - `LedgerService` enforcing balanced double-entry journals and trial balance verification.
  - `/api/v1/ledger/*` endpoints and automatic journal posting hooks in `PaymentService` and `RefundService`.
- **Phase 8 (Wallet Management)**:
  - `WalletRepository` with optimistic row-version locking (`version`) preventing double-spending.
  - `WalletService` supporting atomic credit/debit, peer-to-peer transfers, 24h/30d limit checks, freeze controls, and statements.
  - `/api/v1/wallets/*` REST endpoints and integration tests.
- **Phase 7 (Refund Processing)**:
  - `RefundService` enforcing cumulative refundable limits, partial/full refunds, and payment state transitions.
  - Finance/merchant approval & rejection workflow and refund summary reporting.
  - `/api/v1/refunds/*` REST endpoints and integration tests.
- **Phase 6 (Transaction Management)**:
  - `TransactionService` with role-scoped search, multi-criteria filtering, status transitions, and decimal-safe summaries.
  - `TransactionExporter` generating formula-safe CSV and structured JSON downloads.
  - `/api/v1/transactions/*` REST endpoints and integration tests.
- **Phase 5 (Payment Processing Engine)**:
  - Internal `SimulatedPaymentGateway` with deterministic QA hooks and HMAC signature verification.
  - `PaymentStateMachine` enforcing lifecycle transitions and `IdempotencyService` preventing duplicate charges.
  - `PaymentService` and `/api/v1/payments/*` endpoints for initiation, capture, cancellation, and history.
- **Phase 4 (Database Models & Migrations)**:
  - Complete 26-table normalized relational schema across wallets, payments, transactions, refunds, double-entry ledger, fraud alerts, settlements, reconciliation, notifications, and hash-chained audit logs.
  - Alembic configuration (`alembic.ini`, `migrations/env.py`) and initial schema revision verified via upgrade/downgrade tests.
  - Idempotent `EnterpriseSeeder` and `scripts/seed_data.py` CLI.
- **Phase 3 (User & Merchant Management)**:
  - Normalized `Customer`, `Merchant`, `MerchantVerificationReview`, and `APIClient` models and schemas.
  - `UserProfileService` with customer auto-provisioning, billing preferences, and admin activation controls.
  - `MerchantService` with business onboarding, KYC submission/review workflow, and payout masking.
  - `APIClientService` and `/api/v1/api-clients/*` endpoints with hashed keys, rotation, and revocation.
- **Phase 2 (Authentication & Authorization)**:
  - Bcrypt password policy, typed JWT access/refresh/verification tokens, and RBAC permission catalog.
  - Normalized `Role`, `Permission`, `RolePermission`, `User`, `UserRoleAssignment`, and `UserSession` models.
  - `AuthService` with registration, verification, failed-login lockout, refresh token replay detection, and logout revocation.
  - FastAPI `/api/v1/auth/*` endpoints and integration security test suites.
- **Phase 1 (Architecture & Foundation)**:
  - Environment-driven Pydantic Settings, domain enums, and structured JSON/text logging with redaction.
  - Centralized `PayFlowError` exception hierarchy, standardized API envelopes, and correlation middleware.
  - Decimal-safe `Money` engine, prefixed reference generators, idempotency hashing, and PII masking helpers.
  - SQLAlchemy engine/session factory, `BaseRepository`, `BaseService`, FastAPI app factory, and health/readiness endpoints.
  - Docker container definitions and initial architecture/installation documentation.
