from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core.doc_forms import build_doc_cfg as _doc_cfg
from apps.core.doc_forms import parse_line_rows, rows_from_items
from apps.core.documents import DRAFT, POSTED
from apps.core.exceptions import NexoraError
from apps.core.money import ZERO, amount_in_words
from apps.core.permissions import require_perm
from apps.core.utils import htmx_target, parse_date
from apps.ledger.services import party_balance
from apps.parties.models import Party
from apps.payments.models import PaymentAllocation
from apps.payments.services import record_payment

from .forms import DocumentHeaderForm, PaymentCaptureForm, VoidForm
from .models import CREDIT_NOTE, INVOICE, QUOTATION, Invoice, InvoiceItem
from .pdf import build_print_context, render_pdf
from .services import (
    convert_quotation,
    delete_draft,
    finalize_invoice,
    save_draft,
    update_posted_invoice,
    void_document,
)

DOC_TITLES = {INVOICE: "Sales Invoice", CREDIT_NOTE: "Credit Note", QUOTATION: "Quotation"}
LIST_TITLES = {INVOICE: "Sales Invoices", CREDIT_NOTE: "Credit Notes", QUOTATION: "Quotations"}


def _doc_type(request) -> str:
    value = request.GET.get("type", INVOICE)
    return value if value in DOC_TITLES else INVOICE


def _get_invoice(request, pk) -> Invoice:
    return get_object_or_404(Invoice.all_objects.select_related("party", "warehouse"), business=request.business, pk=pk)


# ------------------------------------------------------------------ list
@require_perm("sales.view")
def invoice_list(request):
    business = request.business
    doc_type = _doc_type(request)
    qs = Invoice.all_objects.filter(business=business, doc_type=doc_type).select_related("party")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(party__name__icontains=q))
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
    template = "billing/_list_table.html" if htmx_target(request) == "doc-table" else "billing/invoice_list.html"
    return render(request, template, ctx)


# ------------------------------------------------------------ create / edit
def _initial_for_new(request, doc_type, business):
    initial = {"date": timezone.localdate(), "tax_inclusive": business.prices_tax_inclusive, "terms": business.invoice_terms}
    party_id = request.GET.get("party")
    if party_id and party_id.isdigit():
        initial["party"] = party_id
    return initial


@require_perm("sales.manage")
@require_http_methods(["GET", "POST"])
def document_edit(request, pk=None):
    business = request.business
    doc_type = _doc_type(request)
    invoice = None
    if pk is not None:
        invoice = _get_invoice(request, pk)
        doc_type = invoice.doc_type
        if invoice.status not in (DRAFT, POSTED):
            messages.error(request, "Void or converted documents cannot be edited.")
            return redirect("billing:detail", pk=invoice.pk)

    original = None
    if doc_type == CREDIT_NOTE:
        original_id = request.POST.get("original_invoice") or request.GET.get("original") or (
            invoice.original_invoice_id if invoice else None
        )
        if original_id:
            original = Invoice.all_objects.filter(
                business=business, pk=original_id, doc_type=INVOICE, status=POSTED
            ).first()

    if request.method == "POST":
        form = DocumentHeaderForm(request.POST, business=business, invoice=invoice)
        lines, rows, rows_ok = parse_line_rows(request.POST, business)
        if not rows:
            form.add_error(None, "Add at least one line item.")
        if form.is_valid() and rows_ok and rows:
            data = form.cleaned_data
            action = request.POST.get("action", "post" if (invoice and invoice.status == POSTED) else "draft")
            if invoice is not None and invoice.status == POSTED:
                try:
                    updated = update_posted_invoice(
                        business=business, user=request.user, invoice=invoice,
                        party=data["party"], date=data["date"], lines=lines,
                        number=data["number"], due_date=data["due_date"],
                        place_of_supply=data["place_of_supply"], tax_inclusive=data["tax_inclusive"],
                        additional_charges=data["additional_charges"], notes=data["notes"], terms=data["terms"],
                        warehouse=data["warehouse"], original_invoice=original,
                        received_amount=data["received_amount"] or ZERO,
                        payment_mode=data["payment_mode"] or "cash", payment_account=data["payment_account"],
                        payment_reference=data["payment_reference"],
                    )
                except NexoraError as exc:
                    form.add_error(None, str(exc))
                else:
                    messages.success(request, f"{updated.label} {updated.number} saved.")
                    if action == "post_new":
                        return redirect(f"{reverse('billing:create')}?type={doc_type}")
                    if action == "post_print":
                        return redirect("billing:print", pk=updated.pk)
                    return redirect("billing:detail", pk=updated.pk)
            else:
                try:
                    saved = save_draft(
                        business=business, user=request.user, party=data["party"], date=data["date"], lines=lines,
                        doc_type=doc_type, invoice=invoice, number=data["number"], due_date=data["due_date"],
                        place_of_supply=data["place_of_supply"], tax_inclusive=data["tax_inclusive"],
                        additional_charges=data["additional_charges"], notes=data["notes"], terms=data["terms"],
                        warehouse=data["warehouse"], original_invoice=original,
                    )
                except NexoraError as exc:
                    form.add_error(None, str(exc))
                else:
                    if action == "draft":
                        messages.success(request, "Draft saved.")
                        return redirect("billing:detail", pk=saved.pk)
                    try:
                        posted = finalize_invoice(
                            business=business, invoice_id=saved.pk, user=request.user,
                            received_amount=data["received_amount"] or ZERO,
                            payment_mode=data["payment_mode"] or "cash", payment_account=data["payment_account"],
                            payment_reference=data["payment_reference"],
                        )
                    except NexoraError as exc:
                        messages.error(request, f"Saved as draft, but could not be finalized: {exc}")
                        return redirect("billing:edit", pk=saved.pk)
                    messages.success(request, f"{posted.label} {posted.number} saved.")
                    if action == "post_new":
                        return redirect(f"{reverse('billing:create')}?type={doc_type}")
                    if action == "post_print":
                        return redirect("billing:print", pk=posted.pk)
                    return redirect("billing:detail", pk=posted.pk)
    else:
        if invoice is not None:
            form = DocumentHeaderForm(
                business=business,
                invoice=invoice,
                initial={
                    "party": invoice.party_id, "number": invoice.number, "date": invoice.date,
                    "due_date": invoice.due_date, "place_of_supply": invoice.place_of_supply,
                    "tax_inclusive": invoice.tax_inclusive, "additional_charges": invoice.additional_charges,
                    "notes": invoice.notes, "terms": invoice.terms,
                    "warehouse": invoice.warehouse_id, "original_invoice": invoice.original_invoice_id,
                },
            )
            rows = rows_from_items(InvoiceItem.all_objects.filter(invoice=invoice).order_by("position", "id"))
        else:
            initial = _initial_for_new(request, doc_type, business)
            if original is not None:
                initial.update({"party": original.party_id, "original_invoice": original.pk})
            form = DocumentHeaderForm(business=business, initial=initial)
            rows = []
            if original is not None:
                rows = rows_from_items(InvoiceItem.all_objects.filter(invoice=original).order_by("position", "id"))

    parties = Party.all_objects.filter(business=business, is_active=True).exclude(party_type="supplier").order_by("name")
    return render(
        request,
        "billing/invoice_form.html",
        {
            "form": form, "rows": rows, "invoice": invoice, "doc_type": doc_type, "doc_title": DOC_TITLES[doc_type],
            "parties": parties, "original": original, "mode": "sale",
            "next_index": (max([r["index"] for r in rows]) + 1) if rows else 0,
            "business_state": business.state, "blank_row": {"index": 0}, "cfg": _doc_cfg(form, business, parties),
        },
    )


@require_GET
@require_perm("dashboard.view")  # shared by sales and purchase screens; renders an empty row only
def line_row(request):
    try:
        index = int(request.GET.get("index", "0"))
    except ValueError as exc:
        raise Http404 from exc
    return render(
        request, "billing/_line_row.html",
        {"row": {"index": index}, "mode": request.GET.get("mode", "sale")},
    )


@require_GET
@require_perm("sales.view")
def party_info(request):
    party = None
    party_id = request.GET.get("party", "")
    if party_id.isdigit():
        party = Party.all_objects.filter(business=request.business, pk=party_id).first()
    ctx = {"party": party}
    if party:
        balance = party_balance(request.business, party)
        ctx.update(
            balance=balance,
            over_limit=bool(party.credit_limit and balance > party.credit_limit),
        )
    return render(request, "billing/_party_info.html", ctx)


# ----------------------------------------------------------------- detail
@require_perm("sales.view")
def invoice_detail(request, pk):
    invoice = _get_invoice(request, pk)
    items = InvoiceItem.all_objects.filter(invoice=invoice).select_related("item").order_by("position", "id")
    allocations = PaymentAllocation.all_objects.filter(invoice=invoice).select_related("payment")
    credit_notes = Invoice.all_objects.filter(original_invoice=invoice, doc_type=CREDIT_NOTE)
    return render(
        request, "billing/invoice_detail.html",
        {
            "invoice": invoice, "items": items, "allocations": allocations, "credit_notes": credit_notes,
            "void_form": VoidForm(), "words": amount_in_words(invoice.grand_total, request.business.number_system),
            "doc_title": DOC_TITLES[invoice.doc_type],
        },
    )


def _action_redirect(invoice):
    return redirect("billing:detail", pk=invoice.pk)


@require_POST
@require_perm("sales.manage")
def invoice_finalize(request, pk):
    invoice = _get_invoice(request, pk)
    try:
        posted = finalize_invoice(business=request.business, invoice_id=invoice.pk, user=request.user)
        messages.success(request, f"{posted.label} {posted.number} posted.")
    except NexoraError as exc:
        messages.error(request, str(exc))
    return _action_redirect(invoice)


@require_POST
@require_perm("sales.manage")
def invoice_void(request, pk):
    invoice = _get_invoice(request, pk)
    form = VoidForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else ""
    try:
        void_document(business=request.business, invoice_id=invoice.pk, user=request.user, reason=reason)
        messages.success(request, f"{invoice.number} voided. Accounting and stock were reversed.")
    except NexoraError as exc:
        messages.error(request, str(exc))
    return _action_redirect(invoice)


@require_POST
@require_perm("sales.manage")
def invoice_delete(request, pk):
    invoice = _get_invoice(request, pk)
    doc_type = invoice.doc_type
    try:
        delete_draft(business=request.business, invoice_id=invoice.pk, user=request.user)
    except NexoraError as exc:
        messages.error(request, str(exc))
        return _action_redirect(invoice)
    messages.success(request, "Draft deleted.")
    return redirect(f"{reverse('billing:list')}?type={doc_type}")


@require_POST
@require_perm("sales.manage")
def quotation_convert(request, pk):
    quotation = _get_invoice(request, pk)
    try:
        invoice = convert_quotation(business=request.business, quotation_id=quotation.pk, user=request.user)
    except NexoraError as exc:
        messages.error(request, str(exc))
        return _action_redirect(quotation)
    messages.success(request, "Quotation converted to a draft invoice. Review and post it.")
    return redirect("billing:edit", pk=invoice.pk)


@require_perm("payments.manage")
@require_http_methods(["GET", "POST"])
def invoice_payment(request, pk):
    invoice = _get_invoice(request, pk)
    if invoice.doc_type != INVOICE or invoice.status != POSTED:
        messages.error(request, "Payments can only be recorded against posted invoices.")
        return _action_redirect(invoice)
    form = PaymentCaptureForm(
        request.POST or None, business=request.business,
        initial={"amount": invoice.balance_due, "date": timezone.localdate(), "mode": "cash"},
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            record_payment(
                business=request.business, party=invoice.party, direction="in", amount=data["amount"], date=data["date"],
                mode=data["mode"], account=data["account"], allocations=[(invoice, data["amount"])],
                reference=data["reference"], notes=f"Received against {invoice.number}", user=request.user,
            )
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Payment recorded.")
            return _action_redirect(invoice)
    return render(request, "billing/payment_form.html", {"form": form, "invoice": invoice})


# ------------------------------------------------------------------ print
def _print_context(request, invoice):
    items = list(InvoiceItem.all_objects.filter(invoice=invoice).select_related("item").order_by("position", "id"))
    return build_print_context(invoice, items, request.business, thermal=request.GET.get("thermal") == "1")


@require_perm("sales.view")
def invoice_print(request, pk):
    invoice = _get_invoice(request, pk)
    return render(request, "billing/print.html", _print_context(request, invoice))


@require_perm("sales.view")
def invoice_pdf(request, pk):
    invoice = _get_invoice(request, pk)
    html = render_to_string("billing/print.html", _print_context(request, invoice), request=request)
    pdf = render_pdf(html, base_url=request.build_absolute_uri("/"))
    if pdf is None:
        messages.info(request, "PDF engine unavailable on this server; use the print dialog to save as PDF.")
        return redirect("billing:print", pk=invoice.pk)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{invoice.number or "draft"}.pdf"'
    return response
