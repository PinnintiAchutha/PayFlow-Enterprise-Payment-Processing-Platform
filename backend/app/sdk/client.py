"""Typed synchronous Python SDK client for PayFlow Enterprise REST APIs."""

from decimal import Decimal
from typing import Any

import httpx

from app.sdk.exceptions import PayFlowSDKAPIError, PayFlowSDKAuthError


class PayFlowClient:
    """Ergonomic HTTPX client wrapping PayFlow v1 authentication, payments, and treasury."""

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        *,
        access_token: str | None = None,
        api_key: str | None = None,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.access_token = access_token
        self.refresh_token: str | None = None
        self.api_key = api_key
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(base_url=self.base_url, timeout=timeout_seconds)

    def close(self) -> None:
        """Close underlying HTTPX connection pool when owned by the SDK."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "PayFlowClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        if extra:
            headers.update(extra)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        url = path if path.startswith("/") else f"/{path}"
        res = self._client.request(
            method,
            url,
            json=json_body,
            params=params,
            headers=self._headers(extra_headers),
        )
        if res.status_code >= 400:
            is_json = "application/json" in res.headers.get("content-type", "")
            payload = res.json() if is_json else {}
            err = payload.get("error", {})
            msg = err.get("message") or f"HTTP {res.status_code} on {method} {url}"
            code = err.get("error_code")
            details = err.get("details")
            if res.status_code in {401, 403}:
                raise PayFlowSDKAuthError(
                    msg, status_code=res.status_code, error_code=code, details=details
                )
            raise PayFlowSDKAPIError(
                msg, status_code=res.status_code, error_code=code, details=details
            )
        if "application/json" in res.headers.get("content-type", ""):
            return res.json()
        return res.content

    def register(
        self,
        *,
        email: str,
        username: str,
        password: str,
        full_name: str,
        account_type: str = "customer",
    ) -> dict[str, Any]:
        """Register user account and store issued JWT session tokens."""
        res = self._request(
            "POST",
            "/api/v1/auth/register",
            json_body={
                "email": email,
                "username": username,
                "password": password,
                "full_name": full_name,
                "account_type": account_type,
            },
        )
        data: dict[str, Any] = res["data"]
        self.access_token = data["access_token"]
        self.refresh_token = data["refresh_token"]
        return data

    def login(self, *, identifier: str, password: str) -> dict[str, Any]:
        """Authenticate credentials and bind JWT tokens to this client instance."""
        res = self._request(
            "POST",
            "/api/v1/auth/login",
            json_body={"email_or_username": identifier, "password": password},
        )
        data: dict[str, Any] = res["data"]
        self.access_token = data["access_token"]
        self.refresh_token = data["refresh_token"]
        return data

    def me(self) -> dict[str, Any]:
        """Retrieve authenticated user profile and RBAC permissions."""
        return dict(self._request("GET", "/api/v1/auth/me")["data"])

    def register_merchant(
        self,
        *,
        business_name: str,
        legal_name: str,
        registration_number: str,
        business_category: str,
        support_email: str,
    ) -> dict[str, Any]:
        """Register a merchant profile."""
        return dict(
            self._request(
                "POST",
                "/api/v1/merchants",
                json_body={
                    "business_name": business_name,
                    "legal_name": legal_name,
                    "registration_number": registration_number,
                    "business_category": business_category,
                    "support_email": support_email,
                },
            )["data"]
        )

    def submit_merchant_verification(self, merchant_id: str, notes: str = "") -> dict[str, Any]:
        """Submit merchant for compliance KYC verification."""
        return dict(
            self._request(
                "POST",
                f"/api/v1/merchants/{merchant_id}/verification/submit",
                json_body={"notes": notes or None},
            )["data"]
        )

    def review_merchant_verification(
        self, merchant_id: str, *, decision: str, notes: str = ""
    ) -> dict[str, Any]:
        """Approve or reject merchant KYC review."""
        return dict(
            self._request(
                "POST",
                f"/api/v1/merchants/{merchant_id}/verification/review",
                json_body={"decision": decision, "notes": notes or None},
            )["data"]
        )

    def create_wallet(self, *, currency: str = "USD") -> dict[str, Any]:
        """Provision a customer virtual wallet."""
        return dict(
            self._request(
                "POST",
                "/api/v1/wallets",
                json_body={"currency": currency},
            )["data"]
        )

    def credit_wallet(
        self, wallet_id: str, *, amount: Decimal | str, description: str
    ) -> dict[str, Any]:
        """Credit simulated funds into a virtual wallet."""
        return dict(
            self._request(
                "POST",
                f"/api/v1/wallets/{wallet_id}/credit",
                json_body={"amount": str(amount), "description": description},
            )["data"]
        )

    def initiate_payment(
        self,
        *,
        merchant_id: str,
        amount: Decimal | str,
        currency: str = "USD",
        payment_method: str = "simulated_card",
        simulated_token: str = "tok_visa_4242",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Initiate and process a simulated payment."""
        extra = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return dict(
            self._request(
                "POST",
                "/api/v1/payments",
                json_body={
                    "merchant_id": merchant_id,
                    "amount": str(amount),
                    "currency": currency,
                    "payment_method": payment_method,
                    "simulated_token": simulated_token,
                },
                extra_headers=extra,
            )["data"]
        )

    def create_refund(
        self, *, payment_id: str, amount: Decimal | str | None = None, reason: str
    ) -> dict[str, Any]:
        """Issue a full or partial refund."""
        body: dict[str, Any] = {"payment_id": payment_id, "reason": reason}
        if amount is not None:
            body["amount"] = str(amount)
        return dict(self._request("POST", "/api/v1/refunds", json_body=body)["data"])

    def schedule_settlement(self, *, merchant_id: str, currency: str = "USD") -> dict[str, Any]:
        """Schedule merchant settlement batch."""
        return dict(
            self._request(
                "POST",
                "/api/v1/settlements/schedule",
                json_body={"merchant_id": merchant_id, "currency": currency},
            )["data"]
        )

    def execute_settlement(self, settlement_id: str) -> dict[str, Any]:
        """Execute simulated merchant payout."""
        return dict(
            self._request("POST", f"/api/v1/settlements/{settlement_id}/execute", json_body={})[
                "data"
            ]
        )

    def export_executive_pdf(self) -> bytes:
        """Download binary ReportLab executive summary PDF report."""
        data = self._request(
            "GET",
            "/api/v1/reports/summary/export",
            params={"format": "pdf"},
        )
        assert isinstance(data, bytes)
        return data
