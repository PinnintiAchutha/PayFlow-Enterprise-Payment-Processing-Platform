/**
 * PayFlow Shared Browser API Client, Token Store, Toast Alerts, and Navigation Controller.
 */
window.PayFlow = (() => {
  const STORAGE_KEYS = {
    accessToken: "payflow_access_token",
    refreshToken: "payflow_refresh_token",
    user: "payflow_user_profile",
  };

  function getAccessToken() {
    return localStorage.getItem(STORAGE_KEYS.accessToken);
  }

  function getRefreshToken() {
    return localStorage.getItem(STORAGE_KEYS.refreshToken);
  }

  function setTokens(tokens) {
    if (tokens.access_token) {
      localStorage.setItem(STORAGE_KEYS.accessToken, tokens.access_token);
    }
    if (tokens.refresh_token) {
      localStorage.setItem(STORAGE_KEYS.refreshToken, tokens.refresh_token);
    }
  }

  function clearSession() {
    localStorage.removeItem(STORAGE_KEYS.accessToken);
    localStorage.removeItem(STORAGE_KEYS.refreshToken);
    localStorage.removeItem(STORAGE_KEYS.user);
  }

  function setUserProfile(user) {
    localStorage.setItem(STORAGE_KEYS.user, JSON.stringify(user));
  }

  function getUserProfile() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.user);
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  function defaultRouteForRoles(roles) {
    const set = new Set(roles || []);
    if (set.has("super_admin") || set.has("admin") || set.has("risk_analyst") || set.has("finance_operator")) {
      return "/admin";
    }
    if (set.has("merchant")) {
      return "/merchant";
    }
    return "/customer";
  }

  function showToast(message, variant = "success") {
    const container = document.getElementById("pf-toast-container");
    if (!container) return;
    const bgMap = {
      success: "text-bg-success",
      danger: "text-bg-danger",
      warning: "text-bg-warning",
      info: "text-bg-info",
    };
    const toastEl = document.createElement("div");
    toastEl.className = `toast align-items-center ${bgMap[variant] || "text-bg-primary"} border-0`;
    toastEl.setAttribute("role", "alert");
    toastEl.innerHTML = `
      <div class="d-flex">
        <div class="toast-body">${escapeHtml(message)}</div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
      </div>
    `;
    container.appendChild(toastEl);
    if (window.bootstrap && window.bootstrap.Toast) {
      const toast = new window.bootstrap.Toast(toastEl, { delay: 4000 });
      toast.show();
      toastEl.addEventListener("hidden.bs.toast", () => toastEl.remove());
    }
  }

  function setLoading(active) {
    const el = document.getElementById("pf-global-loader");
    if (!el) return;
    el.classList.toggle("active", Boolean(active));
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function formatMoney(amount, currency = "USD") {
    const num = Number(amount || 0);
    try {
      return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(num);
    } catch {
      return `${num.toFixed(2)} ${currency}`;
    }
  }

  function statusBadge(status) {
    const s = String(status || "").toLowerCase();
    const map = {
      captured: "bg-success-subtle text-success",
      settled: "bg-success-subtle text-success",
      completed: "bg-success-subtle text-success",
      verified: "bg-success-subtle text-success",
      matched: "bg-success-subtle text-success",
      resolved: "bg-success-subtle text-success",
      active: "bg-success-subtle text-success",
      authorized: "bg-info-subtle text-info",
      scheduled: "bg-info-subtle text-info",
      investigating: "bg-info-subtle text-info",
      pending: "bg-warning-subtle text-warning",
      pending_verification: "bg-warning-subtle text-warning",
      requested: "bg-warning-subtle text-warning",
      open: "bg-warning-subtle text-warning",
      retrying: "bg-warning-subtle text-warning",
      failed: "bg-danger-subtle text-danger",
      rejected: "bg-danger-subtle text-danger",
      escalated: "bg-danger-subtle text-danger",
      confirmed_fraud: "bg-danger-subtle text-danger",
      critical: "bg-danger-subtle text-danger",
      discrepancy: "bg-danger-subtle text-danger",
      frozen: "bg-danger-subtle text-danger",
      cancelled: "bg-secondary-subtle text-secondary",
      refunded: "bg-secondary-subtle text-secondary",
    };
    const cls = map[s] || "bg-secondary-subtle text-secondary";
    return `<span class="badge pf-badge-status ${cls}">${escapeHtml(s.replaceAll("_", " "))}</span>`;
  }

  async function request(path, options = {}) {
    setLoading(true);
    try {
      const headers = { ...(options.headers || {}) };
      const token = getAccessToken();
      if (token && !options.skipAuth) {
        headers.Authorization = `Bearer ${token}`;
      }
      if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
      }
      const res = await fetch(path, {
        ...options,
        headers,
        body:
          options.body && typeof options.body === "object" && !(options.body instanceof FormData)
            ? JSON.stringify(options.body)
            : options.body,
      });

      if (options.rawResponse) {
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        return res;
      }

      const payload = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg =
          payload?.error?.message ||
          payload?.detail?.[0]?.msg ||
          payload?.message ||
          `Request failed (${res.status})`;
        if (res.status === 401 && !options.skipAuthRedirect) {
          clearSession();
        }
        throw new Error(msg);
      }
      return payload;
    } finally {
      setLoading(false);
    }
  }

  async function refreshCurrentUser() {
    const token = getAccessToken();
    if (!token) return null;
    try {
      const res = await request("/api/v1/auth/me", { skipAuthRedirect: true });
      if (res?.data) {
        setUserProfile(res.data);
        return res.data;
      }
    } catch {
      return null;
    }
    return null;
  }

  async function loadNotifications() {
    const badge = document.getElementById("pf-notif-badge");
    const listEl = document.getElementById("pf-notif-list");
    if (!badge || !listEl || !getAccessToken()) return;
    try {
      const [countRes, listRes] = await Promise.all([
        request("/api/v1/notifications/unread-count", { skipAuthRedirect: true }),
        request("/api/v1/notifications?page=1&page_size=6", { skipAuthRedirect: true }),
      ]);
      const unread = countRes?.data?.unread_count || 0;
      badge.textContent = unread;
      badge.classList.toggle("d-none", unread === 0);

      const items = listRes?.items || [];
      if (!items.length) {
        listEl.innerHTML = '<div class="px-3 py-2 text-muted small">No recent notifications.</div>';
        return;
      }
      listEl.innerHTML = items
        .map(
          (n) => `
          <button type="button" class="dropdown-item py-2 border-bottom text-wrap pf-notif-item" data-id="${escapeHtml(n.id)}">
            <div class="d-flex justify-content-between align-items-center">
              <strong class="small">${escapeHtml(n.title)}</strong>
              ${n.status === "unread" ? '<span class="badge bg-primary rounded-pill">New</span>' : ""}
            </div>
            <div class="small text-muted">${escapeHtml(n.message)}</div>
          </button>`
        )
        .join("");

      listEl.querySelectorAll(".pf-notif-item").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await request(`/api/v1/notifications/${btn.dataset.id}/read`, { method: "POST" });
          loadNotifications();
        });
      });
    } catch {
      // Ignore quietly if viewer session is anonymous
    }
  }

  async function initShell() {
    const userPill = document.getElementById("pf-user-pill");
    const logoutBtn = document.getElementById("pf-logout-btn");
    const markAllBtn = document.getElementById("pf-mark-all-read-btn");

    const isAuthPage = ["/login", "/register"].includes(window.location.pathname);
    if (!isAuthPage && !getAccessToken()) {
      window.location.href = "/login";
      return;
    }

    if (getAccessToken() && userPill) {
      const user = (await refreshCurrentUser()) || getUserProfile();
      if (user) {
        const primaryRole = (user.roles && user.roles[0]) || "customer";
        userPill.textContent = `${user.full_name || user.username} (${primaryRole})`;
      }
      loadNotifications();
    }

    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        const refreshToken = getRefreshToken();
        try {
          if (refreshToken) {
            await request("/api/v1/auth/logout", {
              method: "POST",
              body: { refresh_token: refreshToken },
            });
          }
        } catch {
          // Proceed clearing local tokens
        } finally {
          clearSession();
          window.location.href = "/login";
        }
      });
    }

    if (markAllBtn) {
      markAllBtn.addEventListener("click", async () => {
        await request("/api/v1/notifications/read-all", { method: "POST" });
        showToast("All notifications marked read.");
        loadNotifications();
      });
    }
  }

  document.addEventListener("DOMContentLoaded", initShell);

  return {
    request,
    setTokens,
    clearSession,
    getAccessToken,
    getUserProfile,
    setUserProfile,
    refreshCurrentUser,
    defaultRouteForRoles,
    showToast,
    escapeHtml,
    formatMoney,
    statusBadge,
    loadNotifications,
  };
})();
