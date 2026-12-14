"""Ariba workbook schema registry based on the supplied 11-Dec-2026 report.

Header positions are intentionally irrelevant. Known aliases are configurable;
unknown required columns fail validation before the live snapshot is replaced.
"""
from __future__ import annotations
import re
from dataclasses import dataclass


def key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())

SHEETS = {
    "pending": ("Pending Cases Analysis", "Pending Case Analysis", "Pending Cases", "Pending Analysis"),
    "po": ("PR to POAnalysis", "PR to PO Analysis", "PR-PO Analysis", "PR to PO"),
    "nfa": ("NFA Denied Cases", "NFA Denied Case", "Denied NFA Cases"),
    "summary": ("Summary", "Report Summary"),
}

COLUMNS = {
    "prnumber": ("PRNumber", "PR Number", "Purchase Requisition Number", "PR No"),
    "stepname": ("Step Name", "Task Name", "Current Workflow Task", "Workflow Step"),
    "ponumber": ("PO Number", "PONumber", "Purchase Order Number", "PO No"),
    "plant": ("Plant", "Plant Code", "Plant Number"),
    "prcreator": ("PR Creator", "Creator", "Created By", "PR Created By"),
    "prcreatorname": ("PR Creator Name", "Creator Name", "Created By Name"),
    "taskowner": ("Task Owner", "Current Task Owner", "Assigned To", "Owner"),
    "storagelocationcode": ("Storage Location Code", "Storage Loc. Code", "SLoc Code"),
    "storagelocation": ("Storage Location", "Storage Location Name", "SLoc", "SLoc Name"),
    "purchasinggroup": ("Purchasing Group", "Purchasing Grp"),
    "pac": ("PAC", "Purchase Account Code"),
    "materialgroup": ("Material Group", "Material Grp"),
    "description": ("Description", "Material Description", "PR Description"),
    "prdocumenttype": ("PR Document Type", "Document Type"),
}

ALIASES = {key(alias): canonical for canonical, aliases in COLUMNS.items() for alias in aliases}

@dataclass(frozen=True)
class SheetMatch:
    logical_name: str
    actual_name: str
    headers: tuple[str, ...]


def resolve_sheet_names(sheet_names: list[str]) -> dict[str, str]:
    by_key = {key(name): name for name in sheet_names}
    resolved: dict[str, str] = {}
    for logical, aliases in SHEETS.items():
        for alias in aliases:
            if key(alias) in by_key:
                resolved[logical] = by_key[key(alias)]
                break
    return resolved


def canonicalize_headers(headers: tuple[object, ...] | list[object]) -> dict[str, int]:
    """Return canonical header -> zero-based position; first alias wins deterministically."""
    found: dict[str, int] = {}
    for index, header in enumerate(headers):
        normalized = key(header)
        canonical = ALIASES.get(normalized, normalized)
        if canonical and canonical not in found:
            found[canonical] = index
    return found


def validate_workbook(sheet_names: list[str], sheet_headers: dict[str, tuple[object, ...]]) -> dict[str, str]:
    resolved = resolve_sheet_names(sheet_names)
    requirements = {"pending": {"prnumber", "stepname"}, "po": {"prnumber", "ponumber"}}
    errors: list[str] = []
    for logical, required in requirements.items():
        actual = resolved.get(logical)
        if not actual:
            errors.append(f"Missing required worksheet: {SHEETS[logical][0]}")
            continue
        actual_headers = canonicalize_headers(sheet_headers[actual])
        missing = sorted(required - set(actual_headers))
        if missing:
            errors.append(f"{actual}: missing required fields {', '.join(missing)}")
    if errors:
        raise ValueError("Ariba workbook validation failed: " + "; ".join(errors))
    return resolved
