"""Idempotent enterprise database seeder for local dev, demos, and onboarding."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import Currency, MerchantStatus, UserRole, WalletStatus
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.finance_compliance import LedgerAccount
from app.models.payments_wallets import Wallet, WalletTransaction
from app.models.users_merchants import Customer, Merchant
from app.security.passwords import hash_password
from app.services.auth_service import AuthService

SYSTEM_LEDGER_ACCOUNTS: tuple[tuple[str, str, str], ...] = (
    ("ASSET_PLATFORM_CLEARING", "Platform Clearing Asset", "asset"),
    ("ASSET_SETTLEMENT_TRANSIT", "Settlement In-Transit Asset", "asset"),
    ("LIAB_CUSTOMER_WALLETS", "Customer Virtual Wallets Liability", "liability"),
    ("LIAB_MERCHANT_PAYABLES", "Merchant Payables Liability", "liability"),
    ("REV_PLATFORM_FEES", "Platform Processing Fee Revenue", "revenue"),
    ("EXP_GATEWAY_FEES", "Simulated Gateway Processing Expense", "expense"),
)


@dataclass(frozen=True, slots=True)
class SeedResult:
    """Summary counts of entities created during seeding."""

    users_created: int
    merchants_created: int
    wallets_created: int
    ledger_accounts_created: int


class EnterpriseSeeder:
    """Idempotently populates RBAC, ledger chart of accounts, demo users, merchants, and wallets."""

    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.auth_service = AuthService(session, settings=self.settings)

    def seed_ledger_chart_of_accounts(self) -> int:
        """Create standard chart of accounts across supported base currencies."""
        created = 0
        for code_prefix, name, acct_type in SYSTEM_LEDGER_ACCOUNTS:
            for currency in (Currency.USD, Currency.EUR, Currency.GBP, Currency.INR):
                code = f"{code_prefix}_{currency.value}"
                exists = self.session.execute(
                    select(LedgerAccount).where(LedgerAccount.account_code == code)
                ).scalar_one_or_none()
                if exists is None:
                    self.session.add(
                        LedgerAccount(
                            account_code=code,
                            account_name=f"{name} ({currency.value})",
                            account_type=acct_type,
                            currency=currency.value,
                            balance=Decimal("0.0000"),
                        )
                    )
                    created += 1
        self.session.flush()
        return created

    def _ensure_user(
        self,
        *,
        email: str,
        username: str,
        full_name: str,
        role: UserRole,
        password: str = "PayFlowDemo!2026",
    ) -> tuple[User, bool]:
        existing = self.auth_service.users.get_by_email(email)
        if existing is not None:
            return existing, False

        user = User(
            email=email,
            username=username,
            password_hash=hash_password(password, rounds=self.settings.bcrypt_rounds),
            full_name=full_name,
            is_active=True,
            is_verified=True,
        )
        self.session.add(user)
        self.session.flush()

        role_obj = self.auth_service.roles.get_by_name(role.value)
        if role_obj is not None:
            self.auth_service.roles.assign_role_to_user(user=user, role=role_obj)
        return user, True

    def _ensure_wallet(
        self,
        *,
        owner_user_id: str,
        wallet_type: str,
        currency: Currency,
        initial_balance: Decimal,
        merchant_id: str | None = None,
    ) -> bool:
        stmt = select(Wallet).where(
            Wallet.owner_user_id == owner_user_id,
            Wallet.currency == currency.value,
            Wallet.wallet_type == wallet_type,
        )
        if self.session.execute(stmt).scalar_one_or_none() is not None:
            return False

        wallet = Wallet(
            wallet_reference=generate_reference("wal"),
            owner_user_id=owner_user_id,
            merchant_id=merchant_id,
            wallet_type=wallet_type,
            currency=currency.value,
            status=WalletStatus.ACTIVE.value,
            available_balance=initial_balance,
            pending_balance=Decimal("0.0000"),
        )
        self.session.add(wallet)
        if initial_balance > Decimal("0"):
            self.session.flush()
            self.session.add(
                WalletTransaction(
                    wallet_id=wallet.id,
                    reference=generate_reference("wtx"),
                    operation_type="credit",
                    amount=initial_balance,
                    currency=currency.value,
                    balance_before=Decimal("0.0000"),
                    balance_after=initial_balance,
                    description="Initial seeded wallet opening balance",
                )
            )
        return True

    def seed_all(self) -> SeedResult:
        """Execute complete idempotent seeding workflow."""
        self.auth_service.seed_rbac()
        ledger_created = self.seed_ledger_chart_of_accounts()

        users_created = 0
        merchants_created = 0
        wallets_created = 0

        seed_users = [
            (
                "admin@payflow.example.com",
                "payflow_admin",
                "Platform Super Admin",
                UserRole.SUPER_ADMIN,
            ),
            (
                "risk@payflow.example.com",
                "risk_analyst",
                "Senior Risk Analyst",
                UserRole.RISK_ANALYST,
            ),
            (
                "finance@payflow.example.com",
                "finance_ops",
                "Finance Operations",
                UserRole.FINANCE_OPERATOR,
            ),
            (
                "merchant1@payflow.example.com",
                "nova_merchant",
                "Nova Commerce Owner",
                UserRole.MERCHANT,
            ),
            (
                "merchant2@payflow.example.com",
                "apex_merchant",
                "Apex Cloud Owner",
                UserRole.MERCHANT,
            ),
            ("customer1@payflow.example.com", "alice_buyer", "Alice Buyer", UserRole.CUSTOMER),
            ("customer2@payflow.example.com", "bob_buyer", "Bob Buyer", UserRole.CUSTOMER),
        ]

        user_map: dict[str, User] = {}
        for email, username, full_name, role in seed_users:
            user, created = self._ensure_user(
                email=email,
                username=username,
                full_name=full_name,
                role=role,
            )
            user_map[username] = user
            if created:
                users_created += 1

        # Ensure customer profiles & funded simulated wallets
        customer_seeds = (
            ("alice_buyer", Decimal("5000.0000")),
            ("bob_buyer", Decimal("2500.0000")),
        )
        for uname, balance in customer_seeds:
            cust_user = user_map[uname]
            cust_exists = self.session.execute(
                select(Customer).where(Customer.user_id == cust_user.id)
            ).scalar_one_or_none()
            if cust_exists is None:
                self.session.add(
                    Customer(
                        user_id=cust_user.id,
                        customer_code=generate_reference("cus"),
                        kyc_tier="standard",
                        country_code="US",
                        default_currency=Currency.USD.value,
                        daily_spend_limit=Decimal("25000.0000"),
                    )
                )
            if self._ensure_wallet(
                owner_user_id=cust_user.id,
                wallet_type="customer",
                currency=Currency.USD,
                initial_balance=balance,
            ):
                wallets_created += 1

        # Ensure verified demo merchants + merchant wallets
        demo_merchants = [
            (
                "nova_merchant",
                "Nova Digital Store",
                "Nova Digital LLC",
                "REG-NOVA-001",
                "ecommerce",
            ),
            ("apex_merchant", "Apex SaaS Cloud", "Apex Cloud Inc", "REG-APEX-002", "saas"),
        ]
        for uname, bname, lname, reg_no, cat in demo_merchants:
            owner = user_map[uname]
            merchant = self.session.execute(
                select(Merchant).where(Merchant.registration_number == reg_no)
            ).scalar_one_or_none()
            if merchant is None:
                merchant = Merchant(
                    owner_user_id=owner.id,
                    merchant_code=generate_reference("mrc"),
                    business_name=bname,
                    legal_name=lname,
                    registration_number=reg_no,
                    business_category=cat,
                    support_email=f"support+{uname}@payflow.example.com",
                    settlement_currency=Currency.USD.value,
                    status=MerchantStatus.VERIFIED.value,
                )
                self.session.add(merchant)
                self.session.flush()
                merchants_created += 1

            if self._ensure_wallet(
                owner_user_id=owner.id,
                wallet_type="merchant",
                currency=Currency.USD,
                initial_balance=Decimal("0.0000"),
                merchant_id=merchant.id,
            ):
                wallets_created += 1

        self.session.commit()
        return SeedResult(
            users_created=users_created,
            merchants_created=merchants_created,
            wallets_created=wallets_created,
            ledger_accounts_created=ledger_created,
        )
