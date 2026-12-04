"""Double-entry posting engine and ledger queries.

Rules enforced here
-------------------
* Every entry must balance (sum of debits == sum of credits) - checked before
  *and* after insert inside the caller's transaction.
* Entries and lines are append-only (see ``AppendOnlyModel``).
* Corrections are made with :func:`reverse_entry`, never by editing.
* No posting on or before ``Business.books_locked_until``.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date as date_cls
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.exceptions import InvalidStateTransition, NexoraError, PeriodLocked, UnbalancedEntry
from apps.core.money import ZERO, money

from .models import ASSET, EQUITY, EXPENSE, INCOME, LIABILITY, Account, JournalEntry, JournalLine


@dataclass
class Line:
    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    party: object = None
    narration: str = ""


# ----------------------------------------------------------------- guards
def ensure_period_open(business, on_date: date_cls) -> None:
    lock = business.books_locked_until
    if lock and on_date <= lock:
        raise PeriodLocked(lock)


def get_account(business, system_code: str) -> Account:
    try:
        return Account.all_objects.get(business=business, system_code=system_code)
    except Account.DoesNotExist as exc:
        raise NexoraError(f"System account '{system_code}' is missing for this business.") from exc


# ----------------------------------------------------------------- posting
@transaction.atomic
def post_journal(
    *,
    business,
    date: date_cls,
    lines: list[Line],
    narration: str = "",
    reference: str = "",
    source_type: str = "",
    source_id: int | None = None,
    user=None,
    reverses: JournalEntry | None = None,
) -> JournalEntry:
    ensure_period_open(business, date)

    clean: list[Line] = []
    for ln in lines:
        debit, credit = money(ln.debit), money(ln.credit)
        if debit < 0 or credit < 0:
            raise NexoraError("Debit and credit amounts must not be negative.")
        if debit and credit:
            raise NexoraError("A journal line cannot have both a debit and a credit.")
        if not debit and not credit:
            continue  # silently drop zero lines (e.g. 0% tax)
        if ln.account.business_id != business.pk:
            raise NexoraError("Account belongs to a different business.")
        if ln.account.is_group or not ln.account.is_active:
            raise NexoraError(f"Cannot post to group/inactive account '{ln.account.name}'.")
        clean.append(Line(ln.account, debit, credit, ln.party, ln.narration))

    total_debit = sum((ln.debit for ln in clean), ZERO)
    total_credit = sum((ln.credit for ln in clean), ZERO)
    if len(clean) < 2:
        raise NexoraError("A journal entry needs at least two non-zero lines.")
    if total_debit != total_credit:
        raise UnbalancedEntry(total_debit, total_credit)

    entry = JournalEntry.all_objects.create(
        business=business,
        date=date,
        reference=reference,
        narration=narration[:255],
        source_type=source_type,
        source_id=source_id,
        reverses=reverses,
        created_by=user,
    )
    JournalLine.all_objects.bulk_create(
        [
            JournalLine(
                business=business,
                entry=entry,
                account=ln.account,
                party=ln.party,
                date=date,
                debit=ln.debit,
                credit=ln.credit,
                narration=ln.narration[:255],
                created_by=user,
            )
            for ln in clean
        ]
    )

    # Post-insert verification straight from the database.
    agg = JournalLine.all_objects.filter(entry=entry).aggregate(d=Sum("debit"), c=Sum("credit"))
    if (agg["d"] or ZERO) != (agg["c"] or ZERO):
        raise UnbalancedEntry(agg["d"], agg["c"])
    return entry


@transaction.atomic
def reverse_entry(entry: JournalEntry, *, user=None, on_date: date_cls | None = None, narration: str = "") -> JournalEntry:
    """Post the mirror image of ``entry``. An entry can be reversed only once."""
    if entry.reverses_id is not None:
        raise InvalidStateTransition("A reversal entry cannot itself be reversed.")
    if JournalEntry.all_objects.filter(reverses=entry).exists():
        raise InvalidStateTransition("This entry has already been reversed.")
    business = entry.business
    lines = [
        Line(
            account=ln.account,
            debit=ln.credit,
            credit=ln.debit,
            party=ln.party,
            narration=f"Reversal: {ln.narration}".strip(),
        )
        for ln in JournalLine.all_objects.filter(entry=entry).select_related("account", "party")
    ]
    return post_journal(
        business=business,
        date=on_date or entry.date,
        lines=lines,
        narration=narration or f"Reversal of {entry.reference or 'JE#' + str(entry.pk)}",
        reference=entry.reference,
        source_type=entry.source_type,
        source_id=entry.source_id,
        user=user,
        reverses=entry,
    )


# ----------------------------------------------------------------- queries
def _line_filter(business, *, start=None, end=None, **extra):
    q = Q(business=business, **extra)
    if start:
        q &= Q(date__gte=start)
    if end:
        q &= Q(date__lte=end)
    return q


def account_totals(business, *, start=None, end=None) -> dict[int, tuple[Decimal, Decimal]]:
    rows = (
        JournalLine.all_objects.filter(_line_filter(business, start=start, end=end))
        .values("account_id")
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    return {r["account_id"]: (r["d"] or ZERO, r["c"] or ZERO) for r in rows}


def signed_balance(account: Account, debit: Decimal, credit: Decimal) -> Decimal:
    """Balance in the account's natural direction (positive = normal side)."""
    return (debit - credit) if account.is_debit_normal else (credit - debit)


def trial_balance(business, as_of: date_cls | None = None) -> dict:
    as_of = as_of or timezone.localdate()
    totals = account_totals(business, end=as_of)
    rows = []
    total_dr = total_cr = ZERO
    for account in Account.all_objects.filter(business=business, is_group=False).order_by("code"):
        d, c = totals.get(account.pk, (ZERO, ZERO))
        net = d - c
        if net == 0 and d == 0 and c == 0:
            continue
        dr, cr = (net, ZERO) if net > 0 else (ZERO, -net)
        rows.append({"account": account, "debit": dr, "credit": cr})
        total_dr += dr
        total_cr += cr
    return {"rows": rows, "total_debit": total_dr, "total_credit": total_cr, "balanced": total_dr == total_cr, "as_of": as_of}


def account_ledger(business, account: Account, start=None, end=None) -> dict:
    """General-ledger view with opening balance and running balance (Dr positive)."""
    opening = ZERO
    if start:
        agg = JournalLine.all_objects.filter(business=business, account=account, date__lt=start).aggregate(
            d=Sum("debit"), c=Sum("credit")
        )
        opening = (agg["d"] or ZERO) - (agg["c"] or ZERO)
    lines = JournalLine.all_objects.filter(_line_filter(business, start=start, end=end, account=account)).select_related(
        "entry", "party"
    ).order_by("date", "id")
    running = opening
    out = []
    for ln in lines:
        running += ln.debit - ln.credit
        out.append({"line": ln, "running": running})
    return {"opening": opening, "rows": out, "closing": running}


def party_balance(business, party, as_of: date_cls | None = None) -> Decimal:
    """Receivable (+) / payable (-) balance for a party from the control accounts."""
    q = Q(business=business, party=party, account__system_code__in=("AR", "AP"))
    if as_of:
        q &= Q(date__lte=as_of)
    agg = JournalLine.all_objects.filter(q).aggregate(d=Sum("debit"), c=Sum("credit"))
    return (agg["d"] or ZERO) - (agg["c"] or ZERO)


def party_statement(business, party, start=None, end=None) -> dict:
    """Party ledger with opening, running balance and closing (Dr/receivable positive)."""
    base = Q(business=business, party=party, account__system_code__in=("AR", "AP"))
    opening = ZERO
    if start:
        agg = JournalLine.all_objects.filter(base, date__lt=start).aggregate(d=Sum("debit"), c=Sum("credit"))
        opening = (agg["d"] or ZERO) - (agg["c"] or ZERO)
    qs = JournalLine.all_objects.filter(base)
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    running = opening
    rows = []
    for ln in qs.select_related("entry").order_by("date", "id"):
        running += ln.debit - ln.credit
        rows.append({"line": ln, "running": running})
    return {"opening": opening, "rows": rows, "closing": running}


def party_balances(business, as_of: date_cls | None = None) -> dict[int, Decimal]:
    q = Q(business=business, party__isnull=False, account__system_code__in=("AR", "AP"))
    if as_of:
        q &= Q(date__lte=as_of)
    rows = JournalLine.all_objects.filter(q).values("party_id").annotate(d=Sum("debit"), c=Sum("credit"))
    return {r["party_id"]: (r["d"] or ZERO) - (r["c"] or ZERO) for r in rows}


def balance_by_type(business, *, start=None, end=None) -> dict[str, list[tuple[Account, Decimal]]]:
    """Natural-direction balances grouped by account type (for P&L / balance sheet)."""
    totals = account_totals(business, start=start, end=end)
    grouped: dict[str, list[tuple[Account, Decimal]]] = defaultdict(list)
    for account in Account.all_objects.filter(business=business, is_group=False).order_by("code"):
        d, c = totals.get(account.pk, (ZERO, ZERO))
        if d == 0 and c == 0:
            continue
        grouped[account.account_type].append((account, signed_balance(account, d, c)))
    return grouped


# ----------------------------------------------------------------- seeding
CHART = [
    # code, name, type, parent_code, system_code, group, cash_bank
    ("1000", "Assets", ASSET, None, "", True, ""),
    ("1010", "Cash in Hand", ASSET, "1000", "CASH", False, "cash"),
    ("1020", "Bank Account", ASSET, "1000", "BANK", False, "bank"),
    ("1100", "Accounts Receivable", ASSET, "1000", "AR", False, ""),
    ("1200", "Inventory", ASSET, "1000", "INVENTORY", False, ""),
    ("1300", "Input CGST", ASSET, "1000", "INPUT_CGST", False, ""),
    ("1310", "Input SGST", ASSET, "1000", "INPUT_SGST", False, ""),
    ("1320", "Input IGST", ASSET, "1000", "INPUT_IGST", False, ""),
    ("1330", "Input Cess", ASSET, "1000", "INPUT_CESS", False, ""),
    ("2000", "Liabilities", LIABILITY, None, "", True, ""),
    ("2100", "Accounts Payable", LIABILITY, "2000", "AP", False, ""),
    ("2200", "Output CGST", LIABILITY, "2000", "OUTPUT_CGST", False, ""),
    ("2210", "Output SGST", LIABILITY, "2000", "OUTPUT_SGST", False, ""),
    ("2220", "Output IGST", LIABILITY, "2000", "OUTPUT_IGST", False, ""),
    ("2230", "Output Cess", LIABILITY, "2000", "OUTPUT_CESS", False, ""),
    ("3000", "Equity", EQUITY, None, "", True, ""),
    ("3100", "Owner's Capital", EQUITY, "3000", "CAPITAL", False, ""),
    ("3200", "Opening Balance Equity", EQUITY, "3000", "OPENING_EQUITY", False, ""),
    ("3300", "Retained Earnings", EQUITY, "3000", "RETAINED", False, ""),
    ("4000", "Income", INCOME, None, "", True, ""),
    ("4100", "Sales", INCOME, "4000", "SALES", False, ""),
    ("4200", "Sales Returns", INCOME, "4000", "SALES_RETURNS", False, ""),
    ("4300", "Other Income", INCOME, "4000", "OTHER_INCOME", False, ""),
    ("5000", "Cost of Goods Sold", EXPENSE, None, "", True, ""),
    ("5100", "Cost of Goods Sold", EXPENSE, "5000", "COGS", False, ""),
    ("5200", "Purchases (non-stock)", EXPENSE, "5000", "PURCHASES", False, ""),
    ("6000", "Operating Expenses", EXPENSE, None, "", True, ""),
    ("6100", "Rent", EXPENSE, "6000", "", False, ""),
    ("6200", "Salaries & Wages", EXPENSE, "6000", "", False, ""),
    ("6300", "Electricity & Utilities", EXPENSE, "6000", "", False, ""),
    ("6400", "Office & Admin", EXPENSE, "6000", "", False, ""),
    ("6500", "Transport & Freight", EXPENSE, "6000", "", False, ""),
    ("6600", "Marketing & Advertising", EXPENSE, "6000", "", False, ""),
    ("6700", "Repairs & Maintenance", EXPENSE, "6000", "", False, ""),
    ("6800", "Bank Charges", EXPENSE, "6000", "", False, ""),
    ("6900", "Round Off", EXPENSE, "6000", "ROUND_OFF", False, ""),
    ("6950", "Stock Adjustment / Shrinkage", EXPENSE, "6000", "STOCK_ADJUSTMENT", False, ""),
]


def seed_chart_of_accounts(business) -> dict[str, Account]:
    """Create the default chart for a new business (idempotent)."""
    by_code: dict[str, Account] = {}
    for code, name, a_type, parent_code, system_code, is_group, kind in CHART:
        account, _ = Account.all_objects.get_or_create(
            business=business,
            code=code,
            defaults=dict(
                name=name,
                account_type=a_type,
                parent=by_code.get(parent_code) if parent_code else None,
                system_code=system_code,
                is_system=bool(system_code) or is_group,
                is_group=is_group,
                cash_bank_kind=kind,
            ),
        )
        by_code[code] = account
    return by_code
