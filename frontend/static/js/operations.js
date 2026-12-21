/**
 * Interactive controllers for Payments, Transactions, Refunds, Wallets, Fraud,
 * Settlements/Reconciliation, Analytics, and Account Settings pages.
 */
document.addEventListener("DOMContentLoaded", () => {
  const { request, formatMoney, statusBadge, escapeHtml, showToast, getUserProfile } =
    window.PayFlow;

  async function downloadBlob(url, filename) {
    const res = await request(url, { rawResponse: true });
    const blob = await res.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(link.href);
  }

  function initPaymentsPage() {
    const root = document.getElementById("payments-page-root");
    if (!root) return;
    let page = 1;
    let totalPages = 1;

    async function loadPayments() {
      const status = document.getElementById("pay-filter-status").value;
      const qs = new URLSearchParams({ page: String(page), page_size: "10" });
      if (status) qs.set("status", status);
      try {
        const res = await request(`/api/v1/payments?${qs.toString()}`);
        const tbody = document.getElementById("pay-table-body");
        totalPages = Math.max(1, res.meta?.total_pages || 1);
        document.getElementById("pay-page-info").textContent = `Page ${page} of ${totalPages} (${res.meta?.total_items || 0} total)`;

        tbody.innerHTML = res.items.length
          ? res.items
              .map(
                (p) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(p.payment_reference)}</td>
                  <td class="small font-monospace text-muted">${escapeHtml(p.id.slice(0, 8))}...</td>
                  <td class="small fw-semibold">${formatMoney(p.amount, p.currency)}</td>
                  <td class="small text-muted">${formatMoney(p.fee_amount, p.currency)}</td>
                  <td class="small">${escapeHtml(p.payment_method)}</td>
                  <td>${statusBadge(p.status)}</td>
                  <td class="text-end">
                    ${p.status === "authorized" ? `<button class="btn btn-success btn-sm py-0 px-2 pf-pay-cap" data-id="${escapeHtml(p.id)}">Capture</button> <button class="btn btn-outline-danger btn-sm py-0 px-2 pf-pay-can" data-id="${escapeHtml(p.id)}">Cancel</button>` : '<span class="small text-muted">-</span>'}
                  </td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="7" class="text-muted small">No payments found.</td></tr>';

        tbody.querySelectorAll(".pf-pay-cap").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/payments/${btn.dataset.id}/capture`, { method: "POST", body: {} });
            showToast("Payment captured.");
            loadPayments();
          });
        });
        tbody.querySelectorAll(".pf-pay-can").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/payments/${btn.dataset.id}/cancel`, {
              method: "POST",
              body: { reason: "Cancelled from Payments Console" },
            });
            showToast("Payment cancelled.", "warning");
            loadPayments();
          });
        });
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("pay-create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const headers = {};
      const idem = document.getElementById("pay-idempotency").value.trim();
      if (idem) headers["Idempotency-Key"] = idem;
      const simOutcome = document.getElementById("pay-sim-outcome").value || null;
      try {
        await request("/api/v1/payments", {
          method: "POST",
          headers,
          body: {
            merchant_id: document.getElementById("pay-merchant-id").value.trim(),
            amount: document.getElementById("pay-amount").value,
            currency: document.getElementById("pay-currency").value,
            payment_method: document.getElementById("pay-method").value,
            simulated_token: document.getElementById("pay-token").value.trim(),
            auto_capture: document.getElementById("pay-auto-capture").value === "true",
            simulate_outcome: simOutcome,
            description: document.getElementById("pay-description").value.trim() || null,
          },
        });
        showToast("Payment initiated.");
        loadPayments();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("pay-refresh-btn")?.addEventListener("click", () => {
      page = 1;
      loadPayments();
    });
    document.getElementById("pay-prev-btn")?.addEventListener("click", () => {
      if (page > 1) {
        page -= 1;
        loadPayments();
      }
    });
    document.getElementById("pay-next-btn")?.addEventListener("click", () => {
      if (page < totalPages) {
        page += 1;
        loadPayments();
      }
    });
    loadPayments();
  }

  function initTransactionsPage() {
    const root = document.getElementById("transactions-page-root");
    if (!root) return;
    let page = 1;
    let totalPages = 1;

    function buildQuery() {
      const qs = new URLSearchParams({ page: String(page), page_size: "12" });
      const q = document.getElementById("txn-search-query").value.trim();
      const t = document.getElementById("txn-type-filter").value;
      const s = document.getElementById("txn-status-filter").value;
      if (q) qs.set("query", q);
      if (t) qs.set("transaction_type", t);
      if (s) qs.set("status", s);
      return qs;
    }

    async function loadTransactions() {
      try {
        const qs = buildQuery();
        const [listRes, sumRes] = await Promise.all([
          request(`/api/v1/transactions?${qs.toString()}`),
          request("/api/v1/transactions/summary"),
        ]);
        const sum = sumRes.data;
        document.getElementById("txn-total-vol").textContent = formatMoney(sum.total_gross_amount);
        document.getElementById("txn-total-fees").textContent = formatMoney(sum.total_fee_amount);
        document.getElementById("txn-total-count").textContent = sum.total_count;

        totalPages = Math.max(1, listRes.meta?.total_pages || 1);
        document.getElementById("txn-page-info").textContent = `Page ${page} of ${totalPages}`;
        const tbody = document.getElementById("txn-table-body");
        tbody.innerHTML = listRes.items.length
          ? listRes.items
              .map(
                (t) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(t.transaction_reference)}</td>
                  <td class="small">${escapeHtml(t.transaction_type)}</td>
                  <td class="small">${formatMoney(t.amount, t.currency)}</td>
                  <td class="small text-muted">${formatMoney(t.fee_amount, t.currency)}</td>
                  <td class="small fw-semibold">${formatMoney(t.net_amount, t.currency)}</td>
                  <td>${statusBadge(t.reconciliation_status)}</td>
                  <td class="small">${t.settled ? "Yes" : "No"}</td>
                  <td>${statusBadge(t.status)}</td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="8" class="text-muted small">No transactions found.</td></tr>';
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("txn-filter-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      page = 1;
      loadTransactions();
    });
    document.getElementById("txn-prev-btn")?.addEventListener("click", () => {
      if (page > 1) {
        page -= 1;
        loadTransactions();
      }
    });
    document.getElementById("txn-next-btn")?.addEventListener("click", () => {
      if (page < totalPages) {
        page += 1;
        loadTransactions();
      }
    });
    document.getElementById("txn-export-csv-btn")?.addEventListener("click", () => {
      downloadBlob("/api/v1/transactions/export?format=csv", "payflow_transactions.csv").catch((err) =>
        showToast(err.message, "danger")
      );
    });
    document.getElementById("txn-export-json-btn")?.addEventListener("click", () => {
      downloadBlob("/api/v1/transactions/export?format=json", "payflow_transactions.json").catch((err) =>
        showToast(err.message, "danger")
      );
    });

    loadTransactions();
  }

  function initRefundsPage() {
    const root = document.getElementById("refunds-page-root");
    if (!root) return;

    async function loadRefunds() {
      try {
        const res = await request("/api/v1/refunds?page=1&page_size=20");
        const tbody = document.getElementById("ref-table-body");
        tbody.innerHTML = res.items.length
          ? res.items
              .map(
                (r) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(r.refund_reference)}</td>
                  <td class="small font-monospace text-muted">${escapeHtml(r.payment_id.slice(0, 8))}...</td>
                  <td class="small fw-semibold">${formatMoney(r.amount, r.currency)}</td>
                  <td class="small">${r.is_partial ? "Partial" : "Full"}</td>
                  <td>${statusBadge(r.status)}</td>
                  <td class="small text-muted">${escapeHtml(r.reason)}</td>
                  <td class="text-end">
                    ${r.status === "requested" ? `<button class="btn btn-success btn-sm py-0 px-2 pf-ref-app" data-id="${escapeHtml(r.id)}">Approve</button> <button class="btn btn-outline-danger btn-sm py-0 px-2 pf-ref-rej" data-id="${escapeHtml(r.id)}">Reject</button>` : "-"}
                  </td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="7" class="text-muted small">No refunds recorded.</td></tr>';

        tbody.querySelectorAll(".pf-ref-app").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/refunds/${btn.dataset.id}/review`, {
              method: "POST",
              body: { decision: "approve", notes: "Approved via Refunds Console" },
            });
            showToast("Refund approved.");
            loadRefunds();
          });
        });
        tbody.querySelectorAll(".pf-ref-rej").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/refunds/${btn.dataset.id}/review`, {
              method: "POST",
              body: { decision: "reject", notes: "Rejected via Refunds Console" },
            });
            showToast("Refund rejected.", "warning");
            loadRefunds();
          });
        });
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("ref-create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const amtVal = document.getElementById("ref-amount").value;
      try {
        await request("/api/v1/refunds", {
          method: "POST",
          body: {
            payment_id: document.getElementById("ref-payment-id").value.trim(),
            amount: amtVal ? amtVal : null,
            reason: document.getElementById("ref-reason").value.trim(),
          },
        });
        showToast("Refund created.");
        loadRefunds();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });
    document.getElementById("ref-refresh-btn")?.addEventListener("click", loadRefunds);
    loadRefunds();
  }

  function initWalletsPage() {
    const root = document.getElementById("wallets-page-root");
    if (!root) return;

    async function loadWallets() {
      try {
        const res = await request("/api/v1/wallets?page=1&page_size=20");
        const tbody = document.getElementById("wal-table-body");
        tbody.innerHTML = res.items.length
          ? res.items
              .map(
                (w) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(w.wallet_reference)}</td>
                  <td class="small font-monospace text-muted">${escapeHtml(w.id)}</td>
                  <td class="small">${escapeHtml(w.currency)}</td>
                  <td class="small fw-bold">${formatMoney(w.available_balance, w.currency)}</td>
                  <td>${statusBadge(w.status)}</td>
                  <td class="text-end text-nowrap">
                    <button class="btn btn-outline-success btn-sm py-0 px-2 pf-wal-credit" data-id="${escapeHtml(w.id)}">+$50</button>
                    <button class="btn btn-outline-primary btn-sm py-0 px-2 pf-wal-stmt" data-id="${escapeHtml(w.id)}">Statement</button>
                  </td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="6" class="text-muted small">No wallets found.</td></tr>';

        tbody.querySelectorAll(".pf-wal-credit").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/wallets/${btn.dataset.id}/credit`, {
              method: "POST",
              body: { amount: "50.00", description: "Console quick credit" },
            });
            showToast("Wallet credited $50.00.");
            loadWallets();
          });
        });
        tbody.querySelectorAll(".pf-wal-stmt").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const stmt = await request(`/api/v1/wallets/${btn.dataset.id}/statement?days=30`);
            const s = stmt.data;
            document.getElementById("wal-statement-box").innerHTML = `
              <div><strong>${escapeHtml(s.wallet_reference)}</strong> (${escapeHtml(s.currency)}) — Credits: <strong>${formatMoney(s.total_credits, s.currency)}</strong> | Debits: <strong>${formatMoney(s.total_debits, s.currency)}</strong> | Closing: <strong>${formatMoney(s.closing_available_balance, s.currency)}</strong> (${s.entries.length} entries)</div>
            `;
          });
        });
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("wal-create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      await request("/api/v1/wallets", {
        method: "POST",
        body: { currency: document.getElementById("wal-currency").value },
      });
      showToast("Wallet created.");
      loadWallets();
    });

    document.getElementById("wal-transfer-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await request("/api/v1/wallets/transfer", {
          method: "POST",
          body: {
            source_wallet_id: document.getElementById("wt-source-id").value.trim(),
            destination_wallet_id: document.getElementById("wt-dest-id").value.trim(),
            amount: document.getElementById("wt-amount").value,
            description: document.getElementById("wt-desc").value.trim(),
          },
        });
        showToast("Transfer completed.");
        loadWallets();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("wal-refresh-btn")?.addEventListener("click", loadWallets);
    loadWallets();
  }

  function initFraudPage() {
    const root = document.getElementById("fraud-page-root");
    if (!root) return;

    async function loadFraud() {
      const status = document.getElementById("frd-status-filter").value;
      const qs = new URLSearchParams({ page: "1", page_size: "20" });
      if (status) qs.set("status", status);
      try {
        const [alertsRes, repRes] = await Promise.all([
          request(`/api/v1/fraud/alerts?${qs.toString()}`),
          request("/api/v1/fraud/report"),
        ]);
        const r = repRes.data;
        document.getElementById("frd-total").textContent = r.total_alerts;
        document.getElementById("frd-open").textContent = r.open_alerts + r.escalated_alerts;
        document.getElementById("frd-confirmed").textContent = r.confirmed_fraud_alerts;
        document.getElementById("frd-avg-score").textContent = Number(r.average_risk_score).toFixed(2);

        const tbody = document.getElementById("frd-table-body");
        tbody.innerHTML = alertsRes.items.length
          ? alertsRes.items
              .map(
                (a) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(a.alert_reference)}</td>
                  <td class="small fw-bold">${a.risk_score}</td>
                  <td>${statusBadge(a.risk_level)}</td>
                  <td class="small text-muted">${escapeHtml((a.triggered_rules || []).map((x) => x.rule_code).join(", "))}</td>
                  <td>${statusBadge(a.status)}</td>
                  <td class="text-end text-nowrap">
                    <button class="btn btn-outline-danger btn-sm py-0 px-2 pf-frd-confirm" data-id="${escapeHtml(a.id)}">Confirm Fraud</button>
                    <button class="btn btn-outline-success btn-sm py-0 px-2 pf-frd-fp" data-id="${escapeHtml(a.id)}">False Positive</button>
                  </td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="6" class="text-muted small">No alerts in queue.</td></tr>';

        tbody.querySelectorAll(".pf-frd-confirm").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/fraud/alerts/${btn.dataset.id}/transition`, {
              method: "POST",
              body: { target_status: "confirmed_fraud", resolution_notes: "Confirmed via Risk Monitor" },
            });
            showToast("Marked confirmed fraud.", "warning");
            loadFraud();
          });
        });
        tbody.querySelectorAll(".pf-frd-fp").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/fraud/alerts/${btn.dataset.id}/transition`, {
              method: "POST",
              body: { target_status: "false_positive", resolution_notes: "Cleared via Risk Monitor" },
            });
            showToast("Cleared as false positive.");
            loadFraud();
          });
        });
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("frd-eval-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await request("/api/v1/fraud/evaluate", {
          method: "POST",
          body: {
            merchant_id: document.getElementById("frd-merchant-id").value.trim(),
            customer_user_id: document.getElementById("frd-customer-id").value.trim(),
            amount: document.getElementById("frd-amount").value,
            customer_country: document.getElementById("frd-country").value.trim() || null,
            persist_alert: false,
          },
        });
        const ev = res.data;
        document.getElementById("frd-eval-result").textContent = `Score: ${ev.score}/100 (${ev.risk_level}) -> Action: ${ev.recommended_action.toUpperCase()} (${ev.triggered_rules.length} rule matches)`;
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("frd-refresh-btn")?.addEventListener("click", loadFraud);
    loadFraud();
  }

  function initSettlementsPage() {
    const root = document.getElementById("settlements-page-root");
    if (!root) return;

    async function loadTreasury() {
      try {
        const [stlRes, recRes, sumRes] = await Promise.all([
          request("/api/v1/settlements?page=1&page_size=20"),
          request("/api/v1/reconciliation/batches?page=1&page_size=10"),
          request("/api/v1/reconciliation/summary"),
        ]);
        const rs = sumRes.data;
        document.getElementById("recon-summary-text").textContent = `Batches: ${rs.total_batches} | Match Rate: ${Number(rs.match_rate_percent).toFixed(2)}%`;

        const stlBody = document.getElementById("stl-table-body");
        stlBody.innerHTML = stlRes.items.length
          ? stlRes.items
              .map(
                (s) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(s.settlement_reference)}</td>
                  <td class="small">${formatMoney(s.gross_amount, s.currency)}</td>
                  <td class="small text-muted">${formatMoney(s.fee_amount, s.currency)}</td>
                  <td class="small text-muted">${formatMoney(s.refund_deductions, s.currency)}</td>
                  <td class="small fw-bold">${formatMoney(s.net_payout_amount, s.currency)}</td>
                  <td>${statusBadge(s.status)}</td>
                  <td class="text-end text-nowrap">
                    ${s.status === "scheduled" ? `<button class="btn btn-success btn-sm py-0 px-2 pf-stl-exec" data-id="${escapeHtml(s.id)}">Execute</button>` : ""}
                    ${s.status === "failed" ? `<button class="btn btn-warning btn-sm py-0 px-2 pf-stl-retry" data-id="${escapeHtml(s.id)}">Retry</button>` : ""}
                  </td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="7" class="text-muted small">No settlement batches found.</td></tr>';

        stlBody.querySelectorAll(".pf-stl-exec").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/settlements/${btn.dataset.id}/execute`, { method: "POST", body: {} });
            showToast("Settlement executed.");
            loadTreasury();
          });
        });
        stlBody.querySelectorAll(".pf-stl-retry").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/settlements/${btn.dataset.id}/retry`, { method: "POST", body: {} });
            showToast("Settlement retry completed.");
            loadTreasury();
          });
        });

        const recBody = document.getElementById("recon-table-body");
        recBody.innerHTML = recRes.items.length
          ? recRes.items
              .map(
                (b) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(b.batch_reference)}</td>
                  <td class="small">${b.total_internal_count}</td>
                  <td class="small">${b.total_gateway_count}</td>
                  <td class="small text-success fw-semibold">${b.matched_count}</td>
                  <td class="small text-danger fw-semibold">${b.discrepancy_count}</td>
                  <td>${statusBadge(b.status)}</td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="6" class="text-muted small">No reconciliation batches yet.</td></tr>';
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("stl-schedule-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await request("/api/v1/settlements/schedule", {
          method: "POST",
          body: {
            merchant_id: document.getElementById("stl-merchant-id").value.trim(),
            currency: document.getElementById("stl-currency").value.trim().toUpperCase(),
          },
        });
        showToast("Settlement batch scheduled.");
        loadTreasury();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("recon-run-btn")?.addEventListener("click", async () => {
      const end = new Date();
      const start = new Date(end.getTime() - 24 * 60 * 60 * 1000);
      try {
        await request("/api/v1/reconciliation/run", {
          method: "POST",
          body: { period_start: start.toISOString(), period_end: end.toISOString(), auto_simulate_gateway: true },
        });
        showToast("Reconciliation completed.");
        loadTreasury();
      } catch (err) {
        showToast(err.message, "warning");
      }
    });

    loadTreasury();
  }

  function initAnalyticsPage() {
    const root = document.getElementById("analytics-page-root");
    if (!root) return;

    async function loadAnalytics() {
      try {
        const [stlRes, frdRes, recRes, tbRes] = await Promise.all([
          request("/api/v1/settlements/summary").catch(() => null),
          request("/api/v1/fraud/report").catch(() => null),
          request("/api/v1/reconciliation/summary").catch(() => null),
          request("/api/v1/ledger/trial-balance?currency=USD").catch(() => null),
        ]);
        if (stlRes?.data) {
          document.getElementById("ana-settled-net").textContent = formatMoney(stlRes.data.total_net_payouts);
        }
        if (frdRes?.data) {
          document.getElementById("ana-fraud-rate").textContent = `${Number(frdRes.data.confirmed_fraud_rate_percent).toFixed(2)}%`;
        }
        if (recRes?.data) {
          document.getElementById("ana-recon-rate").textContent = `${Number(recRes.data.match_rate_percent).toFixed(2)}%`;
        }
        if (tbRes?.data) {
          const tbody = document.getElementById("ana-tb-body");
          tbody.innerHTML = tbRes.data.accounts
            .map(
              (a) => `
              <tr>
                <td class="small font-monospace">${escapeHtml(a.account_code)}</td>
                <td class="small">${escapeHtml(a.account_name)}</td>
                <td class="small">${escapeHtml(a.account_type)}</td>
                <td class="small">${formatMoney(a.total_debits, a.currency)}</td>
                <td class="small">${formatMoney(a.total_credits, a.currency)}</td>
                <td class="small fw-semibold">${formatMoney(a.net_balance, a.currency)}</td>
              </tr>`
            )
            .join("");
        }
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("ana-export-csv-btn")?.addEventListener("click", () => {
      downloadBlob("/api/v1/transactions/export?format=csv", "payflow_analytics_report.csv").catch((err) =>
        showToast(err.message, "danger")
      );
    });
    document.getElementById("ana-export-pdf-btn")?.addEventListener("click", () => {
      downloadBlob("/api/v1/reports/summary/export?format=pdf", "payflow_summary_report.pdf").catch(() =>
        showToast("PDF report endpoint becomes active in Phase 17.", "info")
      );
    });

    loadAnalytics();
  }

  function initSettingsPage() {
    const root = document.getElementById("settings-page-root");
    if (!root) return;

    const user = getUserProfile();
    if (user) {
      document.getElementById("set-fullname").value = user.full_name || "";
      document.getElementById("set-phone").value = user.phone || "";
    }

    async function loadClients() {
      try {
        const res = await request("/api/v1/api-clients");
        const tbody = document.getElementById("set-clients-body");
        tbody.innerHTML = res.data.length
          ? res.data
              .map(
                (c) => `
                <tr>
                  <td class="small fw-semibold">${escapeHtml(c.client_name)}</td>
                  <td class="small font-monospace">${escapeHtml(c.key_prefix)}...</td>
                  <td>${statusBadge(c.is_active ? "active" : "cancelled")}</td>
                  <td class="text-end">
                    <button class="btn btn-outline-danger btn-sm py-0 px-2 pf-cli-rev" data-id="${escapeHtml(c.id)}">Revoke</button>
                  </td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="4" class="text-muted small">No API clients created.</td></tr>';

        tbody.querySelectorAll(".pf-cli-rev").forEach((btn) => {
          btn.addEventListener("click", async () => {
            await request(`/api/v1/api-clients/${btn.dataset.id}`, { method: "DELETE" });
            showToast("API client revoked.", "warning");
            loadClients();
          });
        });
      } catch {
        // Callers without API_CLIENTS_MANAGE skip quietly
      }
    }

    document.getElementById("set-profile-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      await request("/api/v1/users/profile", {
        method: "PATCH",
        body: {
          full_name: document.getElementById("set-fullname").value.trim(),
          phone: document.getElementById("set-phone").value.trim() || null,
        },
      });
      await window.PayFlow.refreshCurrentUser();
      showToast("Profile updated.");
    });

    document.getElementById("set-password-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await request("/api/v1/auth/change-password", {
          method: "POST",
          body: {
            current_password: document.getElementById("set-curr-pw").value,
            new_password: document.getElementById("set-new-pw").value,
          },
        });
        showToast("Password updated.");
        e.target.reset();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("set-api-client-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await request("/api/v1/api-clients", {
          method: "POST",
          body: { client_name: document.getElementById("set-client-name").value.trim() },
        });
        const alertEl = document.getElementById("set-new-key-alert");
        alertEl.textContent = `Save API Key now (shown once): ${res.data.raw_api_key}`;
        alertEl.classList.remove("d-none");
        loadClients();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    loadClients();
  }

  initPaymentsPage();
  initTransactionsPage();
  initRefundsPage();
  initWalletsPage();
  initFraudPage();
  initSettlementsPage();
  initAnalyticsPage();
  initSettingsPage();
});
