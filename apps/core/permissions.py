"""Role-based permission matrix.

Permissions are ``"<area>.<action>"`` strings. A role maps to a set of allowed
permissions; ``"*"`` means everything. Every view must declare the permission it
needs via :func:`require_perm` (or :class:`PermRequiredMixin`).
"""
from __future__ import annotations

from functools import wraps

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

OWNER, ADMIN, ACCOUNTANT, BILLER, INVENTORY, VIEWER = (
    "owner", "admin", "accountant", "biller", "inventory", "viewer",
)

ROLE_CHOICES = [
    (OWNER, "Owner"),
    (ADMIN, "Admin"),
    (ACCOUNTANT, "Accountant"),
    (BILLER, "Sales / Biller"),
    (INVENTORY, "Inventory Manager"),
    (VIEWER, "Viewer"),
]

_VIEW_ALL = {
    "dashboard.view", "parties.view", "items.view", "sales.view", "purchases.view",
    "payments.view", "expenses.view", "ledger.view", "reports.view",
}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    OWNER: {"*"},
    ADMIN: {"*"} - set(),
    ACCOUNTANT: _VIEW_ALL | {
        "parties.manage", "sales.manage", "purchases.manage", "payments.manage",
        "expenses.manage", "ledger.manage", "reports.export", "items.manage",
    },
    BILLER: {
        "dashboard.view", "parties.view", "parties.manage", "items.view", "sales.view",
        "sales.manage", "payments.view", "payments.manage", "reports.view",
    },
    INVENTORY: {
        "dashboard.view", "items.view", "items.manage", "stock.manage", "purchases.view",
        "purchases.manage", "parties.view", "reports.view",
    },
    VIEWER: _VIEW_ALL,
}

# Only the owner may touch these regardless of the wildcard on ADMIN.
OWNER_ONLY = {"business.delete", "team.owner_change", "billing.plan"}


def role_allows(role: str, perm: str) -> bool:
    if perm in OWNER_ONLY:
        return role == OWNER
    allowed = ROLE_PERMISSIONS.get(role, set())
    return "*" in allowed or perm in allowed


def has_perm(request, perm: str) -> bool:
    membership = getattr(request, "membership", None)
    return bool(membership and membership.is_active and role_allows(membership.role, perm))


def require_perm(perm: str):
    """View decorator: login + active business + permission."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                # Imported lazily: django.contrib.auth.views must not load during app registry setup.
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if getattr(request, "business", None) is None:
                messages.info(request, "Please select or create a business first.")
                return redirect("tenants:select")
            if not has_perm(request, perm):
                raise PermissionDenied("You do not have permission to perform this action.")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
