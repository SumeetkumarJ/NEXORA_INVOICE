from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from apps.core.export import json_report_response, table_response
from apps.core.permissions import has_perm, require_perm
from apps.core.utils import financial_year_bounds, parse_date

from . import services as svc

# slug -> (title, group, needs_range, builder)
REPORTS = {
    "trial-balance": ("Trial Balance", "Accounting", "asof", lambda b, s, e: svc.report_trial_balance(b, e)),
    "profit-loss": ("Profit & Loss", "Accounting", "range", lambda b, s, e: svc.report_profit_and_loss(b, s, e)),
    "balance-sheet": ("Balance Sheet", "Accounting", "asof", lambda b, s, e: svc.report_balance_sheet(b, e)),
    "day-book": ("Day Book", "Accounting", "range", lambda b, s, e: svc.report_day_book(b, s, e)),
    "party-balances": ("Party Balances", "Parties", "asof", lambda b, s, e: svc.report_party_balances(b, e)),
    "receivables": ("Receivables Ageing", "Parties", "asof", lambda b, s, e: svc.report_aging(b, "receivable", e)),
    "payables": ("Payables Ageing", "Parties", "asof", lambda b, s, e: svc.report_aging(b, "payable", e)),
    "sales-register": ("Sales Register", "Sales & Purchases", "range", lambda b, s, e: svc.report_sales_register(b, s, e)),
    "purchase-register": ("Purchase Register", "Sales & Purchases", "range", lambda b, s, e: svc.report_purchase_register(b, s, e)),
    "item-sales": ("Item-wise Sales & Margin", "Sales & Purchases", "range", lambda b, s, e: svc.report_item_sales(b, s, e)),
    "stock-summary": ("Stock Summary & Valuation", "Inventory", "none", lambda b, s, e: svc.report_stock_summary(b)),
    "gst-summary": ("GST Summary (GSTR-3B)", "GST", "range", lambda b, s, e: svc.report_gst_summary(b, s, e)),
    "gstr1-b2b": ("GSTR-1 B2B", "GST", "range", lambda b, s, e: svc.report_gstr1_b2b(b, s, e)),
    "gstr1-b2c": ("GSTR-1 B2C", "GST", "range", lambda b, s, e: svc.report_gstr1_b2c(b, s, e)),
    "hsn-summary": ("HSN / SAC Summary", "GST", "range", lambda b, s, e: svc.report_hsn_summary(b, s, e)),
}


@require_perm("reports.view")
def report_index(request):
    groups: dict[str, list] = {}
    for slug, (title, group, _, _) in REPORTS.items():
        groups.setdefault(group, []).append({"slug": slug, "title": title})
    return render(request, "reports/index.html", {"groups": groups})


@require_perm("reports.view")
def report_view(request, slug):
    if slug not in REPORTS:
        raise Http404
    title, _, mode, builder = REPORTS[slug]
    business = request.business
    fy_start, fy_end = financial_year_bounds(business)
    today = timezone.localdate()
    start = parse_date(request.GET.get("start"), fy_start)
    end = parse_date(request.GET.get("end"), min(fy_end, today) if mode == "range" else today)
    if start > end:
        start, end = end, start
    report = builder(business, start, end)
    fmt = request.GET.get("format")
    if fmt in ("csv", "xlsx", "json"):
        if not has_perm(request, "reports.export"):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("You do not have permission to export reports.")
        filename = f"{slug}-{end:%Y%m%d}"
        if fmt == "json":
            return json_report_response(
                filename, report, slug=slug, business=business.name, start=start, end=end, mode=mode
            )
        return table_response(filename, title, report.headers, report.flat_rows(), fmt)
    return render(
        request, "reports/report.html",
        {"report": report, "slug": slug, "mode": mode, "start": start, "end": end, "title": title},
    )
