from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.exceptions import NexoraError
from apps.core.permissions import require_perm
from apps.core.utils import parse_date
from apps.ledger.services import party_balance

from .forms import PaymentForm, TransferForm
from .models import IN, OUT, Payment, PaymentAllocation
from .services import auto_allocations, record_payment, transfer_funds, void_payment


def _direction(request) -> str:
    return OUT if request.GET.get("direction") == OUT or request.POST.get("direction") == OUT else IN


@require_perm("payments.view")
def payment_list(request):
    direction = _direction(request)
    qs = Payment.all_objects.filter(business=request.business, direction=direction).select_related("party", "account")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(party__name__icontains=q) | Q(reference__icontains=q))
    start, end = parse_date(request.GET.get("start")), parse_date(request.GET.get("end"))
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(
        request, "payments/payment_list.html",
        {"page": page, "direction": direction, "q": q, "start": start, "end": end,
         "title": "Payments Received" if direction == IN else "Payments Made"},
    )


@require_perm("payments.manage")
@require_http_methods(["GET", "POST"])
def payment_create(request):
    direction = _direction(request)
    business = request.business
    form = PaymentForm(
        request.POST or None, business=business,
        initial={"date": timezone.localdate(), "mode": "cash", "auto_allocate": True, "party": request.GET.get("party")},
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            allocations = (
                auto_allocations(business, data["party"], direction, data["amount"]) if data["auto_allocate"] else []
            )
            payment = record_payment(
                business=business, party=data["party"], direction=direction, amount=data["amount"], date=data["date"],
                mode=data["mode"], account=data["account"], allocations=allocations, reference=data["reference"],
                notes=data["notes"], user=request.user,
            )
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"Payment {payment.number} recorded.")
            return redirect(f"{reverse('payments:list')}?direction={direction}")
    return render(
        request, "payments/payment_form.html",
        {"form": form, "direction": direction, "title": "Receive Payment" if direction == IN else "Make Payment"},
    )


@require_perm("payments.view")
def payment_detail(request, pk):
    payment = get_object_or_404(Payment.all_objects.select_related("party", "account"), business=request.business, pk=pk)
    allocations = PaymentAllocation.all_objects.filter(payment=payment).select_related("invoice", "bill")
    return render(
        request, "payments/payment_detail.html",
        {"payment": payment, "allocations": allocations,
         "party_balance": party_balance(request.business, payment.party)},
    )


@require_POST
@require_perm("payments.manage")
def payment_void(request, pk):
    payment = get_object_or_404(Payment.all_objects, business=request.business, pk=pk)
    try:
        void_payment(business=request.business, payment=payment, user=request.user)
        messages.success(request, f"{payment.number} voided.")
    except NexoraError as exc:
        messages.error(request, str(exc))
    return redirect("payments:detail", pk=payment.pk)


@require_perm("payments.manage")
@require_http_methods(["GET", "POST"])
def transfer_create(request):
    form = TransferForm(request.POST or None, business=request.business, initial={"date": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            transfer_funds(
                business=request.business, from_account=data["from_account"], to_account=data["to_account"],
                amount=data["amount"], date=data["date"], notes=data["notes"], user=request.user,
            )
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Funds transferred.")
            return redirect("ledger:accounts")
    return render(request, "payments/transfer_form.html", {"form": form})
