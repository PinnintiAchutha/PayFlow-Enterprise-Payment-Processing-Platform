/**
 * Handlers for PayFlow Login and Registration forms.
 */
document.addEventListener("DOMContentLoaded", () => {
  const loginForm = document.getElementById("pf-login-form");
  const registerForm = document.getElementById("pf-register-form");
  const errorBox = document.getElementById("pf-auth-error");

  function showError(msg) {
    if (!errorBox) return;
    errorBox.textContent = msg;
    errorBox.classList.remove("d-none");
  }

  if (loginForm) {
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (errorBox) errorBox.classList.add("d-none");
      const identifier = document.getElementById("login-identifier").value.trim();
      const password = document.getElementById("login-password").value;

      try {
        const res = await window.PayFlow.request("/api/v1/auth/login", {
          method: "POST",
          skipAuth: true,
          skipAuthRedirect: true,
          body: { email_or_username: identifier, password },
        });
        window.PayFlow.setTokens(res.data);
        const user = await window.PayFlow.refreshCurrentUser();
        window.location.href = window.PayFlow.defaultRouteForRoles(user?.roles || []);
      } catch (err) {
        showError(err.message);
      }
    });
  }

  if (registerForm) {
    registerForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (errorBox) errorBox.classList.add("d-none");
      const fullName = document.getElementById("reg-fullname").value.trim();
      const username = document.getElementById("reg-username").value.trim();
      const email = document.getElementById("reg-email").value.trim();
      const phone = document.getElementById("reg-phone").value.trim() || null;
      const accountType = document.getElementById("reg-account-type").value;
      const password = document.getElementById("reg-password").value;

      try {
        const res = await window.PayFlow.request("/api/v1/auth/register", {
          method: "POST",
          skipAuth: true,
          skipAuthRedirect: true,
          body: {
            full_name: fullName,
            username,
            email,
            phone,
            account_type: accountType,
            password,
          },
        });
        window.PayFlow.setTokens(res.data);
        const user = await window.PayFlow.refreshCurrentUser();
        window.location.href = window.PayFlow.defaultRouteForRoles(user?.roles || [accountType]);
      } catch (err) {
        showError(err.message);
      }
    });
  }
});
