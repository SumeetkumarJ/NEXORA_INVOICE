from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.billing.forms import PaymentCaptureForm, VoidForm
from apps.core.doc_forms import build_doc_cfg as _doc_cfg
from apps.core.doc_forms import parse_line_rows, rows_from_items
from apps.core.documents import DRAFT, POSTED
from apps.core.exceptions import NexoraError
from apps.core.money import ZERO, amount_in_words
from apps.core.permissions import require_perm
from apps.core.utils import htmx_target, parse_date
from apps.parties.models import Party
from apps.payments.models import PaymentAllocation
from apps.payments.services import record_payment

from .forms import PurchaseHeaderForm
from .models import BILL, DEBIT_NOTE, ORDER, PurchaseBill, PurchaseBillItem
from .services import convert_order, delete_draft, finalize_bill, save_draft, void_document

DOC_TITLES = {BILL: "Purchase Bill", DEBIT_NOTE: "Debit Note", ORDER: "Purchase Order"}
LIST_TITLES = {BILL: "Purchase Bills", DEBIT_NOTE: "Debit Notes", ORDER: "Purchase Orders"}


def _doc_type(request) -> str:
    value = request.GET.get("type", BILL)
    return value if value in DOC_TITLES else BILL


def _get_bill(request, pk) -> PurchaseBill:
    return get_object_or_404(PurchaseBill.all_objects.select_related("party", "warehouse"), business=request.business, pk=pk)


@require_perm("purchases.view")
def bill_list(request):
    business = request.business
    doc_type = _doc_type(request)
    qs = PurchaseBill.all_objects.filter(business=business, doc_type=doc_type).select_related("party")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(party__name__icontains=q) | Q(supplier_invoice_no__icontains=q))
    status = request.GET.get("status", "")
    if status:
        qs = qs.filter(status=status)
    payment = request.GET.get("payment", "")
    today = timezone.localdate()
    if payment == "unpaid":
        qs = qs.filter(status=POSTED, amount_paid=0)
    elif payment == "partial":
        qs = qs.filter(status=POSTED, amount_paid__gt=0, amount_paid__lt=F("grand_total"))
    elif payment == "paid":
        qs = qs.filter(status=POSTED, amount_paid__gte=F("grand_total"))
    elif payment == "overdue":
        qs = qs.filter(status=POSTED, due_date__lt=today, amount_paid__lt=F("grand_total"))
    start, end = parse_date(request.GET.get("start")), parse_date(request.GET.get("end"))
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    ctx = {
        "page": page, "doc_type": doc_type, "title": LIST_TITLES[doc_type], "doc_title": DOC_TITLES[doc_type],
        "q": q, "status": status, "payment": payment, "start": start, "end": end, "today": today,
    }
    template = "purchases/_list_table.html" if htmx_target(request) == "doc-table" else "purchases/bill_list.html"
    return render(request, template, ctx)


@require_perm("purchases.manage")
@require_http_methods(["GET", "POST"])
def document_edit(request, pk=None):
    business = request.business
    doc_type = _doc_type(request)
    bill = None
    if pk is not None:
        bill = _get_bill(request, pk)
        doc_type = bill.doc_type
        if bill.status != DRAFT:
            messages.error(request, "Posted documents cannot be edited. Void it or issue a debit note instead.")
            return redirect("purchases:detail", pk=bill.pk)

    original = None
    if doc_type == DEBIT_NOTE:
        original_id = request.POST.get("original_bill") or request.GET.get("original") or (
            bill.original_bill_id if bill else None
        )
        if original_id:
            original = PurchaseBill.all_objects.filter(
                business=business, pk=original_id, doc_type=BILL, status=POSTED
            ).first()

    if request.method == "POST":
        form = PurchaseHeaderForm(request.POST, business=business)
        lines, rows, rows_ok = parse_line_rows(request.POST, business)
        if not rows:
            form.add_error(None, "Add at least one line item.")
        if form.is_valid() and rows_ok and rows:
            data = form.cleaned_data
            try:
                saved = save_draft(
                    business=business, user=request.user, party=data["party"], date=data["date"], lines=lines,
                    doc_type=doc_type, bill=bill, due_date=data["due_date"], place_of_supply=data["place_of_supply"],
                    tax_inclusive=data["tax_inclusive"], additional_charges=data["additional_charges"],
                    supplier_invoice_no=data["supplier_invoice_no"], supplier_invoice_date=data["supplier_invoice_date"],
                    itc_eligible=data["itc_eligible"], notes=data["notes"], warehouse=data["warehouse"],
                    original_bill=original,
                )
            except NexoraError as exc:
                form.add_error(None, str(exc))
            else:
                action = request.POST.get("action", "draft")
                if action == "draft":
                    messages.success(request, "Draft saved.")
                    return redirect("purchases:detail", pk=saved.pk)
                try:
                    posted = finalize_bill(
                        business=business, bill_id=saved.pk, user=request.user,
                        paid_amount=data["paid_amount"] or ZERO, payment_mode=data["payment_mode"] or "cash",
                        payment_account=data["payment_account"], payment_reference=data["payment_reference"],
                    )
                except NexoraError as exc:
                    messages.error(request, f"Saved as draft, but could not be posted: {exc}")
                    return redirect("purchases:edit", pk=saved.pk)
                messages.success(request, f"{posted.label} {posted.number} posted.")
                if action == "post_new":
                    return redirect(f"{reverse('purchases:create')}?type={doc_type}")
                return redirect("purchases:detail", pk=posted.pk)
    else:
        if bill is not None:
            form = PurchaseHeaderForm(
                business=business,
                initial={
                    "party": bill.party_id, "date": bill.date, "due_date": bill.due_date,
                    "supplier_invoice_no": bill.supplier_invoice_no, "supplier_invoice_date": bill.supplier_invoice_date,
                    "place_of_supply": bill.place_of_supply, "tax_inclusive": bill.tax_inclusive,
                    "itc_eligible": bill.itc_eligible, "additional_charges": bill.additional_charges,
                    "notes": bill.notes, "warehouse": bill.warehouse_id, "original_bill": bill.original_bill_id,
                },
            )
            rows = rows_from_items(PurchaseBillItem.all_objects.filter(bill=bill).order_by("position", "id"))
        else:
            initial = {"date": timezone.localdate(), "tax_inclusive": business.prices_tax_inclusive, "itc_eligible": True}
            rows = []
            if original is not None:
                initial.update({"party": original.party_id, "original_bill": original.pk})
                rows = rows_from_items(PurchaseBillItem.all_objects.filter(bill=original).order_by("position", "id"))
            form = PurchaseHeaderForm(business=business, initial=initial)

    parties = Party.all_objects.filter(business=business, is_active=True).exclude(party_type="customer").order_by("name")
    return render(
        request, "purchases/bill_form.html",
        {
            "form": form, "rows": rows, "bill": bill, "doc_type": doc_type, "doc_title": DOC_TITLES[doc_type],
            "parties": parties, "original": original, "mode": "purchase",
            "next_index": (max([r["index"] for r in rows]) + 1) if rows else 0,
            "business_state": business.state, "blank_row": {"index": 0}, "cfg": _doc_cfg(form, business, parties, "paid_amount"),
        },
    )


@require_perm("purchases.view")
def bill_detail(request, pk):
    bill = _get_bill(request, pk)
    items = PurchaseBillItem.all_objects.filter(bill=bill).select_related("item").order_by("position", "id")
    return render(
        request, "purchases/bill_detail.html",
        {
            "bill": bill, "items": items, "void_form": VoidForm(), "doc_title": DOC_TITLES[bill.doc_type],
            "allocations": PaymentAllocation.all_objects.filter(bill=bill).select_related("payment"),
            "debit_notes": PurchaseBill.all_objects.filter(original_bill=bill, doc_type=DEBIT_NOTE),
            "words": amount_in_words(bill.grand_total, request.business.number_system),
        },
    )


@require_POST
@require_perm("purchases.manage")
def bill_finalize(request, pk):
    bill = _get_bill(request, pk)
    try:
        posted = finalize_bill(business=request.business, bill_id=bill.pk, user=request.user)
        messages.success(request, f"{posted.label} {posted.number} posted.")
    except NexoraError as exc:
        messages.error(request, str(exc))
    return redirect("purchases:detail", pk=bill.pk)


@require_POST
@require_perm("purchases.manage")
def bill_void(request, pk):
    bill = _get_bill(request, pk)
    form = VoidForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else ""
    try:
        void_document(business=request.business, bill_id=bill.pk, user=request.user, reason=reason)
        messages.success(request, f"{bill.number} voided. Accounting and stock were reversed.")
    except NexoraError as exc:
        messages.error(request, str(exc))
    return redirect("purchases:detail", pk=bill.pk)


@require_POST
@require_perm("purchases.manage")
def bill_delete(request, pk):
    bill = _get_bill(request, pk)
    doc_type = bill.doc_type
    try:
        delete_draft(business=request.business, bill_id=bill.pk)
    except NexoraError as exc:
        messages.error(request, str(exc))
        return redirect("purchases:detail", pk=bill.pk)
    messages.success(request, "Draft deleted.")
    return redirect(f"{reverse('purchases:list')}?type={doc_type}")


@require_POST
@require_perm("purchases.manage")
def order_convert(request, pk):
    order = _get_bill(request, pk)
    try:
        bill = convert_order(business=request.business, order_id=order.pk, user=request.user)
    except NexoraError as exc:
        messages.error(request, str(exc))
        return redirect("purchases:detail", pk=order.pk)
    messages.success(request, "Purchase order converted to a draft bill. Review and post it.")
    return redirect("purchases:edit", pk=bill.pk)


@require_perm("payments.manage")
@require_http_methods(["GET", "POST"])
def bill_payment(request, pk):
    bill = _get_bill(request, pk)
    if bill.doc_type != BILL or bill.status != POSTED:
        messages.error(request, "Payments can only be recorded against posted bills.")
        return redirect("purchases:detail", pk=bill.pk)
    form = PaymentCaptureForm(
        request.POST or None, business=request.business,
        initial={"amount": bill.balance_due, "date": timezone.localdate(), "mode": "cash"},
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            record_payment(
                business=request.business, party=bill.party, direction="out", amount=data["amount"], date=data["date"],
                mode=data["mode"], account=data["account"], allocations=[(bill, data["amount"])],
                reference=data["reference"], notes=f"Paid against {bill.number}", user=request.user,
            )
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Payment recorded.")
            return redirect("purchases:detail", pk=bill.pk)
    return render(request, "purchases/payment_form.html", {"form": form, "bill": bill})
