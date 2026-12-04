import re

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.exceptions import NexoraError
from apps.core.money import ZERO
from apps.core.permissions import require_perm
from apps.core.utils import parse_date
from apps.parties.models import Party
from apps.tenants.services import next_document_number

from .forms import AccountForm, JournalHeaderForm, JournalLineForm
from .models import Account, JournalEntry
from .services import Line, account_ledger, account_totals, post_journal, reverse_entry, signed_balance


@require_perm("ledger.view")
def accounts(request):
    totals = account_totals(request.business)
    rows = []
    for account in Account.all_objects.filter(business=request.business).select_related("parent").order_by("code"):
        d, c = totals.get(account.pk, (ZERO, ZERO))
        rows.append({"account": account, "balance": signed_balance(account, d, c)})
    return render(request, "ledger/accounts.html", {"rows": rows})


@require_perm("ledger.manage")
@require_http_methods(["GET", "POST"])
def account_edit(request, pk=None):
    account = get_object_or_404(Account.all_objects, business=request.business, pk=pk) if pk else None
    form = AccountForm(request.POST or None, instance=account, business=request.business)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.business = request.business
                if account is None:
                    obj.created_by = request.user
                obj.save()
        except IntegrityError:
            form.add_error("code", "This account code is already in use.")
        else:
            messages.success(request, "Account saved.")
            return redirect("ledger:accounts")
    return render(request, "ledger/account_form.html", {"form": form, "account": account})


@require_perm("ledger.view")
def account_detail(request, pk):
    account = get_object_or_404(Account.all_objects, business=request.business, pk=pk)
    start, end = parse_date(request.GET.get("start")), parse_date(request.GET.get("end"))
    data = account_ledger(request.business, account, start, end)
    return render(request, "ledger/account_detail.html", {"account": account, "data": data, "start": start, "end": end})


@require_perm("ledger.view")
def journal_list(request):
    qs = JournalEntry.all_objects.filter(business=request.business)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(reference__icontains=q) | Q(narration__icontains=q))
    start, end = parse_date(request.GET.get("start")), parse_date(request.GET.get("end"))
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    page = Paginator(qs.select_related("reverses"), 30).get_page(request.GET.get("page"))
    return render(request, "ledger/journal_list.html", {"page": page, "q": q, "start": start, "end": end})


@require_perm("ledger.view")
def journal_detail(request, pk):
    entry = get_object_or_404(JournalEntry.all_objects, business=request.business, pk=pk)
    lines = entry.lines.model.all_objects.filter(entry=entry).select_related("account", "party")
    reversal = JournalEntry.all_objects.filter(reverses=entry).first()
    total = sum((ln.debit for ln in lines), ZERO)
    return render(request, "ledger/journal_detail.html", {"entry": entry, "lines": lines, "reversal": reversal, "total": total})


_JROW = re.compile(r"^lines-(\d+)-")


def _parse_journal_rows(data, business):
    indices = sorted({int(m.group(1)) for k in data if (m := _JROW.match(k))})
    lines, rows, ok = [], [], True
    for idx in indices:
        prefix = f"lines-{idx}"
        fields = ("account", "party", "debit", "credit", "narration")
        if not any(str(data.get(f"{prefix}-{f}", "")).strip() for f in ("account", "debit", "credit")):
            continue
        form = JournalLineForm(data, prefix=prefix, business=business)
        row = {f: data.get(f"{prefix}-{f}", "") for f in fields}
        row["index"] = idx
        if form.is_valid():
            c = form.cleaned_data
            lines.append(Line(c["account"], debit=c["debit"], credit=c["credit"], party=c.get("party"), narration=c["narration"]))
        else:
            ok = False
            row["errors"] = " ".join(f"{k}: {' '.join(v)}" for k, v in form.errors.items())
        rows.append(row)
    return lines, rows, ok


def _journal_context(request, form, rows):
    business = request.business
    return {
        "form": form, "rows": rows, "next_index": (max([r["index"] for r in rows]) + 1) if rows else 2,
        "accounts": Account.all_objects.filter(business=business, is_group=False, is_active=True).order_by("code"),
        "parties": Party.all_objects.filter(business=business, is_active=True).order_by("name"),
    }


@require_perm("ledger.manage")
@require_http_methods(["GET", "POST"])
def journal_create(request):
    business = request.business
    if request.method == "POST":
        form = JournalHeaderForm(request.POST, business=business)
        lines, rows, rows_ok = _parse_journal_rows(request.POST, business)
        if form.is_valid() and rows_ok:
            try:
                with transaction.atomic():
                    number = next_document_number(business, "journal", form.cleaned_data["date"])
                    entry = post_journal(
                        business=business, date=form.cleaned_data["date"], lines=lines,
                        narration=form.cleaned_data["narration"], reference=number, source_type="manual", user=request.user,
                    )
            except NexoraError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, f"Journal {number} posted.")
                return redirect("ledger:journal_detail", pk=entry.pk)
    else:
        form = JournalHeaderForm(business=business, initial={"date": timezone.localdate()})
        rows = [{"index": 0}, {"index": 1}]
    return render(request, "ledger/journal_form.html", _journal_context(request, form, rows))


@require_GET
@require_perm("ledger.manage")
def journal_row(request):
    try:
        index = int(request.GET.get("index", "0"))
    except ValueError as exc:
        raise Http404 from exc
    ctx = _journal_context(request, None, [])
    ctx["row"] = {"index": index}
    return render(request, "ledger/_journal_row.html", ctx)


@require_POST
@require_perm("ledger.manage")
def journal_reverse(request, pk):
    entry = get_object_or_404(JournalEntry.all_objects, business=request.business, pk=pk)
    if entry.source_type not in ("manual", ""):
        messages.error(request, "Reverse this by voiding its source document instead.")
        return redirect("ledger:journal_detail", pk=entry.pk)
    try:
        reversal = reverse_entry(entry, user=request.user)
    except NexoraError as exc:
        messages.error(request, str(exc))
        return redirect("ledger:journal_detail", pk=entry.pk)
    messages.success(request, "Entry reversed.")
    return redirect("ledger:journal_detail", pk=reversal.pk)
