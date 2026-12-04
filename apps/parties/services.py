from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.core.money import ZERO, money
from apps.ledger.models import JournalEntry
from apps.ledger.services import Line, get_account, post_journal, reverse_entry

from .models import CR, DR, SUPPLIER, Party

SOURCE = "party_opening"


@transaction.atomic
def sync_opening_balance(party: Party, user=None) -> JournalEntry | None:
    """(Re)post the party's opening balance.

    Any previous opening entry is reversed first so history stays intact.
    Customers use Accounts Receivable, suppliers Accounts Payable; the other side
    is Opening Balance Equity.
    """
    business = party.business
    for old in JournalEntry.all_objects.filter(
        business=business, source_type=SOURCE, source_id=party.pk, reverses__isnull=True, reversal__isnull=True
    ):
        reverse_entry(old, user=user, narration=f"Opening balance revised for {party.name}")

    amount = money(party.opening_balance)
    if amount == ZERO:
        return None
    control = get_account(business, "AP" if party.party_type == SUPPLIER else "AR")
    equity = get_account(business, "OPENING_EQUITY")
    on_date = party.opening_balance_date or timezone.localdate()
    if party.opening_balance_type == DR:
        lines = [Line(control, debit=amount, party=party), Line(equity, credit=amount)]
    else:
        lines = [Line(equity, debit=amount), Line(control, credit=amount, party=party)]
    return post_journal(
        business=business,
        date=on_date,
        lines=lines,
        narration=f"Opening balance - {party.name}",
        reference=f"OB-{party.pk}",
        source_type=SOURCE,
        source_id=party.pk,
        user=user,
    )


__all__ = ["sync_opening_balance", "CR", "DR"]
