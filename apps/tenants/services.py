"""Business lifecycle and document numbering services."""
from __future__ import annotations

from datetime import date

from django.db import IntegrityError, transaction

from apps.core.exceptions import NexoraError
from apps.core.numbering import financial_year_label, format_document_number
from apps.core.permissions import OWNER
from apps.core.tenancy import business_context

from .models import DOC_TYPES, Business, Membership, NumberSeries
from .plans import check_limit


@transaction.atomic
def create_business(*, owner, name: str, state: str = "27", gstin: str = "", load_sample_data: bool = False, **extra):
    """Create a business, make ``owner`` its Owner, and seed all defaults."""
    from apps.inventory.models import Unit, Warehouse
    from apps.ledger.services import seed_chart_of_accounts

    owned = Membership.objects.filter(user=owner, role=OWNER, is_active=True).count()
    if owned and _all_free(owner):
        check_limit("free", "max_businesses", owned, "business(es)")

    business = Business.objects.create(name=name, legal_name=name, state=state, gstin=gstin, **extra)
    Membership.objects.create(user=owner, business=business, role=OWNER)
    with business_context(business):
        seed_chart_of_accounts(business)
        for unit_name, symbol in DEFAULT_UNITS:
            Unit.objects.create(name=unit_name, symbol=symbol, created_by=owner)
        Warehouse.objects.create(name="Main Warehouse", is_default=True, created_by=owner)
        if load_sample_data:
            from .sample_data import load_sample_data as _load

            _load(business, owner)
    return business


def _all_free(user) -> bool:
    return not Membership.objects.filter(user=user, role=OWNER, is_active=True).exclude(business__plan="free").exists()


DEFAULT_UNITS = [
    ("Numbers", "NOS"), ("Pieces", "PCS"), ("Kilogram", "KG"), ("Gram", "GM"), ("Litre", "LTR"),
    ("Metre", "MTR"), ("Box", "BOX"), ("Dozen", "DOZ"), ("Packet", "PKT"), ("Hour", "HRS"),
]


def add_member(*, business: Business, email: str, role: str) -> Membership:
    """Attach an existing user to a business (plan user limits apply)."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    user = User.objects.filter(email__iexact=email.strip()).first()
    if user is None:
        raise NexoraError("No NEXORA account exists for that email. Ask them to sign up first.")
    existing = Membership.objects.filter(business=business, user=user).first()
    if existing is not None:
        if existing.is_active:
            raise NexoraError("This user is already a member of the business.")
        check_limit(
            business.plan, "max_users", Membership.objects.filter(business=business, is_active=True).count(), "users"
        )
        existing.is_active = True
        existing.role = role
        existing.save(update_fields=["is_active", "role", "updated_at"])
        return existing
    check_limit(
        business.plan, "max_users", Membership.objects.filter(business=business, is_active=True).count(), "users"
    )
    return Membership.objects.create(user=user, business=business, role=role)


def change_member_role(*, business: Business, membership: Membership, role: str, active: bool = True) -> Membership:
    """Update role/active flag, never leaving a business without an active owner."""
    if membership.business_id != business.pk:
        raise NexoraError("Membership belongs to another business.")
    if membership.role == OWNER and (role != OWNER or not active):
        other_owners = (
            Membership.objects.filter(business=business, role=OWNER, is_active=True)
            .exclude(pk=membership.pk)
            .count()
        )
        if other_owners == 0:
            raise NexoraError("A business must keep at least one active owner.")
    membership.role = role
    membership.is_active = active
    membership.save(update_fields=["role", "is_active", "updated_at"])
    return membership


def next_document_number(business: Business, doc_type: str, on_date: date) -> str:
    """Return the next gap-free number, e.g. ``INV-2026-27-0001``.

    Must run inside ``transaction.atomic``: the series row is locked with
    ``SELECT ... FOR UPDATE`` until the surrounding transaction ends, so two
    concurrent finalizations can never receive the same number, and a rollback
    gives the number back (no gaps).
    """
    if doc_type not in DOC_TYPES:
        raise ValueError(f"Unknown document type: {doc_type}")
    fy = financial_year_label(on_date, business.financial_year_start_month)
    qs = NumberSeries.all_objects.select_for_update().filter(business=business, doc_type=doc_type, fy_label=fy)
    series = qs.first()
    if series is None:
        try:
            with transaction.atomic():
                NumberSeries.all_objects.create(business=business, doc_type=doc_type, fy_label=fy)
        except IntegrityError:
            pass  # another transaction created it first
        series = qs.get()
    series.current_value += 1
    series.save(update_fields=["current_value", "updated_at"])
    return format_document_number(business.number_format, business.prefix_for(doc_type), fy, series.current_value)
