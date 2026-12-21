"""Unit tests for core configuration, constants, and structured logging."""

import json
import logging

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.constants import (
    CURRENCY_MINOR_UNITS,
    Currency,
    PaymentStatus,
    UserRole,
)
from app.core.logging import (
    clear_request_context,
    configure_logging,
    get_logger,
    redact_sensitive_data,
    set_request_context,
)


def test_settings_defaults() -> None:
    """Verify default configuration values load safely."""
    settings = Settings()
    assert settings.app_name.startswith("PayFlow")
    assert settings.is_sqlite is True
    assert settings.is_production is False
    assert settings.platform_fee_rate >= 0


def test_settings_rejects_short_secret_key() -> None:
    """Short JWT secret keys must be rejected at startup."""
    with pytest.raises(ValidationError):
        Settings(secret_key="too-short")


def test_settings_rejects_invalid_fee_rate() -> None:
    """Platform fee rate outside [0, 0.25] must fail validation."""
    with pytest.raises(ValidationError):
        Settings(platform_fee_rate="0.50")


def test_currency_minor_units_cover_all_supported_currencies() -> None:
    """Every Currency enum member must declare minor-unit precision."""
    for currency in Currency:
        assert currency in CURRENCY_MINOR_UNITS
        assert CURRENCY_MINOR_UNITS[currency] in (0, 2)


def test_domain_enums_values() -> None:
    """Verify essential enum string values."""
    assert UserRole.ADMIN.value == "admin"
    assert PaymentStatus.CAPTURED.value == "captured"


def test_redact_sensitive_data_masks_secrets() -> None:
    """Sensitive dictionary fields and bearer tokens must be redacted."""
    payload = {
        "username": "alice",
        "password": "my-secret-password",
        "nested": {"api_key": "pk_live_12345", "amount": "100.00"},
        "header": "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
    }
    redacted = redact_sensitive_data(payload)
    assert redacted["username"] == "alice"
    assert redacted["password"] == "***REDACTED***"
    assert redacted["nested"]["api_key"] == "***REDACTED***"
    assert redacted["nested"]["amount"] == "100.00"
    assert "***REDACTED***" in redacted["header"]


def test_json_logging_includes_context(capsys: pytest.CaptureFixture[str]) -> None:
    """Structured JSON logs should include bound request_id and user_id."""
    configure_logging(level="INFO", log_format="json")
    set_request_context(request_id="req-999", user_id="usr-42")
    logger = get_logger("payflow.test")
    logger.info("Payment processed", extra={"extra_data": {"token": "secret123", "status": "ok"}})
    clear_request_context()

    captured = capsys.readouterr().out.strip().splitlines()[-1]
    parsed = json.loads(captured)
    assert parsed["level"] == "INFO"
    assert parsed["request_id"] == "req-999"
    assert parsed["user_id"] == "usr-42"
    assert parsed["context"]["token"] == "***REDACTED***"
    assert parsed["context"]["status"] == "ok"


def test_text_logging_formats_output(capsys: pytest.CaptureFixture[str]) -> None:
    """Text formatter should emit readable log lines."""
    configure_logging(level="DEBUG", log_format="text")
    set_request_context(request_id="req-abc", user_id="usr-7")
    logger = logging.getLogger("payflow.text")
    logger.debug("Checking text logger")
    clear_request_context()

    output = capsys.readouterr().out
    assert "req=req-abc" in output
    assert "Checking text logger" in output
