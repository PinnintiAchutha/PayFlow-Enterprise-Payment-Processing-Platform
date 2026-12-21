"""Simulated payout rail selection, SLA estimation, and masked instruction builder."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.masking import mask_account_reference
from app.core.money import quantize_amount, validate_positive_amount


class SimulatedPayoutRail(StrEnum):
    """Offline simulated settlement clearing rails."""

    SIM_ACH = "sim_ach"
    SIM_SEPA = "sim_sepa"
    SIM_IMPS_UPI = "sim_imps_upi"
    SIM_WIRE = "sim_wire"


@dataclass(frozen=True, slots=True)
class PayoutInstruction:
    """Generated simulated settlement payout instruction with masked destination."""

    instruction_reference: str
    settlement_reference: str
    rail: SimulatedPayoutRail
    currency: Currency
    payout_amount: Decimal
    rail_fee: Decimal
    net_disbursement: Decimal
    estimated_clearing_hours: int
    masked_destination: str


class SimulatedPayoutRouter:
    """Routes verified merchant settlements onto the optimal simulated clearing rail."""

    def select_rail(
        self,
        *,
        currency: Currency,
        amount: Decimal,
        urgent: bool = False,
    ) -> SimulatedPayoutRail:
        """Select simulated rail by currency, urgency, and high-value thresholds."""
        if urgent or amount >= Decimal("100000.00"):
            return SimulatedPayoutRail.SIM_WIRE
        if currency == Currency.EUR:
            return SimulatedPayoutRail.SIM_SEPA
        if currency == Currency.INR:
            return SimulatedPayoutRail.SIM_IMPS_UPI
        return SimulatedPayoutRail.SIM_ACH

    def build_instruction(
        self,
        *,
        settlement_reference: str,
        currency: Currency,
        payout_amount: Decimal,
        destination_account: str | None,
        urgent: bool = False,
    ) -> PayoutInstruction:
        """Create formatted payout instruction with masked account and Decimal rail fee."""
        amt = validate_positive_amount(payout_amount, currency)
        if not destination_account or not destination_account.strip():
            raise ValidationError("Merchant payout destination reference is required.")

        rail = self.select_rail(currency=currency, amount=amt, urgent=urgent)
        fee_map = {
            SimulatedPayoutRail.SIM_ACH: Decimal("0.50"),
            SimulatedPayoutRail.SIM_SEPA: Decimal("0.35"),
            SimulatedPayoutRail.SIM_IMPS_UPI: Decimal("0.00"),
            SimulatedPayoutRail.SIM_WIRE: Decimal("15.00"),
        }
        sla_map = {
            SimulatedPayoutRail.SIM_ACH: 24,
            SimulatedPayoutRail.SIM_SEPA: 12,
            SimulatedPayoutRail.SIM_IMPS_UPI: 1,
            SimulatedPayoutRail.SIM_WIRE: 4,
        }
        rail_fee = quantize_amount(fee_map[rail], currency)
        net_disb = quantize_amount(amt - rail_fee, currency)
        if net_disb <= Decimal("0"):
            raise ValidationError("Settlement amount is insufficient to cover payout rail fee.")

        return PayoutInstruction(
            instruction_reference=generate_reference("pin"),
            settlement_reference=settlement_reference,
            rail=rail,
            currency=currency,
            payout_amount=amt,
            rail_fee=rail_fee,
            net_disbursement=net_disb,
            estimated_clearing_hours=sla_map[rail],
            masked_destination=mask_account_reference(destination_account),
        )
