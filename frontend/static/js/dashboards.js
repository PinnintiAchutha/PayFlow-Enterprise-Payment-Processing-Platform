/**
 * PayFlow Admin, Merchant, and Customer Dashboard Controllers.
 */
document.addEventListener("DOMContentLoaded", () => {
  const { request, formatMoney, statusBadge, escapeHtml, showToast } = window.PayFlow;
  let chartInstance = null;

  async function initAdminDashboard() {
    const root = document.getElementById("admin-dashboard-root");
    if (!root) return;

    async function loadAdmin() {
      const accessAlert = document.getElementById("admin-access-alert");
      try {
        const res = await request("/api/v1/dashboards/admin");
        const d = res.data;
        if (accessAlert) accessAlert.classList.add("d-none");

        document.getElementById("adm-gross-volume").textContent = formatMoney(d.gross_payment_volume);
        document.getElementById("adm-revenue").textContent = formatMoney(d.simulated_platform_revenue);
        document.getElementById("adm-success-rate").textContent = `${Number(d.payment_success_rate_percent).toFixed(2)}%`;
        document.getElementById("adm-succ-count").textContent = d.successful_payments;
        document.getElementById("adm-fail-count").textContent = d.failed_payments;
        document.getElementById("adm-open-fraud").textContent = d.open_fraud_alerts;
        document.getElementById("adm-crit-fraud").textContent = d.critical_fraud_alerts;
        document.getElementById("adm-recon-issues").textContent = d.unresolved_reconciliations;
        document.getElementById("adm-merchants-count").textContent = `${d.verified_merchants} / ${d.total_merchants}`;
        document.getElementById("adm-users-count").textContent = d.total_users;

        const pendBody = document.getElementById("adm-pending-merchants-body");
        if (!d.pending_merchants.length) {
          pendBody.innerHTML = '<tr><td colspan="3" class="text-muted small">No pending KYC reviews.</td></tr>';
        } else {
          pendBody.innerHTML = d.pending_merchants
            .map(
              (m) => `
              <tr>
                <td><div class="fw-semibold small">${escapeHtml(m.business_name)}</div><div class="text-muted" style="font-size:0.75rem">${escapeHtml(m.merchant_code)}</div></td>
                <td>${statusBadge(m.status)}</td>
                <td class="text-end">
                  <button class="btn btn-success btn-sm py-0 px-2 pf-kyc-approve" data-id="${escapeHtml(m.id)}">Approve</button>
                  <button class="btn btn-outline-danger btn-sm py-0 px-2 pf-kyc-reject" data-id="${escapeHtml(m.id)}">Reject</button>
                </td>
              </tr>`
            )
            .join("");

          pendBody.querySelectorAll(".pf-kyc-approve").forEach((btn) => {
            btn.addEventListener("click", async () => {
              await request(`/api/v1/merchants/${btn.dataset.id}/verification/review`, {
                method: "POST",
                body: { decision: "approve", notes: "Approved from Admin Console" },
              });
              showToast("Merchant approved.");
              loadAdmin();
            });
          });
          pendBody.querySelectorAll(".pf-kyc-reject").forEach((btn) => {
            btn.addEventListener("click", async () => {
              await request(`/api/v1/merchants/${btn.dataset.id}/verification/review`, {
                method: "POST",
                body: { decision: "reject", notes: "Compliance review rejected" },
              });
              showToast("Merchant rejected.", "warning");
              loadAdmin();
            });
          });
        }

        const payBody = document.getElementById("adm-recent-payments-body");
        payBody.innerHTML = d.recent_payments.length
          ? d.recent_payments
              .map(
                (p) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(p.payment_reference)}</td>
                  <td class="small">${formatMoney(p.amount, p.currency)}</td>
                  <td class="small text-muted">${formatMoney(p.fee_amount, p.currency)}</td>
                  <td>${statusBadge(p.status)}</td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="4" class="text-muted small">No recent payments.</td></tr>';

        const alertBody = document.getElementById("adm-recent-alerts-body");
        alertBody.innerHTML = d.recent_fraud_alerts.length
          ? d.recent_fraud_alerts
              .map(
                (a) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(a.alert_reference)}</td>
                  <td class="small fw-semibold">${a.risk_score}</td>
                  <td>${statusBadge(a.risk_level)}</td>
                  <td>${statusBadge(a.status)}</td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="4" class="text-muted small">No fraud alerts triggered.</td></tr>';

        const ctx = document.getElementById("admin-overview-chart");
        if (ctx && window.Chart) {
          if (chartInstance) chartInstance.destroy();
          chartInstance = new window.Chart(ctx, {
            type: "bar",
            data: {
              labels: ["Gross Volume", "Platform Fees", "Refunds", "Settled Payouts"],
              datasets: [
                {
                  label: "USD Amount",
                  data: [
                    Number(d.gross_payment_volume),
                    Number(d.simulated_platform_revenue),
                    Number(d.refund_volume),
                    Number(d.settled_payout_volume),
                  ],
                  backgroundColor: ["#0284c7", "#10b981", "#f59e0b", "#6366f1"],
                },
              ],
            },
            options: { responsive: true, plugins: { legend: { display: false } } },
          });
        }
      } catch (err) {
        if (accessAlert) {
          accessAlert.textContent = err.message;
          accessAlert.classList.remove("d-none");
        }
      }
    }

    document.getElementById("adm-refresh-btn")?.addEventListener("click", loadAdmin);
    loadAdmin();
  }

  async function initMerchantDashboard() {
    const root = document.getElementById("merchant-dashboard-root");
    if (!root) return;
    let activeMerchant = null;

    async function loadMerchant() {
      try {
        const res = await request("/api/v1/dashboards/merchant");
        const d = res.data;
        activeMerchant = d.merchant;

        const onboardCard = document.getElementById("merch-onboarding-card");
        const banner = document.getElementById("merch-profile-banner");
        const submitKycBtn = document.getElementById("merch-submit-kyc-btn");

        if (!d.merchant) {
          onboardCard.classList.remove("d-none");
          banner.classList.add("d-none");
        } else {
          onboardCard.classList.add("d-none");
          banner.classList.remove("d-none");
          document.getElementById("merch-name").textContent = d.merchant.business_name;
          document.getElementById("merch-code").textContent = d.merchant.merchant_code;
          document.getElementById("merch-currency").textContent = d.merchant.settlement_currency;
          document.getElementById("merch-status-badge").innerHTML = statusBadge(d.merchant.status);
          submitKycBtn.classList.toggle("d-none", d.merchant.status !== "pending_verification");
        }

        document.getElementById("merch-gross-sales").textContent = formatMoney(d.gross_sales_volume);
        document.getElementById("merch-fees-paid").textContent = formatMoney(d.platform_fees_paid);
        document.getElementById("merch-net-sales").textContent = formatMoney(d.net_sales_volume);
        document.getElementById("merch-succ-payments").textContent = d.successful_payments;
        document.getElementById("merch-fail-payments").textContent = d.failed_payments;
        document.getElementById("merch-unsettled-net").textContent = formatMoney(d.unsettled_net_amount);
        document.getElementById("merch-unsettled-count").textContent = d.unsettled_transactions_count;
        document.getElementById("merch-settled-total").textContent = formatMoney(d.settled_payout_volume);
        document.getElementById("merch-refund-volume").textContent = formatMoney(d.refund_volume);
        document.getElementById("merch-api-clients").textContent = d.active_api_clients_count;

        const tbody = document.getElementById("merch-recent-payments-body");
        tbody.innerHTML = d.recent_payments.length
          ? d.recent_payments
              .map(
                (p) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(p.payment_reference)}</td>
                  <td class="small">${formatMoney(p.amount, p.currency)}</td>
                  <td class="small text-muted">${escapeHtml(p.payment_method)}</td>
                  <td>${statusBadge(p.status)}</td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="4" class="text-muted small">No recent merchant payments.</td></tr>';

        const ctx = document.getElementById("merchant-overview-chart");
        if (ctx && window.Chart) {
          if (chartInstance) chartInstance.destroy();
          chartInstance = new window.Chart(ctx, {
            type: "doughnut",
            data: {
              labels: ["Net Sales", "Platform Fees", "Refunds", "Unsettled"],
              datasets: [
                {
                  data: [
                    Number(d.net_sales_volume),
                    Number(d.platform_fees_paid),
                    Number(d.refund_volume),
                    Number(d.unsettled_net_amount),
                  ],
                  backgroundColor: ["#10b981", "#0284c7", "#f59e0b", "#6366f1"],
                },
              ],
            },
          });
        }
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("merch-register-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await request("/api/v1/merchants", {
          method: "POST",
          body: {
            business_name: document.getElementById("mr-business-name").value.trim(),
            legal_name: document.getElementById("mr-legal-name").value.trim(),
            registration_number: document.getElementById("mr-reg-number").value.trim(),
            business_category: document.getElementById("mr-category").value,
            support_email: document.getElementById("mr-support-email").value.trim(),
          },
        });
        showToast("Merchant profile registered.");
        loadMerchant();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("merch-submit-kyc-btn")?.addEventListener("click", async () => {
      if (!activeMerchant) return;
      try {
        await request(`/api/v1/merchants/${activeMerchant.id}/verification/submit`, {
          method: "POST",
          body: { notes: "Submitted from Merchant Portal" },
        });
        showToast("Submitted for KYC review.");
        loadMerchant();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("merch-schedule-stl-btn")?.addEventListener("click", async () => {
      if (!activeMerchant) return;
      try {
        await request("/api/v1/settlements/schedule", {
          method: "POST",
          body: { merchant_id: activeMerchant.id, currency: activeMerchant.settlement_currency },
        });
        showToast("Settlement batch scheduled.");
        loadMerchant();
      } catch (err) {
        showToast(err.message, "warning");
      }
    });

    document.getElementById("merch-refresh-btn")?.addEventListener("click", loadMerchant);
    loadMerchant();
  }

  async function initCustomerDashboard() {
    const root = document.getElementById("customer-dashboard-root");
    if (!root) return;
    let firstWalletId = null;

    async function loadCustomer() {
      try {
        const res = await request("/api/v1/dashboards/customer");
        const d = res.data;
        document.getElementById("cust-wallet-balance").textContent = formatMoney(d.total_wallet_available_balance);
        document.getElementById("cust-wallet-count").textContent = d.wallets.length;
        document.getElementById("cust-total-spent").textContent = formatMoney(d.total_spent_amount);
        document.getElementById("cust-succ-count").textContent = d.successful_payments;
        document.getElementById("cust-total-refunded").textContent = formatMoney(d.total_refunded_amount);
        document.getElementById("cust-refund-count").textContent = d.total_refunds;

        firstWalletId = d.wallets.length ? d.wallets[0].id : null;
        const walletsList = document.getElementById("cust-wallets-list");
        walletsList.innerHTML = d.wallets.length
          ? d.wallets
              .map(
                (w) => `
                <div class="border rounded p-2 d-flex justify-content-between align-items-center">
                  <div>
                    <div class="small fw-semibold font-monospace">${escapeHtml(w.wallet_reference)}</div>
                    <div class="text-muted" style="font-size:0.75rem">${escapeHtml(w.currency)} · ${statusBadge(w.status)}</div>
                  </div>
                  <div class="fw-bold">${formatMoney(w.available_balance, w.currency)}</div>
                </div>`
              )
              .join("")
          : '<div class="text-muted small">No virtual wallets created yet.</div>';

        const tbody = document.getElementById("cust-recent-payments-body");
        tbody.innerHTML = d.recent_payments.length
          ? d.recent_payments
              .map(
                (p) => `
                <tr>
                  <td class="small font-monospace">${escapeHtml(p.payment_reference)}</td>
                  <td class="small">${formatMoney(p.amount, p.currency)}</td>
                  <td class="small text-muted">${escapeHtml(p.payment_method)}</td>
                  <td>${statusBadge(p.status)}</td>
                </tr>`
              )
              .join("")
          : '<tr><td colspan="4" class="text-muted small">No payments yet.</td></tr>';
      } catch (err) {
        showToast(err.message, "danger");
      }
    }

    document.getElementById("cust-create-wallet-btn")?.addEventListener("click", async () => {
      try {
        await request("/api/v1/wallets", { method: "POST", body: { currency: "USD" } });
        showToast("USD virtual wallet created.");
        loadCustomer();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    document.getElementById("cust-quick-topup-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!firstWalletId) {
        showToast("Create a wallet first.", "warning");
        return;
      }
      try {
        const amount = document.getElementById("cust-topup-amount").value;
        await request(`/api/v1/wallets/${firstWalletId}/credit`, {
          method: "POST",
          body: { amount, description: "Customer quick top-up" },
        });
        showToast("Wallet credited successfully.");
        loadCustomer();
      } catch (err) {
        showToast(err.message, "danger");
      }
    });

    loadCustomer();
  }

  initAdminDashboard();
  initMerchantDashboard();
  initCustomerDashboard();
});
