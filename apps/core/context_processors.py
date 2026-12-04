from django.conf import settings
from django.urls import reverse

PALETTE_LINKS = [
    ("Dashboard", "core:dashboard"),
    ("New sales invoice", "billing:create"),
    ("Sales invoices", "billing:list"),
    ("New purchase bill", "purchases:create"),
    ("Purchase bills", "purchases:list"),
    ("Receive payment", "payments:create"),
    ("Record expense", "expenses:create"),
    ("Parties", "parties:list"),
    ("New party", "parties:create"),
    ("Items", "inventory:items:list"),
    ("New item", "inventory:items:create"),
    ("Low stock", "inventory:low_stock"),
    ("Chart of accounts", "ledger:accounts"),
    ("Journal", "ledger:journal_list"),
    ("Reports", "reports:index"),
    ("Business settings", "tenants:settings"),
]


def nexora(request):
    business = getattr(request, "business", None)
    memberships = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        memberships = list(
            user.memberships.filter(is_active=True, business__is_active=True).select_related("business")
        )
    palette = []
    if business is not None:
        palette = [{"label": label, "url": reverse(name)} for label, name in PALETTE_LINKS]
    return {
        "palette_links": palette,
        "active_business": business,
        "active_membership": getattr(request, "membership", None),
        "user_memberships": memberships,
        "NEXORA_USE_CDN": settings.NEXORA_USE_CDN,
    }
