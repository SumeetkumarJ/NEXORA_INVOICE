from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.reports.services import dashboard_metrics

from .permissions import require_perm
from .utils import financial_year_bounds, parse_date


@require_perm("dashboard.view")
def dashboard(request):
    business = request.business
    fy_start, fy_end = financial_year_bounds(business)
    today = timezone.localdate()
    start = parse_date(request.GET.get("start"), fy_start)
    end = parse_date(request.GET.get("end"), min(fy_end, today))
    metrics = dashboard_metrics(business, start, end)
    return render(request, "core/dashboard.html", {"m": metrics, "start": start, "end": end})


def home(request):
    return redirect("core:dashboard" if request.user.is_authenticated else "accounts:login")


@require_GET
def health(request):
    """Liveness + database check for load balancers."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        db = True
    except Exception:
        db = False
    return JsonResponse({"status": "ok" if db else "degraded", "database": db}, status=200 if db else 503)
