"""Role-based access control (RBAC) permission catalog and matrix."""

from enum import StrEnum

from app.core.constants import UserRole


class PermissionCode(StrEnum):
    """Granular permission codes across all PayFlow modules."""

    # Users & Merchants
    USERS_READ = "users:read"
    USERS_WRITE = "users:write"
    MERCHANTS_READ = "merchants:read"
    MERCHANTS_WRITE = "merchants:write"
    MERCHANTS_VERIFY = "merchants:verify"

    # Payments & Transactions
    PAYMENTS_INITIATE = "payments:initiate"
    PAYMENTS_CAPTURE = "payments:capture"
    PAYMENTS_CANCEL = "payments:cancel"
    PAYMENTS_READ = "payments:read"
    TRANSACTIONS_READ = "transactions:read"
    TRANSACTIONS_EXPORT = "transactions:export"

    # Refunds
    REFUNDS_CREATE = "refunds:create"
    REFUNDS_APPROVE = "refunds:approve"
    REFUNDS_READ = "refunds:read"

    # Wallets & Ledger
    WALLETS_READ = "wallets:read"
    WALLETS_TRANSACT = "wallets:transact"
    WALLETS_MANAGE = "wallets:manage"
    LEDGER_READ = "ledger:read"
    LEDGER_ADJUST = "ledger:adjust"

    # Fraud & Risk
    FRAUD_READ = "fraud:read"
    FRAUD_INVESTIGATE = "fraud:investigate"

    # Settlements & Reconciliation
    SETTLEMENTS_READ = "settlements:read"
    SETTLEMENTS_EXECUTE = "settlements:execute"
    RECONCILIATION_READ = "reconciliation:read"
    RECONCILIATION_RESOLVE = "reconciliation:resolve"

    # Reporting, Audit & Admin
    REPORTS_READ = "reports:read"
    REPORTS_EXPORT = "reports:export"
    AUDIT_READ = "audit:read"
    API_CLIENTS_MANAGE = "api_clients:manage"
    NOTIFICATIONS_READ = "notifications:read"
    ADMIN_DASHBOARD = "admin:dashboard"


ALL_PERMISSIONS: frozenset[str] = frozenset(p.value for p in PermissionCode)

DEFAULT_ROLE_PERMISSIONS: dict[UserRole, frozenset[str]] = {
    UserRole.SUPER_ADMIN: ALL_PERMISSIONS,
    UserRole.ADMIN: ALL_PERMISSIONS - {PermissionCode.LEDGER_ADJUST.value},
    UserRole.RISK_ANALYST: frozenset(
        {
            PermissionCode.PAYMENTS_READ.value,
            PermissionCode.TRANSACTIONS_READ.value,
            PermissionCode.FRAUD_READ.value,
            PermissionCode.FRAUD_INVESTIGATE.value,
            PermissionCode.MERCHANTS_READ.value,
            PermissionCode.AUDIT_READ.value,
            PermissionCode.NOTIFICATIONS_READ.value,
            PermissionCode.REPORTS_READ.value,
        }
    ),
    UserRole.FINANCE_OPERATOR: frozenset(
        {
            PermissionCode.PAYMENTS_READ.value,
            PermissionCode.TRANSACTIONS_READ.value,
            PermissionCode.TRANSACTIONS_EXPORT.value,
            PermissionCode.REFUNDS_READ.value,
            PermissionCode.REFUNDS_APPROVE.value,
            PermissionCode.LEDGER_READ.value,
            PermissionCode.SETTLEMENTS_READ.value,
            PermissionCode.SETTLEMENTS_EXECUTE.value,
            PermissionCode.RECONCILIATION_READ.value,
            PermissionCode.RECONCILIATION_RESOLVE.value,
            PermissionCode.REPORTS_READ.value,
            PermissionCode.REPORTS_EXPORT.value,
            PermissionCode.NOTIFICATIONS_READ.value,
        }
    ),
    UserRole.MERCHANT: frozenset(
        {
            PermissionCode.MERCHANTS_READ.value,
            PermissionCode.MERCHANTS_WRITE.value,
            PermissionCode.PAYMENTS_INITIATE.value,
            PermissionCode.PAYMENTS_CAPTURE.value,
            PermissionCode.PAYMENTS_CANCEL.value,
            PermissionCode.PAYMENTS_READ.value,
            PermissionCode.TRANSACTIONS_READ.value,
            PermissionCode.TRANSACTIONS_EXPORT.value,
            PermissionCode.REFUNDS_CREATE.value,
            PermissionCode.REFUNDS_READ.value,
            PermissionCode.WALLETS_READ.value,
            PermissionCode.SETTLEMENTS_READ.value,
            PermissionCode.REPORTS_READ.value,
            PermissionCode.REPORTS_EXPORT.value,
            PermissionCode.API_CLIENTS_MANAGE.value,
            PermissionCode.NOTIFICATIONS_READ.value,
        }
    ),
    UserRole.CUSTOMER: frozenset(
        {
            PermissionCode.PAYMENTS_INITIATE.value,
            PermissionCode.PAYMENTS_READ.value,
            PermissionCode.TRANSACTIONS_READ.value,
            PermissionCode.REFUNDS_CREATE.value,
            PermissionCode.REFUNDS_READ.value,
            PermissionCode.WALLETS_READ.value,
            PermissionCode.WALLETS_TRANSACT.value,
            PermissionCode.NOTIFICATIONS_READ.value,
        }
    ),
    UserRole.AUDITOR: frozenset(
        {
            PermissionCode.USERS_READ.value,
            PermissionCode.MERCHANTS_READ.value,
            PermissionCode.PAYMENTS_READ.value,
            PermissionCode.TRANSACTIONS_READ.value,
            PermissionCode.REFUNDS_READ.value,
            PermissionCode.WALLETS_READ.value,
            PermissionCode.LEDGER_READ.value,
            PermissionCode.FRAUD_READ.value,
            PermissionCode.SETTLEMENTS_READ.value,
            PermissionCode.RECONCILIATION_READ.value,
            PermissionCode.REPORTS_READ.value,
            PermissionCode.AUDIT_READ.value,
        }
    ),
}


def resolve_permissions_for_roles(roles: list[str]) -> list[str]:
    """Compute sorted union of permission strings for a list of role names."""
    granted: set[str] = set()
    for role_name in roles:
        try:
            role_enum = UserRole(role_name)
        except ValueError:
            continue
        granted |= DEFAULT_ROLE_PERMISSIONS.get(role_enum, frozenset())
    return sorted(granted)


def role_has_permission(role: UserRole, permission: PermissionCode | str) -> bool:
    """Return True if a role grants the specified permission."""
    perm_value = permission.value if isinstance(permission, PermissionCode) else permission
    return perm_value in DEFAULT_ROLE_PERMISSIONS.get(role, frozenset())
