"""Sensitive data masking helpers for audit logs, responses, and compliance."""

from typing import Any


def mask_email(email: str) -> str:
    """Mask an email address preserving the first character and domain (a***@domain.com)."""
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        masked_local = "*"
    elif len(local) == 2:
        masked_local = f"{local[0]}*"
    else:
        masked_local = f"{local[0]}{'*' * (len(local) - 2)}{local[-1]}"
    return f"{masked_local}@{domain}"


def mask_phone(phone: str) -> str:
    """Mask all but the last four digits of a phone number."""
    digits = [ch for ch in phone if ch.isdigit()]
    if len(digits) <= 4:
        return "****"
    return f"{'*' * (len(digits) - 4)}{''.join(digits[-4:])}"


def mask_account_reference(reference: str, visible_tail: int = 4) -> str:
    """Mask an account, wallet, or simulated instrument token except trailing chars."""
    cleaned = reference.strip()
    if len(cleaned) <= visible_tail:
        return "*" * len(cleaned)
    return f"{'*' * (len(cleaned) - visible_tail)}{cleaned[-visible_tail:]}"


def mask_ip_address(ip_address: str) -> str:
    """Mask the host octet/segment of an IPv4 or IPv6 address for privacy."""
    if "." in ip_address:
        parts = ip_address.split(".")
        if len(parts) == 4:
            return f"{parts[0]}.{parts[1]}.xxx.xxx"
    if ":" in ip_address:
        parts = ip_address.split(":")
        if len(parts) >= 3:
            return f"{parts[0]}:{parts[1]}:****:****"
    return "***"


def mask_sensitive_payload(
    payload: dict[str, Any], fields: set[str] | None = None
) -> dict[str, Any]:
    """Return a shallow-masked copy of a dictionary for compliance storage."""
    target_fields = fields or {
        "password",
        "secret",
        "token",
        "api_key",
        "raw_key",
        "iban",
        "account_number",
    }
    output: dict[str, Any] = {}
    for key, value in payload.items():
        if key.lower() in target_fields and value is not None:
            output[key] = "***MASKED***"
        elif isinstance(value, dict):
            output[key] = mask_sensitive_payload(value, target_fields)
        else:
            output[key] = value
    return output
