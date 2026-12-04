from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.exceptions import NexoraError
from apps.core.money import ZERO
from apps.core.permissions import require_perm
from apps.core.utils import parse_date

from .forms import ExpenseForm
from .models import POSTED, Expense
from .services import record_expense, void_expense


@require_perm("expenses.view")
def expense_list(request):
    qs = Expense.all_objects.filter(business=request.business).select_related("category", "paid_from")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(payee__icontains=q) | Q(category__name__icontains=q))
    start, end = parse_date(request.GET.get("start")), parse_date(request.GET.get("end"))
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    total = qs.filter(status=POSTED).aggregate(t=Sum("amount"))["t"] or ZERO
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "expenses/expense_list.html", {"page": page, "q": q, "start": start, "end": end, "total": total})


@require_perm("expenses.manage")
@require_http_methods(["GET", "POST"])
def expense_create(request):
    form = ExpenseForm(request.POST or None, request.FILES or None, business=request.business,
                       initial={"date": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            expense = record_expense(
                business=request.business, category=data["category"], paid_from=data["paid_from"],
                amount=data["amount"], date=data["date"], payee=data["payee"], reference=data["reference"],
                notes=data["notes"], attachment=data["attachment"], user=request.user,
            )
        except NexoraError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"Expense {expense.number} recorded.")
            return redirect("expenses:list")
    return render(request, "expenses/expense_form.html", {"form": form})


@require_POST
@require_perm("expenses.manage")
def expense_void(request, pk):
    expense = get_object_or_404(Expense.all_objects, business=request.business, pk=pk)
    try:
        void_expense(business=request.business, expense=expense, user=request.user)
        messages.success(request, f"{expense.number} voided.")
    except NexoraError as exc:
        messages.error(request, str(exc))
    return redirect("expenses:list")
