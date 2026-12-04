from datetime import date
from decimal import Decimal as D

import pytest

from apps.core.exceptions import ImmutableRecord, InvalidStateTransition, NexoraError, PeriodLocked, UnbalancedEntry
from apps.ledger.models import JournalEntry, JournalLine
from apps.ledger.services import (
    Line,
    account_ledger,
    get_account,
    party_balance,
    post_journal,
    reverse_entry,
    trial_balance,
)
from tests.factories import TODAY, make_party

pytestmark = pytest.mark.django_db


def accounts(business):
    return get_account(business, "CASH"), get_account(business, "SALES"), get_account(business, "CAPITAL")


def test_balanced_entry_posts(business, owner):
    cash, sales, _ = accounts(business)
    entry = post_journal(
        business=business, date=TODAY, lines=[Line(cash, debit=D("100")), Line(sales, credit=D("100"))], user=owner
    )
    assert JournalLine.all_objects.filter(entry=entry).count() == 2
    assert trial_balance(business, TODAY)["balanced"]


def test_unbalanced_entry_is_rejected_and_leaves_nothing(business):
    cash, sales, _ = accounts(business)
    with pytest.raises(UnbalancedEntry):
        post_journal(business=business, date=TODAY, lines=[Line(cash, debit=D("100")), Line(sales, credit=D("99.99"))])
    assert JournalEntry.all_objects.filter(business=business).count() == 0


@pytest.mark.parametrize(
    "lines",
    [
        lambda c, s: [Line(c, debit=D("5"), credit=D("5")), Line(s, credit=D("0"))],  # both sides
        lambda c, s: [Line(c, debit=D("5"))],  # single line
        lambda c, s: [Line(c, debit=D("-5")), Line(s, credit=D("-5"))],  # negative
        lambda c, s: [Line(c, debit=D("0")), Line(s, credit=D("0"))],  # all zero
    ],
)
def test_malformed_entries_are_rejected(business, lines):
    cash, sales, _ = accounts(business)
    with pytest.raises(NexoraError):
        post_journal(business=business, date=TODAY, lines=lines(cash, sales))


def test_cannot_post_to_group_or_foreign_accounts(business, other_business):
    cash, _, _ = accounts(business)
    group = get_account(business, "CASH").parent  # "Assets" group
    with pytest.raises(NexoraError):
        post_journal(business=business, date=TODAY, lines=[Line(group, debit=D("1")), Line(cash, credit=D("1"))])
    foreign = get_account(other_business, "CASH")
    with pytest.raises(NexoraError):
        post_journal(business=business, date=TODAY, lines=[Line(foreign, debit=D("1")), Line(cash, credit=D("1"))])


def test_posted_entries_are_immutable(business):
    cash, sales, _ = accounts(business)
    entry = post_journal(business=business, date=TODAY, lines=[Line(cash, debit=D("10")), Line(sales, credit=D("10"))])
    line = JournalLine.all_objects.filter(entry=entry).first()
    line.debit = D("999")
    with pytest.raises(ImmutableRecord):
        line.save()
    with pytest.raises(ImmutableRecord):
        line.delete()
    with pytest.raises(ImmutableRecord):
        JournalLine.all_objects.filter(entry=entry).update(debit=D("1"))
    with pytest.raises(ImmutableRecord):
        JournalLine.all_objects.filter(entry=entry).delete()
    with pytest.raises(ImmutableRecord):
        entry.narration = "changed"
        entry.save()
    with pytest.raises(ImmutableRecord):
        JournalEntry.all_objects.filter(pk=entry.pk).delete()


def test_period_lock_blocks_posting_on_and_before_lock_date(business):
    cash, sales, _ = accounts(business)
    business.books_locked_until = date(2026, 3, 31)
    business.save()
    for blocked in (date(2026, 3, 31), date(2026, 1, 1)):
        with pytest.raises(PeriodLocked):
            post_journal(business=business, date=blocked, lines=[Line(cash, debit=D("1")), Line(sales, credit=D("1"))])
    post_journal(business=business, date=date(2026, 4, 1), lines=[Line(cash, debit=D("1")), Line(sales, credit=D("1"))])


def test_reversal_mirrors_entry_and_nets_to_zero(business):
    cash, sales, _ = accounts(business)
    entry = post_journal(business=business, date=TODAY, lines=[Line(cash, debit=D("250")), Line(sales, credit=D("250"))])
    reversal = reverse_entry(entry)
    assert reversal.reverses_id == entry.pk
    tb = trial_balance(business, TODAY)
    assert tb["rows"] == [] or all(r["debit"] == 0 and r["credit"] == 0 for r in tb["rows"])
    assert account_ledger(business, cash)["closing"] == 0


def test_entry_can_only_be_reversed_once_and_reversals_are_final(business):
    cash, sales, _ = accounts(business)
    entry = post_journal(business=business, date=TODAY, lines=[Line(cash, debit=D("5")), Line(sales, credit=D("5"))])
    reversal = reverse_entry(entry)
    with pytest.raises(InvalidStateTransition):
        reverse_entry(entry)
    with pytest.raises(InvalidStateTransition):
        reverse_entry(reversal)


def test_reversal_in_locked_period_is_refused(business):
    cash, sales, _ = accounts(business)
    entry = post_journal(business=business, date=date(2026, 2, 1), lines=[Line(cash, debit=D("5")), Line(sales, credit=D("5"))])
    business.books_locked_until = date(2026, 3, 31)
    business.save()
    with pytest.raises(PeriodLocked):
        reverse_entry(entry)
    reverse_entry(entry, on_date=date(2026, 4, 2))  # explicit date in an open period is fine


def test_trial_balance_columns_and_signs(business):
    cash, sales, capital = accounts(business)
    post_journal(business=business, date=TODAY, lines=[Line(cash, debit=D("1000")), Line(capital, credit=D("1000"))])
    post_journal(business=business, date=TODAY, lines=[Line(cash, debit=D("300")), Line(sales, credit=D("300"))])
    tb = trial_balance(business, TODAY)
    by_name = {r["account"].system_code: r for r in tb["rows"]}
    assert by_name["CASH"]["debit"] == D("1300.00") and by_name["CASH"]["credit"] == 0
    assert by_name["SALES"]["credit"] == D("300.00")
    assert tb["total_debit"] == tb["total_credit"] == D("1300.00")


def test_party_balance_uses_control_accounts_only(business):
    customer = make_party(business, "Debtor", opening="500", opening_type="DR")
    supplier = make_party(business, "Creditor", kind="supplier", opening="200", opening_type="CR")
    assert party_balance(business, customer) == D("500.00")
    assert party_balance(business, supplier) == D("-200.00")


def test_opening_balance_edit_reverses_and_reposts(business, owner):
    customer = make_party(business, "Debtor", opening="500", opening_type="DR")
    customer.opening_balance = D("800")
    customer.save()
    from apps.parties.services import sync_opening_balance

    sync_opening_balance(customer, owner)
    assert party_balance(business, customer) == D("800.00")
    assert trial_balance(business)["balanced"]
    # history is preserved: original + reversal + new
    assert JournalEntry.all_objects.filter(business=business, source_type="party_opening").count() == 3
