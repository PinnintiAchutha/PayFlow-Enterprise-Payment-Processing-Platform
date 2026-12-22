"""PCI-free simulated payment method token vault, synthetic network classifier, and expiry guard."""

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference

_RAW_CARD_PAN_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


class SimulatedNetwork(StrEnum):
    """Simulated card/payment network brands for offline sandbox routing."""

    SIM_VISA = "sim_visa"
    SIM_MASTERCARD = "sim_mastercard"
    SIM_AMEX = "sim_amex"
    SIM_ACH = "sim_ach"
    SIM_WALLET = "sim_wallet"


@dataclass(frozen=True, slots=True)
class VaultedPaymentMethod:
    """Non-sensitive opaque vaulted payment method descriptor (never stores PAN/CVV)."""

    payment_method_token: str
    customer_user_id: str
    network: SimulatedNetwork
    last4: str
    exp_month: int
    exp_year: int
    label: str
    is_default: bool
    is_revoked: bool
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def is_expired(self, *, as_of: date | None = None) -> bool:
        """Return True if expiry month/year precedes the current calendar month."""
        if self.network in {SimulatedNetwork.SIM_ACH, SimulatedNetwork.SIM_WALLET}:
            return False
        today = as_of or datetime.now(UTC).date()
        return (self.exp_year, self.exp_month) < (today.year, today.month)


class SimulatedPaymentVault:
    """Stores opaque simulated payment instruments while rejecting raw PAN/CVV inputs."""

    SIM_PREFIX_MAP: tuple[tuple[str, SimulatedNetwork], ...] = (
        ("411111", SimulatedNetwork.SIM_VISA),
        ("400000", SimulatedNetwork.SIM_VISA),
        ("555555", SimulatedNetwork.SIM_MASTERCARD),
        ("510510", SimulatedNetwork.SIM_MASTERCARD),
        ("378282", SimulatedNetwork.SIM_AMEX),
    )

    def __init__(self) -> None:
        self._tokens: dict[str, VaultedPaymentMethod] = {}
        self._by_customer: dict[str, list[str]] = {}

    @classmethod
    def classify_simulated_prefix(cls, sim_bin: str) -> SimulatedNetwork:
        """Resolve a non-sensitive 6-digit sandbox BIN prefix to a simulated network."""
        cleaned = sim_bin.strip()
        if not cleaned.isdigit() or len(cleaned) != 6:
            raise ValidationError("sim_bin must be a 6-digit synthetic BIN prefix.")
        for prefix, network in cls.SIM_PREFIX_MAP:
            if cleaned == prefix:
                return network
        if cleaned.startswith("4"):
            return SimulatedNetwork.SIM_VISA
        if cleaned.startswith(("51", "52", "53", "54", "55")):
            return SimulatedNetwork.SIM_MASTERCARD
        if cleaned.startswith(("34", "37")):
            return SimulatedNetwork.SIM_AMEX
        return SimulatedNetwork.SIM_VISA

    @staticmethod
    def _guard_no_raw_pan(value: str) -> None:
        if _RAW_CARD_PAN_RE.search(value):
            raise ValidationError(
                "PCI safety violation: never pass real or full card PAN sequences into vault."
            )

    def vault_simulated_instrument(
        self,
        *,
        customer_user_id: str,
        synthetic_token: str,
        sim_bin: str = "411111",
        last4: str = "4242",
        exp_month: int = 12,
        exp_year: int = 2028,
        label: str = "Simulated Sandbox Card",
        make_default: bool = True,
        as_of: date | None = None,
    ) -> VaultedPaymentMethod:
        """Create an opaque vaulted instrument token rejecting raw PAN or expired metadata."""
        self._guard_no_raw_pan(synthetic_token)
        self._guard_no_raw_pan(label)

        if not (last4.isdigit() and len(last4) == 4):
            raise ValidationError("last4 must contain exactly 4 digits.")
        if not (1 <= exp_month <= 12):
            raise ValidationError("exp_month must be between 1 and 12.")
        if exp_year < 2020 or exp_year > 2050:
            raise ValidationError("exp_year is out of supported range.")

        today = as_of or datetime.now(UTC).date()
        if (exp_year, exp_month) < (today.year, today.month):
            raise ValidationError(
                "Simulated payment instrument expiry date is already in the past."
            )

        network = self.classify_simulated_prefix(sim_bin)
        existing_tokens = self._by_customer.get(customer_user_id, [])
        should_default = make_default or len(existing_tokens) == 0

        if should_default:
            for existing_ref in existing_tokens:
                old = self._tokens[existing_ref]
                if old.is_default:
                    self._tokens[existing_ref] = VaultedPaymentMethod(
                        payment_method_token=old.payment_method_token,
                        customer_user_id=old.customer_user_id,
                        network=old.network,
                        last4=old.last4,
                        exp_month=old.exp_month,
                        exp_year=old.exp_year,
                        label=old.label,
                        is_default=False,
                        is_revoked=old.is_revoked,
                        created_at=old.created_at,
                    )

        vaulted = VaultedPaymentMethod(
            payment_method_token=generate_reference("pm_sim"),
            customer_user_id=customer_user_id,
            network=network,
            last4=last4,
            exp_month=exp_month,
            exp_year=exp_year,
            label=label.strip()[:80],
            is_default=should_default,
            is_revoked=False,
        )
        self._tokens[vaulted.payment_method_token] = vaulted
        self._by_customer.setdefault(customer_user_id, []).append(vaulted.payment_method_token)
        return vaulted

    def get_for_charge(
        self,
        *,
        payment_method_token: str,
        customer_user_id: str,
        as_of: date | None = None,
    ) -> VaultedPaymentMethod:
        """Fetch an active, non-expired vaulted method owned by ``customer_user_id``."""
        item = self._tokens.get(payment_method_token)
        if item is None or item.customer_user_id != customer_user_id:
            raise NotFoundError(
                "Vaulted payment method not found.",
                details={"payment_method_token": payment_method_token},
            )
        if item.is_revoked:
            raise ConflictError("Vaulted payment method has been revoked.")
        if item.is_expired(as_of=as_of):
            raise ValidationError("Vaulted payment method has expired.")
        return item

    def list_customer_methods(
        self,
        customer_user_id: str,
        *,
        include_revoked: bool = False,
    ) -> list[VaultedPaymentMethod]:
        """List vaulted payment instruments belonging to a customer."""
        tokens = [self._tokens[ref] for ref in self._by_customer.get(customer_user_id, [])]
        if not include_revoked:
            tokens = [t for t in tokens if not t.is_revoked]
        return tokens

    def revoke_method(
        self, *, payment_method_token: str, customer_user_id: str
    ) -> VaultedPaymentMethod:
        """Permanently revoke a customer's vaulted payment method token."""
        item = self._tokens.get(payment_method_token)
        if item is None or item.customer_user_id != customer_user_id:
            raise NotFoundError("Vaulted payment method not found.")
        revoked = VaultedPaymentMethod(
            payment_method_token=item.payment_method_token,
            customer_user_id=item.customer_user_id,
            network=item.network,
            last4=item.last4,
            exp_month=item.exp_month,
            exp_year=item.exp_year,
            label=item.label,
            is_default=False,
            is_revoked=True,
            created_at=item.created_at,
        )
        self._tokens[payment_method_token] = revoked
        return revoked
