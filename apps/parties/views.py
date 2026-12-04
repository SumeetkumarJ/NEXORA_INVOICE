from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from apps.core.crud import Column, CrudConfig, build_crud
from apps.core.permissions import require_perm
from apps.core.utils import parse_date
from apps.ledger.services import party_balances, party_statement

from .forms import PartyForm
from .models import Party
from .services import sync_opening_balance


def _after_save(obj, form, request, created):
    changed = created or {"opening_balance", "opening_balance_type", "opening_balance_date", "party_type"} & set(
        form.changed_data
    )
    if changed:
        sync_opening_balance(obj, request.user)


def _balances(request, page):
    balances = party_balances(request.business)
    for party in page:
        party.balance = balances.get(party.pk, 0)
    return {}


config = CrudConfig(
    model=Party,
    form_class=PartyForm,
    title="Party",
    plural_title="Parties",
    url_ns="parties",
    view_perm="parties.view",
    manage_perm="parties.manage",
    columns=[
        Column("Name", "name", "link"),
        Column("Type", "get_party_type_display", "badge"),
        Column("Phone", "phone"),
        Column("GSTIN", "gstin"),
        Column("Balance", "balance", "balance", "right"),
        Column("Active", "is_active", "bool"),
    ],
    search_fields=["name", "phone", "gstin", "email"],
    filters={"type": "party_type", "active": "is_active"},
    ordering=("name",),
    after_save=_after_save,
    extra_list_context=_balances,
)
views = build_crud(config)


@require_perm("parties.view")
def statement(request, pk):
    party = get_object_or_404(Party.all_objects.filter(business=request.business), pk=pk)
    today = timezone.localdate()
    start = parse_date(request.GET.get("start"))
    end = parse_date(request.GET.get("end"), today)
    data = party_statement(request.business, party, start=start, end=end)
    return render(request, "parties/statement.html", {"party": party, "data": data, "start": start, "end": end})
