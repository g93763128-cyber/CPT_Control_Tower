"""Shared Excel formatting, sanitization, and validated streaming helpers."""
from __future__ import annotations

import datetime
import io
import re
import zipfile
from typing import Iterable

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook, load_workbook

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def excel_safe(value):
    """Normalize text, strip illegal XML chars, and prevent formula injection."""
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    text = "".join(
        ch for ch in text
        if (ch in "\t\n\r" or ord(ch) >= 32) and not (0xD800 <= ord(ch) <= 0xDFFF)
    )
    if re.match(r"^[\s]*[=+\-@]", text):
        text = "'" + text
    return text[:32767]


def is_ongoing_pr_row(row: dict) -> bool:
    """Return True when a PR row has no PO number and is not marked PO generated."""
    return (
        not str(row.get("po_numbers") or "").strip()
        and str(row.get("po_status") or "").strip().casefold() != "po generated"
    )


def filter_ongoing_pr_rows(rows: Iterable[dict]) -> list[dict]:
    """Keep only ongoing/pending PR rows without a PO record."""
    return [row for row in rows if is_ongoing_pr_row(row)]


def parse_excel_date(raw_date):
    """Parse ISO or YYYY-MM-DD strings into date objects for native Excel formatting."""
    if not raw_date:
        return raw_date
    text = str(raw_date).replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(text).date()
    except Exception:
        pass
    try:
        return datetime.datetime.strptime(text[:10], "%Y-%m-%d").date()
    except Exception:
        return raw_date


def workbook_to_validated_bytes(wb: Workbook, required_sheets: Iterable[str]) -> bytes:
    """Serialize, zip-verify, and read-only sheet-check an openpyxl Workbook."""
    buf = io.BytesIO()
    wb.save(buf)
    payload = buf.getvalue()
    with zipfile.ZipFile(io.BytesIO(payload), "r") as package:
        bad_member = package.testzip()
        if bad_member:
            raise HTTPException(500, f"Excel export validation failed: {bad_member}")
    check = load_workbook(io.BytesIO(payload), read_only=True, data_only=False)
    try:
        sheetnames = set(check.sheetnames)
    finally:
        check.close()
    for sheet in required_sheets:
        if sheet not in sheetnames:
            raise HTTPException(500, f"Excel export validation failed: sheet '{sheet}' missing")
    return payload


def stream_xlsx(wb: Workbook, required_sheets: Iterable[str], filename: str) -> StreamingResponse:
    """Validate and return a StreamingResponse for an Excel download."""
    payload = workbook_to_validated_bytes(wb, required_sheets)
    return StreamingResponse(
        iter([payload]),
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
