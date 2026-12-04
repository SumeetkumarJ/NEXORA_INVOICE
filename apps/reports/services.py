"""Report builders. Each returns a :class:`Report` that renders to HTML/CSV/XLSX."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import F, Sum
from django.utils import timezone

from apps.billing.models import CREDIT_NOTE, INVOICE, Invoice, InvoiceItem
from apps.core.documents import POSTED
from apps.core.money import ZERO, money
from apps.inventory.models import Item
from apps.ledger.models import ASSET, EQUITY, EXPENSE, INCOME, LIABILITY, JournalLine
from apps.ledger.services import account_totals, balance_by_type, party_balances, signed_balance, trial_balance
from apps.parties.models import Party
from apps.purchases.models import BILL, DEBIT_NOTE, PurchaseBill


@dataclass
class Section:
    title: str


@dataclass
class Total:
    cells: list


@dataclass
class Report:
    title: str
    headers: list[str]
    rows: list = field(default_factory=list)
    subtitle: str = ""
    numeric: set[int] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)
    balanced: bool | None = None

    def flat_rows(self) -> list[list]:
        """Plain rows for CSV/XLSX (sections and totals included as text/values)."""
        out = []
        width = len(self.headers)
        for row in self.rows:
            if isinstance(row, Section):
                out.append([row.title] + [""] * (width - 1))
            elif isinstance(row, Total):
                out.append(list(row.cells))
            else:
                out.append(list(row))
        return out


def _sum(values) -> Decimal:
    return sum(values, ZERO)


# ------------------------------------------------------------ financial
def report_trial_balance(business, as_of: date) -> Report:
    tb = trial_balance(business, as_of)
    rows = [[r["account"].code, r["account"].name, r["account"].get_account_type_display(), r["debit"], r["credit"]]
            for r in tb["rows"]]
    rows.append(Total(["", "Total", "", tb["total_debit"], tb["total_credit"]]))
    return Report(
        title="Trial Balance", subtitle=f"As of {as_of:%d %b %Y}",
        headers=["Code", "Account", "Type", "Debit", "Credit"], rows=rows, numeric={3, 4}, balanced=tb["balanced"],
    )


def _type_rows(grouped, a_type, label) -> tuple[list, Decimal]:
    items = grouped.get(a_type, [])
    rows: list = [Section(label)]
    for account, balance in items:
        rows.append([account.code, account.name, balance])
    total = _sum(b for _, b in items)
    rows.append(Total(["", f"Total {label}", total]))
    return rows, total


def report_profit_and_loss(business, start: date, end: date) -> Report:
    grouped = balance_by_type(business, start=start, end=end)
    income_rows, income = _type_rows(grouped, INCOME, "Income")
    cogs = [(a, b) for a, b in grouped.get(EXPENSE, []) if a.code.startswith("5")]
    opex = [(a, b) for a, b in grouped.get(EXPENSE, []) if not a.code.startswith("5")]
    rows: list = list(income_rows)
    rows.append(Section("Cost of Goods Sold"))
    rows.extend([a.code, a.name, b] for a, b in cogs)
    total_cogs = _sum(b for _, b in cogs)
    rows.append(Total(["", "Total Cost of Goods Sold", total_cogs]))
    gross = income - total_cogs
    rows.append(Total(["", "Gross Profit", gross]))
    rows.append(Section("Operating Expenses"))
    rows.extend([a.code, a.name, b] for a, b in opex)
    total_opex = _sum(b for _, b in opex)
    rows.append(Total(["", "Total Operating Expenses", total_opex]))
    rows.append(Total(["", "Net Profit / (Loss)", gross - total_opex]))
    return Report(
        title="Profit & Loss", subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["Code", "Account", "Amount"], rows=rows, numeric={2},
    )


def report_balance_sheet(business, as_of: date) -> Report:
    grouped = balance_by_type(business, end=as_of)
    asset_rows, assets = _type_rows(grouped, ASSET, "Assets")
    liab_rows, liabilities = _type_rows(grouped, LIABILITY, "Liabilities")
    equity_rows, equity = _type_rows(grouped, EQUITY, "Equity")
    income = _sum(b for _, b in grouped.get(INCOME, []))
    expense = _sum(b for _, b in grouped.get(EXPENSE, []))
    earnings = income - expense
    rows = list(asset_rows) + liab_rows + equity_rows
    rows.append(["", "Current earnings (not yet closed)", earnings])
    rows.append(Total(["", "Total Liabilities + Equity + Earnings", liabilities + equity + earnings]))
    return Report(
        title="Balance Sheet", subtitle=f"As of {as_of:%d %b %Y}", headers=["Code", "Account", "Amount"], rows=rows,
        numeric={2}, balanced=assets == liabilities + equity + earnings,
    )


def report_day_book(business, start: date, end: date) -> Report:
    lines = (
        JournalLine.all_objects.filter(business=business, date__gte=start, date__lte=end)
        .select_related("entry", "account", "party").order_by("date", "entry_id", "id")
    )
    rows = [[ln.date, ln.entry.reference or f"JE#{ln.entry_id}", ln.account.name, ln.party.name if ln.party else "",
             ln.entry.narration, ln.debit, ln.credit] for ln in lines]
    rows.append(Total(["", "", "", "", "Total", _sum(ln.debit for ln in lines), _sum(ln.credit for ln in lines)]))
    return Report(
        title="Day Book", subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["Date", "Voucher", "Account", "Party", "Narration", "Debit", "Credit"], rows=rows, numeric={5, 6},
    )


# ------------------------------------------------------------ receivables
BUCKETS = [("Not due", None), ("1-30", 30), ("31-60", 60), ("61-90", 90), ("90+", None)]


def _bucket_index(days_overdue: int) -> int:
    if days_overdue <= 0:
        return 0
    if days_overdue <= 30:
        return 1
    if days_overdue <= 60:
        return 2
    if days_overdue <= 90:
        return 3
    return 4


def report_aging(business, kind: str, as_of: date) -> Report:
    """kind: 'receivable' (customers) or 'payable' (suppliers)."""
    if kind == "receivable":
        docs = Invoice.all_objects.filter(business=business, doc_type=INVOICE)
    else:
        docs = PurchaseBill.all_objects.filter(business=business, doc_type=BILL)
    docs = docs.filter(status=POSTED, date__lte=as_of, amount_paid__lt=F("grand_total")).select_related("party")
    per_party: dict[int, dict] = {}
    for doc in docs:
        due = doc.due_date or doc.date
        bucket = _bucket_index((as_of - due).days)
        slot = per_party.setdefault(doc.party_id, {"name": doc.party.name, "b": [ZERO] * 5})
        slot["b"][bucket] += doc.balance_due
    rows = []
    totals = [ZERO] * 5
    for slot in sorted(per_party.values(), key=lambda s: s["name"].lower()):
        rows.append([slot["name"], *slot["b"], _sum(slot["b"])])
        totals = [t + v for t, v in zip(totals, slot["b"], strict=True)]
    rows.append(Total(["Total", *totals, _sum(totals)]))
    title = "Receivables Ageing" if kind == "receivable" else "Payables Ageing"
    return Report(
        title=title, subtitle=f"As of {as_of:%d %b %Y} (days past due date)",
        headers=["Party", "Not due", "1-30", "31-60", "61-90", "90+", "Total"], rows=rows, numeric={1, 2, 3, 4, 5, 6},
        notes=["Unallocated advances and credit notes are not netted here; see Party Balances."],
    )


def report_party_balances(business, as_of: date) -> Report:
    balances = party_balances(business, as_of)
    parties = {p.pk: p for p in Party.all_objects.filter(business=business, pk__in=balances.keys())}
    receive = pay = ZERO
    rows = []
    for pk, bal in sorted(balances.items(), key=lambda kv: parties[kv[0]].name.lower()):
        if bal == 0:
            continue
        party = parties[pk]
        rows.append([party.name, party.get_party_type_display(), party.phone, bal if bal > 0 else ZERO, -bal if bal < 0 else ZERO])
        receive += bal if bal > 0 else ZERO
        pay += -bal if bal < 0 else ZERO
    rows.append(Total(["Total", "", "", receive, pay]))
    return Report(
        title="Party Balances", subtitle=f"As of {as_of:%d %b %Y}",
        headers=["Party", "Type", "Phone", "To receive", "To pay"], rows=rows, numeric={3, 4},
    )


# ------------------------------------------------------------ registers
def _register(docs, title: str, start: date, end: date, number_label: str) -> Report:
    rows = []
    taxable = tax = grand = ZERO
    for d in docs:
        sign = -1 if d.doc_type in (CREDIT_NOTE, DEBIT_NOTE) else 1
        rows.append([d.date, d.number, d.label, d.party.name, d.party.gstin, sign * d.subtotal, sign * d.total_tax, sign * d.grand_total])
        taxable += sign * d.subtotal
        tax += sign * d.total_tax
        grand += sign * d.grand_total
    rows.append(Total(["", "", "", "", "Net total", taxable, tax, grand]))
    return Report(
        title=title, subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["Date", number_label, "Type", "Party", "GSTIN", "Taxable", "Tax", "Total"], rows=rows, numeric={5, 6, 7},
        notes=["Credit/debit notes are shown as negatives."],
    )


def report_sales_register(business, start: date, end: date) -> Report:
    docs = Invoice.all_objects.filter(
        business=business, status=POSTED, doc_type__in=[INVOICE, CREDIT_NOTE], date__gte=start, date__lte=end
    ).select_related("party").order_by("date", "id")
    return _register(docs, "Sales Register", start, end, "Invoice no.")


def report_purchase_register(business, start: date, end: date) -> Report:
    docs = PurchaseBill.all_objects.filter(
        business=business, status=POSTED, doc_type__in=[BILL, DEBIT_NOTE], date__gte=start, date__lte=end
    ).select_related("party").order_by("date", "id")
    return _register(docs, "Purchase Register", start, end, "Bill no.")


def report_item_sales(business, start: date, end: date) -> Report:
    base = InvoiceItem.all_objects.filter(
        business=business, invoice__status=POSTED, invoice__date__gte=start, invoice__date__lte=end,
        invoice__doc_type__in=[INVOICE, CREDIT_NOTE],
    )
    data: dict[str, dict] = defaultdict(lambda: {"qty": ZERO, "sales": ZERO, "cost": ZERO})
    for row in base.values("description", "invoice__doc_type").annotate(q=Sum("quantity"), s=Sum("taxable_value"), c=Sum("cost_amount")):
        sign = -1 if row["invoice__doc_type"] == CREDIT_NOTE else 1
        slot = data[row["description"]]
        slot["qty"] += sign * (row["q"] or ZERO)
        slot["sales"] += sign * (row["s"] or ZERO)
        slot["cost"] += sign * (row["c"] or ZERO)
    rows = [[name, v["qty"], v["sales"], v["cost"], v["sales"] - v["cost"]] for name, v in sorted(data.items())]
    rows.append(Total(["Total", _sum(r[1] for r in rows), _sum(r[2] for r in rows), _sum(r[3] for r in rows), _sum(r[4] for r in rows)]))
    return Report(
        title="Item-wise Sales & Margin", subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["Item", "Qty", "Sales (taxable)", "Cost", "Margin"], rows=rows, numeric={1, 2, 3, 4},
    )


# ------------------------------------------------------------ inventory
def report_stock_summary(business) -> Report:
    items = Item.all_objects.filter(business=business, track_inventory=True, is_active=True).select_related("unit").order_by("name")
    rows = []
    total = ZERO
    for it in items:
        value = money(it.current_stock * it.avg_cost)
        total += value
        rows.append([it.name, it.sku, it.unit.symbol, it.current_stock, it.avg_cost, value,
                     "LOW" if it.is_low_stock else ""])
    rows.append(Total(["Total", "", "", "", "", total, ""]))
    return Report(
        title="Stock Summary & Valuation", subtitle=f"As of {timezone.localdate():%d %b %Y} (weighted average cost)",
        headers=["Item", "SKU", "Unit", "Qty", "Avg cost", "Value", "Alert"], rows=rows, numeric={3, 4, 5},
    )


# ------------------------------------------------------------ GST
def report_gst_summary(business, start: date, end: date) -> Report:
    """GSTR-3B style summary: outward supplies, inward ITC and net liability."""
    sales = Invoice.all_objects.filter(
        business=business, status=POSTED, doc_type__in=[INVOICE, CREDIT_NOTE], date__gte=start, date__lte=end
    )
    purchases = PurchaseBill.all_objects.filter(
        business=business, status=POSTED, doc_type__in=[BILL, DEBIT_NOTE], date__gte=start, date__lte=end, itc_eligible=True
    )

    def totals(qs, minus_type):
        out = {"taxable": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO, "cess": ZERO}
        for row in qs.values("doc_type").annotate(t=Sum("subtotal"), c=Sum("cgst"), s=Sum("sgst"), i=Sum("igst"), x=Sum("cess")):
            sign = -1 if row["doc_type"] == minus_type else 1
            out["taxable"] += sign * (row["t"] or ZERO)
            out["cgst"] += sign * (row["c"] or ZERO)
            out["sgst"] += sign * (row["s"] or ZERO)
            out["igst"] += sign * (row["i"] or ZERO)
            out["cess"] += sign * (row["x"] or ZERO)
        return out

    out, itc = totals(sales, CREDIT_NOTE), totals(purchases, DEBIT_NOTE)
    net = {k: out[k] - itc[k] for k in ("cgst", "sgst", "igst", "cess")}
    rows = [
        Section("3.1 Outward supplies (net of credit notes)"),
        ["Taxable value", out["taxable"], "", "", ""],
        ["Output tax", out["cgst"], out["sgst"], out["igst"], out["cess"]],
        Section("4. Eligible input tax credit (net of debit notes)"),
        ["Taxable value (inward)", itc["taxable"], "", "", ""],
        ["ITC available", itc["cgst"], itc["sgst"], itc["igst"], itc["cess"]],
        Section("6. Net tax payable (before ITC cross-utilisation rules)"),
        Total(["Net payable / (refundable)", net["cgst"], net["sgst"], net["igst"], net["cess"]]),
    ]
    return Report(
        title="GST Summary (GSTR-3B style)", subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["Particulars", "CGST", "SGST", "IGST", "Cess"], rows=rows, numeric={1, 2, 3, 4},
        notes=["Working summary for preparing returns; ITC set-off ordering between heads is not applied."],
    )


def report_gstr1_b2b(business, start: date, end: date) -> Report:
    docs = Invoice.all_objects.filter(
        business=business, status=POSTED, doc_type__in=[INVOICE, CREDIT_NOTE], date__gte=start, date__lte=end
    ).exclude(party__gstin="").select_related("party").order_by("date", "id")
    rows = []
    for d in docs:
        sign = -1 if d.doc_type == CREDIT_NOTE else 1
        rows.append([d.party.gstin, d.party.name, d.number, d.date, d.label, d.place_of_supply, sign * d.subtotal,
                     sign * d.cgst, sign * d.sgst, sign * d.igst, sign * d.cess, sign * d.grand_total])
    return Report(
        title="GSTR-1: B2B & Credit Notes (registered parties)", subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["GSTIN", "Party", "Document", "Date", "Type", "POS", "Taxable", "CGST", "SGST", "IGST", "Cess", "Total"],
        rows=rows, numeric={6, 7, 8, 9, 10, 11},
    )


def report_gstr1_b2c(business, start: date, end: date) -> Report:
    docs = Invoice.all_objects.filter(
        business=business, status=POSTED, doc_type__in=[INVOICE, CREDIT_NOTE], date__gte=start, date__lte=end, party__gstin=""
    )
    items = InvoiceItem.all_objects.filter(invoice__in=docs).values("invoice__doc_type", "invoice__place_of_supply", "tax_rate").annotate(
        t=Sum("taxable_value"), c=Sum("cgst"), s=Sum("sgst"), i=Sum("igst"), x=Sum("cess")
    )
    agg: dict[tuple, list] = defaultdict(lambda: [ZERO] * 5)
    for r in items:
        sign = -1 if r["invoice__doc_type"] == CREDIT_NOTE else 1
        slot = agg[(r["invoice__place_of_supply"], r["tax_rate"])]
        for idx, key in enumerate(("t", "c", "s", "i", "x")):
            slot[idx] += sign * (r[key] or ZERO)
    rows = [[pos, rate, *vals] for (pos, rate), vals in sorted(agg.items())]
    return Report(
        title="GSTR-1: B2C Summary (unregistered)", subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["Place of supply", "Rate %", "Taxable", "CGST", "SGST", "IGST", "Cess"], rows=rows, numeric={2, 3, 4, 5, 6},
    )


def report_hsn_summary(business, start: date, end: date) -> Report:
    qs = InvoiceItem.all_objects.filter(
        business=business, invoice__status=POSTED, invoice__doc_type__in=[INVOICE, CREDIT_NOTE],
        invoice__date__gte=start, invoice__date__lte=end,
    ).values("hsn_sac", "unit", "tax_rate", "invoice__doc_type").annotate(
        q=Sum("quantity"), t=Sum("taxable_value"), c=Sum("cgst"), s=Sum("sgst"), i=Sum("igst"), x=Sum("cess")
    )
    agg: dict[tuple, list] = defaultdict(lambda: [ZERO] * 6)
    for r in qs:
        sign = -1 if r["invoice__doc_type"] == CREDIT_NOTE else 1
        slot = agg[(r["hsn_sac"], r["unit"], r["tax_rate"])]
        for idx, key in enumerate(("q", "t", "c", "s", "i", "x")):
            slot[idx] += sign * (r[key] or ZERO)
    rows = [[h or "(none)", u, rate, *vals] for (h, u, rate), vals in sorted(agg.items())]
    return Report(
        title="HSN / SAC Summary", subtitle=f"{start:%d %b %Y} to {end:%d %b %Y}",
        headers=["HSN/SAC", "Unit", "Rate %", "Qty", "Taxable", "CGST", "SGST", "IGST", "Cess"], rows=rows,
        numeric={3, 4, 5, 6, 7, 8},
    )


# ------------------------------------------------------------ dashboard
def dashboard_metrics(business, start: date, end: date) -> dict:
    sales = Invoice.all_objects.filter(business=business, doc_type=INVOICE, status=POSTED, date__gte=start, date__lte=end)
    credit = Invoice.all_objects.filter(business=business, doc_type=CREDIT_NOTE, status=POSTED, date__gte=start, date__lte=end)
    purch = PurchaseBill.all_objects.filter(business=business, doc_type=BILL, status=POSTED, date__gte=start, date__lte=end)
    total_sales = (sales.aggregate(t=Sum("subtotal"))["t"] or ZERO) - (credit.aggregate(t=Sum("subtotal"))["t"] or ZERO)
    total_purch = purch.aggregate(t=Sum("subtotal"))["t"] or ZERO
    balances = party_balances(business)
    receivable = _sum(b for b in balances.values() if b > 0)
    payable = _sum(-b for b in balances.values() if b < 0)
    cash_bank = ZERO
    totals = account_totals(business)
    from apps.ledger.models import Account

    for acc in Account.all_objects.filter(business=business).exclude(cash_bank_kind=""):
        d, c = totals.get(acc.pk, (ZERO, ZERO))
        cash_bank += signed_balance(acc, d, c)
    low_stock = Item.all_objects.filter(
        business=business, track_inventory=True, is_active=True, reorder_level__gt=0, current_stock__lte=F("reorder_level")
    ).count()
    overdue = Invoice.all_objects.filter(
        business=business, doc_type=INVOICE, status=POSTED, due_date__lt=timezone.localdate(), amount_paid__lt=F("grand_total")
    ).count()
    # Monthly series for the chart: sales vs purchases by month
    series: dict[str, list] = defaultdict(lambda: [ZERO, ZERO])
    for row in sales.values("date__year", "date__month").annotate(t=Sum("subtotal")):
        series[f"{row['date__year']}-{row['date__month']:02d}"][0] += row["t"] or ZERO
    for row in purch.values("date__year", "date__month").annotate(t=Sum("subtotal")):
        series[f"{row['date__year']}-{row['date__month']:02d}"][1] += row["t"] or ZERO
    labels = sorted(series)
    top_items = (
        InvoiceItem.all_objects.filter(business=business, invoice__in=sales)
        .values("description").annotate(s=Sum("taxable_value")).order_by("-s")[:5]
    )
    top_customers = (
        sales.values("party__name").annotate(s=Sum("subtotal")).order_by("-s")[:5]
    )
    recent = Invoice.all_objects.filter(business=business, status=POSTED).select_related("party").order_by("-date", "-id")[:8]
    return {
        "sales": total_sales, "purchases": total_purch, "receivable": receivable, "payable": payable,
        "cash_bank": cash_bank, "low_stock": low_stock, "overdue": overdue,
        "chart_labels": labels,
        "chart_sales": [float(series[k][0]) for k in labels],
        "chart_purchases": [float(series[k][1]) for k in labels],
        "top_items": top_items, "top_customers": top_customers, "recent": recent,
    }
