"""Deterministic reference generators, idempotency hashing, and API key utilities."""

import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any


def generate_uuid() -> str:
    """Return a canonical UUID4 string."""
    return str(uuid.uuid4())


def generate_reference(prefix: str) -> str:
    """Generate a traceable, human-readable domain reference (e.g. pay_20261221_ab12cd34)."""
    clean_prefix = prefix.strip("_").lower()
    date_part = datetime.now(UTC).strftime("%Y%m%d")
    random_part = secrets.token_hex(6).upper()
    return f"{clean_prefix}_{date_part}_{random_part}"


def hash_request_payload(payload: Any) -> str:
    """Compute a deterministic SHA-256 digest of a JSON-serializable request payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def generate_api_key(environment_prefix: str = "pf_sim") -> tuple[str, str, str]:
    """Generate a simulated API key, its public display prefix, and SHA-256 hash.

    Returns ``(raw_key, key_prefix, key_hash)``. Only ``key_prefix`` and
    ``key_hash`` should be persisted in the database.
    """
    raw_secret = secrets.token_urlsafe(32)
    raw_key = f"{environment_prefix}_{raw_secret}"
    key_prefix = raw_key[:14]
    key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    return raw_key, key_prefix, key_hash


def hash_api_key(raw_key: str) -> str:
    """Hash a raw API key for constant-time storage comparison."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
