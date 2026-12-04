"""CSV / XLSX / JSON download helpers."""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime
from decimal import Decimal

from django.http import HttpResponse

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_text(value: str) -> str:
    """Neutralise spreadsheet formula injection from user-controlled text."""
    if value and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _cell(value):
    if isinstance(value, bool) or value is None:
        return "" if value is None else str(value)
    if isinstance(value, (Decimal, int)):
        return value
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    return _safe_text(str(value))


def table_response(filename: str, title: str, headers: list[str], rows: list[list], fmt: str) -> HttpResponse:
    clean = [[_cell(c) for c in row] for row in rows]
    if fmt == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = title[:30]
        ws.append(headers)
        for row in clean:
            ws.append(row)
        buffer = io.BytesIO()
        wb.save(buffer)
        response = HttpResponse(buffer.getvalue(), content_type=XLSX_MIME)
        response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
        return response
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
    writer = csv.writer(response)
    writer.writerow(headers)
    for row in clean:
        writer.writerow(["" if c is None else c for c in row])
    return response


def _json_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def json_report_response(
    filename: str,
    report,
    *,
    slug: str = "",
    business: str = "",
    start: date | None = None,
    end: date | None = None,
    mode: str = "",
) -> HttpResponse:
    """Serialize a :class:`apps.reports.services.Report` as a downloadable JSON file."""
    headers = list(report.headers)
    serialized_rows = []
    for row in report.rows:
        if hasattr(row, "title"):
            serialized_rows.append({"type": "section", "title": row.title})
        elif hasattr(row, "cells"):
            serialized_rows.append(
                {"type": "total", "data": dict(zip(headers, [_json_value(c) for c in row.cells], strict=False))}
            )
        else:
            serialized_rows.append(
                {"type": "row", "data": dict(zip(headers, [_json_value(c) for c in row], strict=False))}
            )
    payload = {
        "report": slug,
        "title": report.title,
        "subtitle": report.subtitle,
        "business": business,
        "period": {
            "mode": mode,
            "start": start.isoformat() if start and mode == "range" else None,
            "end": end.isoformat() if end and mode != "none" else None,
        },
        "headers": headers,
        "rows": serialized_rows,
        "notes": list(report.notes),
        "balanced": report.balanced,
    }
    response = HttpResponse(json.dumps(payload, indent=2), content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}.json"'
    return response
