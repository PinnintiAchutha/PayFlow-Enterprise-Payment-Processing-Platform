"""Password policy validation and bcrypt hashing helpers."""

import re

import bcrypt

from app.core.config import get_settings
from app.core.exceptions import ValidationError

_UPPER_RE = re.compile(r"[A-Z]")
_LOWER_RE = re.compile(r"[a-z]")
_DIGIT_RE = re.compile(r"\d")
_SPECIAL_RE = re.compile(r"[^A-Za-z0-9]")


def validate_password_strength(password: str) -> None:
    """Enforce enterprise password complexity requirements."""
    settings = get_settings()
    if len(password) < settings.password_min_length:
        raise ValidationError(
            f"Password must be at least {settings.password_min_length} characters long."
        )
    if len(password) > 128:
        raise ValidationError("Password cannot exceed 128 characters.")
    if not _UPPER_RE.search(password):
        raise ValidationError("Password must include at least one uppercase letter.")
    if not _LOWER_RE.search(password):
        raise ValidationError("Password must include at least one lowercase letter.")
    if not _DIGIT_RE.search(password):
        raise ValidationError("Password must include at least one numeric digit.")
    if not _SPECIAL_RE.search(password):
        raise ValidationError("Password must include at least one special character.")


def hash_password(password: str, *, rounds: int | None = None) -> str:
    """Hash a plaintext password using bcrypt with a random per-password salt."""
    validate_password_strength(password)
    cost = rounds or get_settings().bcrypt_rounds
    salt = bcrypt.gensalt(rounds=cost)
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False
