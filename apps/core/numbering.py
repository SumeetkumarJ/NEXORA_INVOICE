"""Document-number formatting and financial-year helpers (pure Python)."""
from __future__ import annotations

from datetime import date

DEFAULT_FORMAT = "{prefix}-{fy}-{seq:04d}"


def financial_year_start(d: date, start_month: int = 4) -> int:
    """Calendar year in which the financial year containing ``d`` starts."""
    if not 1 <= start_month <= 12:
        raise ValueError("start_month must be 1-12")
    return d.year if d.month >= start_month else d.year - 1


def financial_year_label(d: date, start_month: int = 4) -> str:
    """'2026' for a calendar-year FY (start_month=1), otherwise '2026-27'."""
    start = financial_year_start(d, start_month)
    if start_month == 1:
        return str(start)
    return f"{start}-{str(start + 1)[-2:]}"


def format_document_number(fmt: str, prefix: str, fy: str, seq: int) -> str:
    """Render e.g. INV-2026-27-0001 from the series format."""
    if seq < 1:
        raise ValueError("seq must be >= 1")
    return (fmt or DEFAULT_FORMAT).format(prefix=prefix, fy=fy, seq=seq)
