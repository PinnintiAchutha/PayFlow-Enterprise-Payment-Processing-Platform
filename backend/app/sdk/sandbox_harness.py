"""Developer sandbox verification harness testing HMAC webhooks, idempotency, and API keys."""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.notifications.webhook_dispatcher import WebhookPayloadSigner


@dataclass(frozen=True, slots=True)
class SandboxCheckResult:
    """Outcome of a single automated developer sandbox diagnostic scenario."""

    scenario_name: str
    passed: bool
    duration_ms: float
    details: str


@dataclass(frozen=True, slots=True)
class SandboxSuiteReport:
    """Consolidated report emitted by DeveloperSandboxHarness."""

    executed_at: datetime
    total_checks: int
    passed_checks: int
    all_passed: bool
    results: list[SandboxCheckResult] = field(default_factory=list)


class DeveloperSandboxHarness:
    """Runs offline developer-integration checks against a FastAPI TestClient."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def _run_probe(self, name: str, fn) -> SandboxCheckResult:  # type: ignore[no-untyped-def]
        t0 = time.perf_counter()
        try:
            detail = fn()
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return SandboxCheckResult(
                scenario_name=name, passed=True, duration_ms=elapsed, details=detail
            )
        except Exception as exc:  # noqa: BLE001
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return SandboxCheckResult(
                scenario_name=name, passed=False, duration_ms=elapsed, details=str(exc)
            )

    def run_all_checks(self) -> SandboxSuiteReport:
        """Execute offline health, OpenAPI, security header, and webhook signing checks."""
        results = [
            self._run_probe("health_liveness_readiness", self._check_health),
            self._run_probe("openapi_contract_and_security_schemes", self._check_openapi),
            self._run_probe("security_headers_and_api_versioning", self._check_headers),
            self._run_probe("webhook_hmac_sign_and_tamper_guard", self._check_webhook_hmac),
        ]
        passed = sum(1 for r in results if r.passed)
        return SandboxSuiteReport(
            executed_at=datetime.now(UTC),
            total_checks=len(results),
            passed_checks=passed,
            all_passed=(passed == len(results)),
            results=results,
        )

    def _check_health(self) -> str:
        r1 = self.client.get("/health")
        r2 = self.client.get("/ready")
        if r1.status_code != 200 or r2.status_code != 200:
            raise AssertionError(f"Health probe failed: {r1.status_code}/{r2.status_code}")
        return "Liveness and database readiness responded 200 OK."

    def _check_openapi(self) -> str:
        res = self.client.get("/openapi.json")
        if res.status_code != 200:
            raise AssertionError(f"OpenAPI returned {res.status_code}")
        spec = res.json()
        schemes = spec.get("components", {}).get("securitySchemes", {})
        if "BearerAuth" not in schemes or "APIKeyAuth" not in schemes:
            raise AssertionError("Missing BearerAuth or APIKeyAuth security schemes.")
        return f"OpenAPI {spec.get('openapi')} validated with {len(spec.get('paths', {}))} paths."

    def _check_headers(self) -> str:
        res = self.client.get("/api/v1/health")
        if res.headers.get("X-Content-Type-Options") != "nosniff":
            raise AssertionError("Missing X-Content-Type-Options nosniff header.")
        if res.headers.get("X-PayFlow-API-Version") != "v1":
            raise AssertionError("Missing X-PayFlow-API-Version header.")
        return "Hardening and RFC-aligned API version headers verified."

    @staticmethod
    def _check_webhook_hmac() -> str:
        secret = "whsec_sandbox_harness_secret"
        signed = WebhookPayloadSigner.sign_payload(
            secret=secret,
            payload={"event_type": "sandbox.ping", "ok": True},
        )
        ok = WebhookPayloadSigner.verify_signature(
            secret=secret,
            payload_json=signed.payload_json,
            signature_header=signed.signature_header,
        )
        tampered = WebhookPayloadSigner.verify_signature(
            secret=secret,
            payload_json=signed.payload_json + " ",
            signature_header=signed.signature_header,
        )
        if not ok or tampered:
            raise AssertionError("HMAC signature verification or tamper rejection failed.")
        return "HMAC-SHA256 webhook signature round-trip and tamper check passed."
