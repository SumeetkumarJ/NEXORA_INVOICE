from __future__ import annotations

from datetime import date, datetime, timedelta

from django.utils import timezone


def is_htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def htmx_target(request) -> str:
    return request.headers.get("HX-Target", "")


def parse_date(value: str | None, default: date | None = None) -> date | None:
    """Parse YYYY-MM-DD from a query string; fall back to ``default`` when blank/invalid."""
    if not value:
        return default
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return default


def financial_year_bounds(business, today: date | None = None) -> tuple[date, date]:
    from .numbering import financial_year_start

    today = today or timezone.localdate()
    start_year = financial_year_start(today, business.financial_year_start_month)
    start = date(start_year, business.financial_year_start_month, 1)
    if business.financial_year_start_month == 1:
        end = date(start_year, 12, 31)
    else:
        end = date(start_year + 1, business.financial_year_start_month, 1) - timedelta(days=1)
    return start, end
