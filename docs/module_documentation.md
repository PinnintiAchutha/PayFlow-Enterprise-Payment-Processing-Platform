# PayFlow Module Documentation

PayFlow is organized as modular domain packages under `backend/app/`, separated cleanly into Pydantic schemas, SQLAlchemy models/repositories, domain services/engines, and FastAPI routers.

## Domain & Platform Modules

| Package | Responsibility & Key Components |
|---|---|
| `app/core/` | Environment settings (`config.py`), enums (`constants.py`), Decimal helpers (`money.py`), correlation/redacted JSON logging (`logging.py`), advisory locks & optimistic retries (`concurrency.py`), cursor pagination (`pagination.py`), TTL/Redis cache (`cache.py`), SQL query profiler (`query_profiler.py`), domain event bus (`event_bus.py`), OpenAPI builder (`openapi.py`), diagnostics & seeder. |
| `app/security/` | bcrypt password rules (`passwords.py`), JWT encode/decode (`jwt.py`), 7-role RBAC matrix (`rbac.py`), FastAPI auth/permission dependencies (`dependencies.py`), API usage quota billing (`quota_billing.py`). |
| `app/middleware/` | Correlation ID (`request_context.py`), HTTP security headers & CSRF (`security_headers.py`), sliding-window rate limiter (`rate_limit.py`), API versioning (`versioning.py`), telemetry persistence (`api_usage.py`), structured exception handler (`error_handler.py`). |
| `app/payments/` | Simulated payment gateway (`service.py`), FX rate triangulation (`fx_engine.py`), tiered pricing & tax (`pricing.py`), batch CSV processor (`batch_processor.py`), recurring subscriptions (`subscriptions.py`), hosted checkout & 3DS2 (`checkout_session.py`), marketplace split escrow (`escrow.py`), tokenized vault (`vault.py`), acquirer smart router (`acquirer_router.py`), hosted payment links (`payment_links.py`), HTML/JSON receipts (`receipts.py`). |
| `app/transactions/` | Multi-criteria transaction search/filtering (`service.py`), formula-safe CSV/JSON exports (`exporter.py`). |
| `app/refunds/` | Full/partial refund workflow (`service.py`) and BNPL/installment prorated refund scheduling (`installments.py`). |
| `app/wallets/` | Optimistic-locked virtual wallets (`service.py`), daily/monthly velocity vaults (`vault_rules.py`), cross-currency FX quote lock & atomic conversion (`multi_currency_converter.py`). |
| `app/ledger/` | Double-entry Chart of Accounts & balanced journals (`services/ledger_service.py`), Trial Balance, Income Statement & Balance Sheet (`statements.py`), accounting invariant checker (`invariants.py`), FX period revaluation (`fx_revaluation.py`), merchant subledger (`subledger.py`), GAAP period-close locking (`period_close.py`), intercompany consolidation eliminations (`intercompany_elim.py`). |
| `app/fraud/` | Velocity/amount/geo rule scoring (`service.py`), SLA breach monitor (`sla_monitor.py`), chargeback evidence compiler (`evidence_compiler.py`), device/entity link graph (`device_graph.py`), representment arbitration (`arbitration.py`), Visa/Mastercard chargeback tier monitoring (`chargeback_analytics.py`), dispute workflow (`disputes.py`). |
| `app/merchants/` | Merchant onboarding & KYB/KYC workflow (`service.py`, `onboarding_wizard.py`), risk underwriting & reserve policy (`tier_underwriting.py`). |
| `app/settlements/` | Batch payouts (`service.py`), hold/rolling reserve manager (`hold_manager.py`), NACHA ACH / Fedwire clearing file generator (`clearing_files.py`), hub-and-spoke zero-balance sweep (`treasury_sweep.py`), settlement liquidity forecaster. |
| `app/reconciliation/` | Automated gateway matching (`service.py`), 3-way order/gateway/bank matcher (`three_way_matcher.py`), BAI2 & SWIFT MT940 bank statement parser (`statement_parser.py`), ISO 20022 `pain.001` & `camt.053` XML exporter (`iso20022_exporter.py`). |
| `app/notifications/` | In-app notifications (`service.py`), HMAC webhook dispatcher (`webhook_dispatcher.py`), webhook DLQ & replay (`dlq.py`), notification channel router (`channel_router.py`). |
| `app/analytics/` | Executive metrics, ReportLab PDF & CSV exports (`reports/service.py`), scheduled reports (`scheduled_reports.py`), merchant cohort retention (`cohort_engine.py`), 1099-K annual tax calculator (`tax_reporting.py`), settlement receivable aging & DSO (`settlement_aging.py`). |
| `app/audit/` | Immutable hash-chained audit logs (`service.py`), KYC/AML screening (`kyc_screening.py`), dual-control maker-checker governance (`dual_control.py`), GDPR erasure/export (`gdpr_compliance.py`). |
| `app/sdk/`, `app/cli/`, `app/simulation/`, `app/web/` | Typed HTTPX SDK (`PayFlowClient`) & sandbox harness, administrative CLI (`payflow-cli`), deterministic financial workload simulator & micro-benchmark suite, and Jinja2 + Bootstrap 5 web portal (`13` routes). |
