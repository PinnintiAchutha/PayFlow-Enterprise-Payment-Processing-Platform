"""Unit tests for PCI-free SimulatedPaymentVault, BIN routing, expiry & revocation."""

from datetime import date

import pytest

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.payments.vault import SimulatedNetwork, SimulatedPaymentVault


def test_vault_rejects_raw_pan_and_expired_cards() -> None:
    """Ensure PCI PAN patterns, expired dates, and bad last4 are blocked cleanly."""
    vault = SimulatedPaymentVault()
    today = date(2026, 9, 15)

    with pytest.raises(ValidationError, match="PCI safety violation"):
        vault.vault_simulated_instrument(
            customer_user_id="cust_1",
            synthetic_token="4111 1111 1111 1111",
            as_of=today,
        )

    with pytest.raises(ValidationError, match="past"):
        vault.vault_simulated_instrument(
            customer_user_id="cust_1",
            synthetic_token="tok_sim_expired",
            exp_month=8,
            exp_year=2026,
            as_of=today,
        )

    with pytest.raises(ValidationError, match="4 digits"):
        vault.vault_simulated_instrument(
            customer_user_id="cust_1",
            synthetic_token="tok_sim_bad4",
            last4="42",
            as_of=today,
        )


def test_vault_default_rotation_expiry_at_charge_and_revocation() -> None:
    """Verify default switching, BIN network lookup, ownership check, and revocation."""
    vault = SimulatedPaymentVault()
    ref_day = date(2026, 9, 15)

    m1 = vault.vault_simulated_instrument(
        customer_user_id="cust_1",
        synthetic_token="tok_sim_first",
        sim_bin="411111",
        last4="4242",
        exp_month=10,
        exp_year=2026,
        label="Primary Visa Sim",
        as_of=ref_day,
    )
    assert m1.network == SimulatedNetwork.SIM_VISA
    assert m1.is_default is True

    m2 = vault.vault_simulated_instrument(
        customer_user_id="cust_1",
        synthetic_token="tok_sim_second",
        sim_bin="378282",
        last4="0005",
        exp_month=12,
        exp_year=2028,
        label="Corp Amex Sim",
        make_default=True,
        as_of=ref_day,
    )
    assert m2.network == SimulatedNetwork.SIM_AMEX
    assert m2.is_default is True

    # First card lost default flag cleanly when second card became default
    methods = vault.list_customer_methods("cust_1")
    assert len(methods) == 2
    assert methods[0].is_default is False
    assert methods[1].is_default is True

    # Ownership guard prevents cust_2 from charging cust_1's token
    with pytest.raises(NotFoundError):
        vault.get_for_charge(
            payment_method_token=m2.payment_method_token,
            customer_user_id="cust_2",
            as_of=ref_day,
        )

    # First card becomes unusable once clock passes October 2026
    with pytest.raises(ValidationError, match="expired"):
        vault.get_for_charge(
            payment_method_token=m1.payment_method_token,
            customer_user_id="cust_1",
            as_of=date(2026, 11, 1),
        )

    # Revoking second card removes it from active list and blocks charge
    revoked = vault.revoke_method(
        payment_method_token=m2.payment_method_token,
        customer_user_id="cust_1",
    )
    assert revoked.is_revoked is True
    assert len(vault.list_customer_methods("cust_1", include_revoked=False)) == 1
    with pytest.raises(ConflictError, match="revoked"):
        vault.get_for_charge(
            payment_method_token=m2.payment_method_token,
            customer_user_id="cust_1",
            as_of=ref_day,
        )
