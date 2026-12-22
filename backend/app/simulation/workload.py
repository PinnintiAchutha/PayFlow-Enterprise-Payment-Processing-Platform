"""Deterministic synthetic multi-tenant financial workload generator."""

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import Currency, MerchantStatus, PaymentMethod, UserRole
from app.core.identifiers import generate_reference
from app.ledger.invariants import AccountingInvariantVerifier
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.service import PaymentService
from app.refunds.service import RefundService
from app.schemas.payments import PaymentInitiateRequest
from app.schemas.refunds import RefundCreateRequest
from app.schemas.settlements import SettlementScheduleRequest
from app.security.passwords import hash_password
from app.settlements.service import SettlementService


@dataclass(frozen=True, slots=True)
class SyntheticWorkloadSummary:
    """Summary counts produced by SyntheticWorkloadGenerator."""

    merchants_created: int
    customers_created: int
    payments_processed: int
    refunds_processed: int
    settlements_settled: int
    invariants_passed: bool


class SyntheticWorkloadGenerator:
    """Generates coherent end-to-end payment, refund, and settlement scenarios."""

    def __init__(self, session: Session, *, seed: int = 2026) -> None:
        self.session = session
        self.rng = random.Random(seed)

    def generate(
        self,
        *,
        merchant_count: int = 2,
        customer_count: int = 4,
        payments_per_customer: int = 2,
    ) -> SyntheticWorkloadSummary:
        """Populate reproducible financial activity verifying double-entry invariants."""
        tag = generate_reference("sim")
        aged_ts = datetime.now(UTC) - timedelta(days=60)
        merchants: list[Merchant] = []
        customers: list[User] = []

        for idx in range(merchant_count):
            owner = User(
                email=f"sim_m_{idx}_{tag}@example.com",
                username=f"sim_m_{idx}_{tag}",
                password_hash=hash_password("SimPass!2026", rounds=4),
                full_name=f"Sim Merchant Owner {idx + 1}",
                is_active=True,
                is_verified=True,
                created_at=aged_ts,
            )
            self.session.add(owner)
            self.session.flush()
            merch = Merchant(
                owner_user_id=owner.id,
                merchant_code=generate_reference("mrc"),
                business_name=f"Sim Store {idx + 1}",
                legal_name=f"Sim Store {idx + 1} LLC",
                registration_number=f"SIM-REG-{idx}-{tag}",
                business_category="retail",
                support_email=f"support_{idx}@example.com",
                country_code="US",
                status=MerchantStatus.VERIFIED.value,
                simulated_payout_account=f"SIM-BANK-00{idx + 1}",
            )
            self.session.add(merch)
            self.session.flush()
            merchants.append(merch)

        for idx in range(customer_count):
            cust = User(
                email=f"sim_c_{idx}_{tag}@example.com",
                username=f"sim_c_{idx}_{tag}",
                password_hash=hash_password("SimPass!2026", rounds=4),
                full_name=f"Sim Customer {idx + 1}",
                is_active=True,
                is_verified=True,
                created_at=aged_ts,
            )
            self.session.add(cust)
            self.session.flush()
            customers.append(cust)

        pay_svc = PaymentService(self.session)
        ref_svc = RefundService(self.session)
        stl_svc = SettlementService(self.session)

        payments_count = 0
        refunds_count = 0
        captured_ids: list[str] = []

        for cust in customers:
            for p_idx in range(payments_per_customer):
                merch = merchants[(p_idx + customers.index(cust)) % len(merchants)]
                dollars = self.rng.randint(25, 180)
                cents = self.rng.choice(["00", "25", "50", "75"])
                amt = Decimal(f"{dollars}.{cents}")
                is_late_high = p_idx == payments_per_customer - 1 and dollars > 170
                outcome = "decline" if is_late_high else None
                res, _ = pay_svc.initiate_payment(
                    customer_user_id=cust.id,
                    payload=PaymentInitiateRequest(
                        merchant_id=merch.id,
                        amount=amt,
                        currency=Currency.USD,
                        payment_method=PaymentMethod.SIMULATED_CARD,
                        simulated_token="tok_sim_4242",
                        auto_capture=True,
                        simulate_outcome=outcome,
                        description=f"Synthetic payment {tag}",
                    ),
                )
                payments_count += 1
                if str(res.status) == "captured":
                    captured_ids.append(res.id)

        admin_roles = frozenset({UserRole.ADMIN.value})
        if captured_ids:
            ref_target = captured_ids[0]
            ref_svc.create_refund(
                RefundCreateRequest(
                    payment_id=ref_target,
                    amount=Decimal("10.00"),
                    reason="Synthetic partial refund",
                ),
                actor_id=merchants[0].owner_user_id,
                actor_roles=admin_roles,
            )
            refunds_count += 1

        settlements_settled = 0
        for merch in merchants:
            try:
                batch = stl_svc.schedule_settlement(
                    SettlementScheduleRequest(merchant_id=merch.id, currency=Currency.USD)
                )
                settled = stl_svc.execute_settlement(batch.id)
                if str(settled.status) == "settled":
                    settlements_settled += 1
            except Exception:
                continue

        invariant_report = AccountingInvariantVerifier(self.session).verify_all()
        return SyntheticWorkloadSummary(
            merchants_created=len(merchants),
            customers_created=len(customers),
            payments_processed=payments_count,
            refunds_processed=refunds_count,
            settlements_settled=settlements_settled,
            invariants_passed=invariant_report.all_passed,
        )
