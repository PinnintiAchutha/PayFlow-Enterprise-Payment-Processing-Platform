# PayFlow API Endpoint Catalog

Generated from OpenAPI spec **PayFlow Enterprise Payment Processing Platform** (version `0.1.0`).

## Authentication & RBAC

| Method | Path | Summary | Auth |
|---|---|---|---|
| `POST` | `/api/v1/auth/change-password` | Change Password | HTTPBearer |
| `POST` | `/api/v1/auth/login` | Login | Public |
| `POST` | `/api/v1/auth/logout` | Logout | HTTPBearer |
| `GET` | `/api/v1/auth/me` | Get Me | HTTPBearer |
| `POST` | `/api/v1/auth/refresh` | Refresh Tokens | Public |
| `POST` | `/api/v1/auth/register` | Register | Public |
| `GET` | `/api/v1/auth/sessions` | List My Sessions | HTTPBearer |
| `POST` | `/api/v1/auth/users/{user_id}/roles` | Assign User Role | HTTPBearer |
| `POST` | `/api/v1/auth/verify` | Verify Account | Public |

## Dashboards

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/dashboards/admin` | Get Admin Dashboard | HTTPBearer |
| `GET` | `/api/v1/dashboards/customer` | Get Customer Dashboard | HTTPBearer |
| `GET` | `/api/v1/dashboards/merchant` | Get Merchant Dashboard | HTTPBearer |

## Developer & API Clients

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/api-clients` | List Api Clients | HTTPBearer |
| `POST` | `/api/v1/api-clients` | Create Api Client | HTTPBearer |
| `DELETE` | `/api/v1/api-clients/{client_id}` | Revoke Api Client | HTTPBearer |
| `POST` | `/api/v1/api-clients/{client_id}/rotate` | Rotate Api Client Key | HTTPBearer |

## Disputes & Chargebacks

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/disputes` | List Disputes | HTTPBearer |
| `POST` | `/api/v1/disputes` | Open Dispute | HTTPBearer |
| `GET` | `/api/v1/disputes/merchants/{merchant_id}/ratio` | Get Merchant Dispute Ratio | HTTPBearer |
| `POST` | `/api/v1/disputes/{dispute_reference}/evidence` | Submit Dispute Evidence | HTTPBearer |
| `POST` | `/api/v1/disputes/{dispute_reference}/resolve` | Resolve Dispute | HTTPBearer |

## Dual-Control Governance

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/governance/requests` | List Dual Control Requests | HTTPBearer |
| `POST` | `/api/v1/governance/requests` | Submit Dual Control Request | HTTPBearer |
| `POST` | `/api/v1/governance/requests/{request_reference}/cancel` | Cancel Dual Control Request | HTTPBearer |
| `POST` | `/api/v1/governance/requests/{request_reference}/execute` | Execute Dual Control Request | HTTPBearer |
| `POST` | `/api/v1/governance/requests/{request_reference}/vote` | Vote Dual Control Request | HTTPBearer |

## Fraud Detection & Risk

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/fraud/alerts` | List Fraud Alerts | HTTPBearer |
| `GET` | `/api/v1/fraud/alerts/{alert_id}` | Get Fraud Alert | HTTPBearer |
| `POST` | `/api/v1/fraud/alerts/{alert_id}/assign` | Assign Fraud Alert | HTTPBearer |
| `POST` | `/api/v1/fraud/alerts/{alert_id}/transition` | Transition Fraud Alert | HTTPBearer |
| `POST` | `/api/v1/fraud/evaluate` | Evaluate Risk | HTTPBearer |
| `GET` | `/api/v1/fraud/report` | Get Risk Report | HTTPBearer |

## Hosted Payment Links

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/payment-links` | List Payment Links | HTTPBearer |
| `POST` | `/api/v1/payment-links` | Create Payment Link | HTTPBearer |
| `POST` | `/api/v1/payment-links/{link_reference}/deactivate` | Deactivate Payment Link | HTTPBearer |
| `POST` | `/api/v1/payment-links/{link_reference}/redeem` | Redeem Payment Link | HTTPBearer |

## Ledger & Accounting

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/ledger/accounts` | List Ledger Accounts | HTTPBearer |
| `POST` | `/api/v1/ledger/accounts` | Create Ledger Account | HTTPBearer |
| `GET` | `/api/v1/ledger/entries` | List Ledger Entries | HTTPBearer |
| `POST` | `/api/v1/ledger/journals` | Post Manual Journal | HTTPBearer |
| `GET` | `/api/v1/ledger/statements/balance-sheet` | Get Balance Sheet | HTTPBearer |
| `GET` | `/api/v1/ledger/statements/income-statement` | Get Income Statement | HTTPBearer |
| `GET` | `/api/v1/ledger/statements/verify-invariants` | Verify Accounting Invariants | HTTPBearer |
| `GET` | `/api/v1/ledger/trial-balance` | Get Trial Balance | HTTPBearer |

## Marketplace Escrow & Splits

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/escrow/recipients/{merchant_id}/balance` | Get Recipient Escrow Balance | HTTPBearer |
| `GET` | `/api/v1/escrow/split-orders` | List Split Escrow Orders | HTTPBearer |
| `POST` | `/api/v1/escrow/split-orders` | Create Split Escrow Order | HTTPBearer |
| `GET` | `/api/v1/escrow/split-orders/{escrow_reference}` | Get Split Escrow Order | HTTPBearer |
| `POST` | `/api/v1/escrow/split-orders/{escrow_reference}/clawback` | Clawback Escrow Order | HTTPBearer |
| `POST` | `/api/v1/escrow/split-orders/{escrow_reference}/freeze` | Freeze Escrow Order | HTTPBearer |
| `POST` | `/api/v1/escrow/split-orders/{escrow_reference}/release` | Release Escrow Order | HTTPBearer |
| `POST` | `/api/v1/escrow/split-orders/{escrow_reference}/unfreeze` | Unfreeze Escrow Order | HTTPBearer |

## Merchant Management

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/merchants` | List Merchants | HTTPBearer |
| `POST` | `/api/v1/merchants` | Register Merchant | HTTPBearer |
| `POST` | `/api/v1/merchants/compliance-screen` | Run Merchant Compliance Screen | HTTPBearer |
| `GET` | `/api/v1/merchants/{merchant_id}` | Get Merchant | HTTPBearer |
| `PATCH` | `/api/v1/merchants/{merchant_id}` | Update Merchant | HTTPBearer |
| `POST` | `/api/v1/merchants/{merchant_id}/verification/review` | Review Merchant Verification | HTTPBearer |
| `GET` | `/api/v1/merchants/{merchant_id}/verification/reviews` | List Merchant Verification Reviews | HTTPBearer |
| `POST` | `/api/v1/merchants/{merchant_id}/verification/submit` | Submit Merchant Verification | HTTPBearer |

## Notification Management

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/notifications` | List Notifications | HTTPBearer |
| `POST` | `/api/v1/notifications/read-all` | Mark All Notifications Read | HTTPBearer |
| `POST` | `/api/v1/notifications/send` | Send Notification | HTTPBearer |
| `GET` | `/api/v1/notifications/unread-count` | Get Unread Count | HTTPBearer |
| `POST` | `/api/v1/notifications/{notification_id}/archive` | Archive Notification | HTTPBearer |
| `POST` | `/api/v1/notifications/{notification_id}/read` | Mark Notification Read | HTTPBearer |

## Payment Processing

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/payments` | List Payments | HTTPBearer |
| `POST` | `/api/v1/payments` | Initiate Payment | HTTPBearer |
| `POST` | `/api/v1/payments/batch` | Process Payment Batch Csv | HTTPBearer |
| `POST` | `/api/v1/payments/fx-quote` | Generate Fx Quote | HTTPBearer |
| `GET` | `/api/v1/payments/{payment_id}` | Get Payment | HTTPBearer |
| `POST` | `/api/v1/payments/{payment_id}/cancel` | Cancel Payment | HTTPBearer |
| `POST` | `/api/v1/payments/{payment_id}/capture` | Capture Payment | HTTPBearer |

## Platform Operations

| Method | Path | Summary | Auth |
|---|---|---|---|
| `POST` | `/api/v1/ops/cache/invalidate` | Invalidate Cache | HTTPBearer |
| `GET` | `/api/v1/ops/cache/stats` | Cache Stats | HTTPBearer |
| `GET` | `/api/v1/ops/diagnostics` | Get System Diagnostics | HTTPBearer |
| `GET` | `/api/v1/ops/jobs/history` | List Job History | HTTPBearer |
| `POST` | `/api/v1/ops/jobs/reconciliation-sweep` | Trigger Reconciliation Sweep | HTTPBearer |
| `POST` | `/api/v1/ops/jobs/retention-sweep` | Trigger Retention Sweep | HTTPBearer |
| `POST` | `/api/v1/ops/jobs/settlement-sweep` | Trigger Settlement Sweep | HTTPBearer |
| `GET` | `/api/v1/ops/programmatic/ping` | Programmatic Api Key Ping | Public |
| `POST` | `/api/v1/ops/webhooks/test-sign` | Test Sign Webhook | HTTPBearer |

## Reconciliation Engine

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/reconciliation/batches` | List Reconciliation Batches | HTTPBearer |
| `GET` | `/api/v1/reconciliation/batches/{batch_id}` | Get Reconciliation Batch | HTTPBearer |
| `GET` | `/api/v1/reconciliation/records` | List Reconciliation Records | HTTPBearer |
| `POST` | `/api/v1/reconciliation/records/{record_id}/resolve` | Resolve Reconciliation Record | HTTPBearer |
| `POST` | `/api/v1/reconciliation/run` | Run Reconciliation | HTTPBearer |
| `GET` | `/api/v1/reconciliation/summary` | Get Reconciliation Summary | HTTPBearer |

## Refund Management

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/refunds` | List Refunds | HTTPBearer |
| `POST` | `/api/v1/refunds` | Create Refund | HTTPBearer |
| `GET` | `/api/v1/refunds/report` | Get Refund Report | HTTPBearer |
| `GET` | `/api/v1/refunds/{refund_id}` | Get Refund | HTTPBearer |
| `POST` | `/api/v1/refunds/{refund_id}/review` | Review Refund | HTTPBearer |

## Reporting & Analytics

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/reports/daily` | Get Daily Report | HTTPBearer |
| `GET` | `/api/v1/reports/merchants` | Get Merchant Performance | HTTPBearer |
| `GET` | `/api/v1/reports/merchants/export` | Export Merchant Performance | HTTPBearer |
| `GET` | `/api/v1/reports/monthly` | Get Monthly Report | HTTPBearer |
| `GET` | `/api/v1/reports/refunds` | Get Refund Analytics | HTTPBearer |
| `GET` | `/api/v1/reports/success-rate` | Get Success Rate Analytics | HTTPBearer |
| `GET` | `/api/v1/reports/summary/export` | Export Executive Summary | HTTPBearer |

## Risk Analytics & Multi-Currency Wallets

| Method | Path | Summary | Auth |
|---|---|---|---|
| `POST` | `/api/v1/analytics/settlement-aging` | Compute Settlement Aging | HTTPBearer |
| `POST` | `/api/v1/fraud/chargeback-monitoring` | Evaluate Chargeback Monitoring | HTTPBearer |
| `POST` | `/api/v1/merchants/underwriting-score` | Score Merchant Underwriting | HTTPBearer |
| `POST` | `/api/v1/wallets/fx-quote-execute` | Execute Wallet Fx Quote | HTTPBearer |
| `POST` | `/api/v1/wallets/fx-quote-lock` | Lock Wallet Fx Quote | HTTPBearer |

## Security & Audit Management

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/audit/api-usage` | List Api Usage Logs | HTTPBearer |
| `GET` | `/api/v1/audit/api-usage/summary` | Get Api Usage Summary | HTTPBearer |
| `GET` | `/api/v1/audit/login-history` | Get Login History | HTTPBearer |
| `GET` | `/api/v1/audit/logs` | List Audit Logs | HTTPBearer |
| `GET` | `/api/v1/audit/permission-changes` | Get Permission Changes | HTTPBearer |
| `POST` | `/api/v1/audit/retention/purge` | Purge Expired Audit Logs | HTTPBearer |
| `GET` | `/api/v1/audit/verify-chain` | Verify Audit Chain | HTTPBearer |

## Settlement Processing

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/settlements` | List Settlements | HTTPBearer |
| `GET` | `/api/v1/settlements/liquidity-forecast` | Get Liquidity Forecast | HTTPBearer |
| `POST` | `/api/v1/settlements/schedule` | Schedule Settlement | HTTPBearer |
| `GET` | `/api/v1/settlements/summary` | Get Settlement Summary | HTTPBearer |
| `GET` | `/api/v1/settlements/{settlement_id}` | Get Settlement | HTTPBearer |
| `POST` | `/api/v1/settlements/{settlement_id}/cancel` | Cancel Settlement | HTTPBearer |
| `POST` | `/api/v1/settlements/{settlement_id}/execute` | Execute Settlement | HTTPBearer |
| `POST` | `/api/v1/settlements/{settlement_id}/retry` | Retry Settlement | HTTPBearer |

## System Health

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/health` | Health Check | Public |
| `GET` | `/api/v1/ready` | Readiness Check | Public |
| `GET` | `/health` | Health Check | Public |
| `GET` | `/ready` | Readiness Check | Public |

## Transaction Management

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/transactions` | List Transactions | HTTPBearer |
| `POST` | `/api/v1/transactions` | Create Adjustment Transaction | HTTPBearer |
| `GET` | `/api/v1/transactions/export` | Export Transactions | HTTPBearer |
| `GET` | `/api/v1/transactions/summary` | Get Transaction Summary | HTTPBearer |
| `GET` | `/api/v1/transactions/{transaction_id}` | Get Transaction | HTTPBearer |
| `PATCH` | `/api/v1/transactions/{transaction_id}/status` | Update Transaction Status | HTTPBearer |

## Treasury & Checkout Operations

| Method | Path | Summary | Auth |
|---|---|---|---|
| `POST` | `/api/v1/ledger/periods` | Open Accounting Period | HTTPBearer |
| `GET` | `/api/v1/ledger/periods/{period_code}` | Get Accounting Period | HTTPBearer |
| `POST` | `/api/v1/ledger/periods/{period_code}/tasks/{task_name}` | Complete Period Close Task | HTTPBearer |
| `POST` | `/api/v1/ledger/periods/{period_code}/transition` | Transition Accounting Period | HTTPBearer |
| `POST` | `/api/v1/payments/checkout-sessions` | Create Checkout Session | HTTPBearer |
| `POST` | `/api/v1/payments/checkout-sessions/{session_reference}/3ds/start` | Start Checkout 3Ds | HTTPBearer |
| `POST` | `/api/v1/payments/checkout-sessions/{session_reference}/3ds/verify` | Verify Checkout 3Ds | HTTPBearer |
| `POST` | `/api/v1/payments/checkout-sessions/{session_reference}/complete` | Complete Checkout Session | HTTPBearer |
| `POST` | `/api/v1/reconciliation/statements/parse` | Parse Bank Statement | HTTPBearer |
| `POST` | `/api/v1/settlements/treasury-sweep` | Run Treasury Sweep | HTTPBearer |

## Users & Customer Profiles

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/users` | List Users | HTTPBearer |
| `GET` | `/api/v1/users/customer` | Get My Customer Profile | HTTPBearer |
| `PATCH` | `/api/v1/users/customer` | Update My Customer Profile | HTTPBearer |
| `PATCH` | `/api/v1/users/profile` | Update My Profile | HTTPBearer |
| `PATCH` | `/api/v1/users/{user_id}/status` | Update User Status | HTTPBearer |

## Wallet Management

| Method | Path | Summary | Auth |
|---|---|---|---|
| `GET` | `/api/v1/wallets` | List Wallets | HTTPBearer |
| `POST` | `/api/v1/wallets` | Create Wallet | HTTPBearer |
| `POST` | `/api/v1/wallets/transfer` | Transfer Funds | HTTPBearer |
| `GET` | `/api/v1/wallets/{wallet_id}` | Get Wallet | HTTPBearer |
| `POST` | `/api/v1/wallets/{wallet_id}/credit` | Credit Wallet | HTTPBearer |
| `POST` | `/api/v1/wallets/{wallet_id}/debit` | Debit Wallet | HTTPBearer |
| `PATCH` | `/api/v1/wallets/{wallet_id}/limits` | Update Wallet Limits | HTTPBearer |
| `GET` | `/api/v1/wallets/{wallet_id}/statement` | Get Wallet Statement | HTTPBearer |
| `PATCH` | `/api/v1/wallets/{wallet_id}/status` | Update Wallet Status | HTTPBearer |
| `GET` | `/api/v1/wallets/{wallet_id}/transactions` | List Wallet Transactions | HTTPBearer |

## Webhooks & Event Delivery

| Method | Path | Summary | Auth |
|---|---|---|---|
| `POST` | `/api/v1/webhooks/deliveries/{delivery_reference}/attempt` | Record Delivery Attempt | HTTPBearer |
| `GET` | `/api/v1/webhooks/dlq` | List Dead Letter Deliveries | HTTPBearer |
| `POST` | `/api/v1/webhooks/dlq/{delivery_reference}/replay` | Replay Dead Letter Delivery | HTTPBearer |
| `POST` | `/api/v1/webhooks/events/dispatch` | Enqueue Webhook Event | HTTPBearer |
| `GET` | `/api/v1/webhooks/subscriptions` | List Webhook Subscriptions | HTTPBearer |
| `POST` | `/api/v1/webhooks/subscriptions` | Register Webhook Subscription | HTTPBearer |
| `POST` | `/api/v1/webhooks/subscriptions/{subscription_reference}/rotate-secret` | Rotate Webhook Secret | HTTPBearer |
