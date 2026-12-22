"""Emergency Cases API endpoints with server-side department scope enforcement."""
from __future__ import annotations

import io
import zipfile

from fastapi import APIRouter, HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from pydantic import BaseModel

from app.auth.permissions import normalize_role
from app.auth.service import AUTH_USER
from app.database.sqlserver import db
from app.services.excel_export import excel_safe as _excel_safe, stream_xlsx

router = APIRouter(tags=["emergency-cases"])


class EmergencyCaseRow(BaseModel):
    id: int | None = None
    s_no: int | None = None
    prr: str | None = None
    pr: str | None = None
    pr_creator_name: str | None = None
    prr_date: str | None = None
    pr_release_date: str | None = None
    requisitioner_name: str | None = None
    storage_location: str | None = None
    department: str | None = None
    material_code: str | None = None
    material_description: str | None = None
    pr_qty: float | None = None
    pr_value: float | None = None
    po_number: str | None = None
    po_status: str | None = None
    po_date: str | None = None
    vendor: str | None = None
    vendor_name: str | None = None
    plant: str | None = None
    purchase_group: str | None = None
    current_status: str | None = None
    updated_at: str | None = None


class EmergencyCasesResponse(BaseModel):
    total: int
    completed: int
    pending: int
    total_value: float
    completed_value: float
    pending_value: float
    departments: list[str]
    statuses: list[str]
    rows: list[EmergencyCaseRow]


def _norm_dept_token(value: str) -> str:
    return "".join(ch for ch in str(value or "").strip().lower() if ch.isalnum())


def _query_emergency_cases(
    q: str = "",
    status: str = "",
    department: str = "",
    plant: str = "",
    limit: int = 500,
    offset: int = 0,
):
    user = AUTH_USER.get() or {}
    role = normalize_role(user.get("role"))
    where: list[str] = ["1=1"]
    args: list[object] = []

    if role == "USER_DEPARTMENT":
        assigned_dept = _norm_dept_token(user.get("department") or "")
        if not assigned_dept:
            where.append("1=0")
        else:
            where.append("REPLACE(REPLACE(LOWER(TRIM(COALESCE(department,''))),' ',''),'-','') = ?")
            args.append(assigned_dept)
    elif department:
        depts = [x.strip() for x in department.split("|") if x.strip()]
        if depts:
            where.append("department IN (" + ",".join("?" * len(depts)) + ")")
            args.extend(depts)

    if status:
        statuses = [x.strip() for x in status.split("|") if x.strip()]
        if statuses:
            where.append("current_status IN (" + ",".join("?" * len(statuses)) + ")")
            args.extend(statuses)

    if plant:
        plants = [x.strip() for x in plant.split("|") if x.strip()]
        if plants:
            where.append("plant IN (" + ",".join("?" * len(plants)) + ")")
            args.extend(plants)

    if q.strip():
        like = f"%{q.strip()}%"
        where.append(
            "(pr LIKE ? OR prr LIKE ? OR pr_creator_name LIKE ? "
            "OR requisitioner_name LIKE ? OR storage_location LIKE ? OR department LIKE ? "
            "OR material_code LIKE ? OR material_description LIKE ? OR po_number LIKE ? "
            "OR vendor_name LIKE ? OR current_status LIKE ?)"
        )
        args.extend([like] * 11)

    where_sql = " AND ".join(where)
    with db() as c:
        all_rows = [
            dict(r)
            for r in c.execute(
                f"""SELECT id, s_no, prr, pr, pr_creator_name, prr_date,
                           pr_release_date, requisitioner_name, storage_location, department,
                           material_code, material_description, pr_qty, pr_value, po_number,
                           po_status, po_date, vendor, vendor_name, plant, purchase_group,
                           current_status, updated_at
                    FROM emergency_cases
                    WHERE {where_sql}
                    ORDER BY COALESCE(s_no, 999999), id""",
                args,
            ).fetchall()
        ]
        # Filter options within the user's authorized scope
        scope_where = ["1=1"]
        scope_args: list[object] = []
        if role == "USER_DEPARTMENT":
            assigned_dept = _norm_dept_token(user.get("department") or "")
            if not assigned_dept:
                scope_where.append("1=0")
            else:
                scope_where.append("REPLACE(REPLACE(LOWER(TRIM(COALESCE(department,''))),' ',''),'-','') = ?")
                scope_args.append(assigned_dept)
        scope_sql = " AND ".join(scope_where)
        departments_avail = [
            r[0]
            for r in c.execute(
                f"SELECT DISTINCT department FROM emergency_cases WHERE {scope_sql} AND department IS NOT NULL AND TRIM(department)<>'' ORDER BY department",
                scope_args,
            ).fetchall()
        ]
        statuses_avail = [
            r[0]
            for r in c.execute(
                f"SELECT DISTINCT current_status FROM emergency_cases WHERE {scope_sql} AND current_status IS NOT NULL AND TRIM(current_status)<>'' ORDER BY current_status",
                scope_args,
            ).fetchall()
        ]

    total = len(all_rows)
    completed_rows = [
        r for r in all_rows
        if str(r.get("current_status") or "").strip().casefold() == "completed"
    ]
    completed = len(completed_rows)
    pending = total - completed
    total_value = sum(float(r.get("pr_value") or 0) for r in all_rows)
    completed_value = sum(float(r.get("pr_value") or 0) for r in completed_rows)
    pending_value = total_value - completed_value
    safe_offset = max(0, offset)
    safe_limit = min(max(1, limit), 10000)

    return {
        "total": total,
        "completed": completed,
        "pending": pending,
        "total_value": total_value,
        "completed_value": completed_value,
        "pending_value": pending_value,
        "departments": departments_avail,
        "statuses": statuses_avail,
        "rows": all_rows[safe_offset : safe_offset + safe_limit],
    }


@router.get("/api/emergency-cases", response_model=EmergencyCasesResponse)
def get_emergency_cases(
    q: str = "",
    status: str = "",
    department: str = "",
    plant: str = "",
    limit: int = 500,
    offset: int = 0,
):
    return _query_emergency_cases(q=q, status=status, department=department, plant=plant, limit=limit, offset=offset)


@router.get("/api/emergency-cases.xlsx")
def export_emergency_cases_xlsx(
    q: str = "",
    status: str = "",
    department: str = "",
    plant: str = "",
):
    from app.legacy import _excel_safe

    data = _query_emergency_cases(q=q, status=status, department=department, plant=plant, limit=10000, offset=0)
    rows = data["rows"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Emergency Cases"
    headers = [
        "S.No", "PRR", "PR", "PR Creator Name", "PRR Date", "PR Release Date",
        "Requisitioner Name", "Department", "Storage Location", "Material Code", "Material Description",
        "PR Qty", "PR Value", "PO Number", "PO Status", "PO Date", "Vendor", "Vendor Name",
        "Plant", "Purchase Group", "Current Status",
    ]
    keys = [
        "s_no", "prr", "pr", "pr_creator_name", "prr_date", "pr_release_date",
        "requisitioner_name", "department", "storage_location", "material_code", "material_description",
        "pr_qty", "pr_value", "po_number", "po_status", "po_date", "vendor", "vendor_name",
        "plant", "purchase_group", "current_status",
    ]
    ws.append([_excel_safe("JSW STEEL | EMERGENCY CASES TRACKER")])
    ws.append([_excel_safe(f"Total Rows: {len(rows)} | Completed: {data['completed']} | Open: {data['pending']}")])
    ws.append(headers)
    for item in rows:
        ws.append([_excel_safe(item.get(k, "")) for k in keys])

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
    ws["A1"].font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor="0B366B")
    ws["A2"].font = Font(name="Calibri", size=10, italic=True, color="1E3A5F")
    ws["A2"].fill = PatternFill("solid", fgColor="E9F1FA")
    thin = Side(border_style="thin", color="D5E1EE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=col_idx)
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0A5EA8")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
        col_letter = get_column_letter(col_idx)
        max_len = max([len(str(ws.cell(row=r, column=col_idx).value or "")) for r in range(3, min(ws.max_row + 1, 200))] + [len(headers[col_idx - 1])])
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 45)
    ws.freeze_panes = "A4"
    ws.auto_filter.ref = f"A3:{get_column_letter(len(headers))}{ws.max_row}"

    return stream_xlsx(wb, ("Emergency Cases",), "JSW_Emergency_Cases.xlsx")
