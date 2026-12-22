"""Focused PR movement classification, PO metadata prefetch, and bounded caching."""
from __future__ import annotations

from typing import Any

MOVEMENT_CACHE: dict[tuple, dict] = {}
MAX_CACHE_ENTRIES = 32
VERTICAL_ORDER = {"GBS": 0, "LB": 1, "CPT": 2, "Exception / Untracked": 3, "Unmapped / Review": 4}


def normset(values) -> list[str]:
    return sorted({str(v).strip() for v in values if v and str(v).strip()})


def build_cache_key(
    old_id: int,
    new_id: int,
    scope: str,
    pr_creator: str,
    vertical: str,
    filters: dict[str, Any],
    pr_numbers: list[str],
    creator_rev,
    data_rev,
    auth_user: dict[str, Any],
) -> tuple:
    return (
        old_id,
        new_id,
        scope,
        pr_creator,
        vertical,
        tuple(sorted((str(k), str(v or "")) for k, v in filters.items())),
        tuple(pr_numbers),
        creator_rev,
        data_rev,
        str(auth_user.get("role") or ""),
        str(auth_user.get("department") or ""),
        tuple(sorted(str(x) for x in (auth_user.get("storage_locations") or []))),
    )


def cache_get(key: tuple) -> dict | None:
    return MOVEMENT_CACHE.get(key)


def cache_set(key: tuple, payload: dict) -> None:
    if len(MOVEMENT_CACHE) >= MAX_CACHE_ENTRIES:
        MOVEMENT_CACHE.clear()
    MOVEMENT_CACHE[key] = payload


def prefetch_po_metadata(conn, old_snap_id: int, new_snap_id: int) -> tuple[dict[int, dict[str, set[str]]], dict[int, dict[str, set[str]]]]:
    """Fetch PO numbers and PR creator names for both snapshots in a single query."""
    creators_by_snap: dict[int, dict[str, set[str]]] = {old_snap_id: {}, new_snap_id: {}}
    numbers_by_snap: dict[int, dict[str, set[str]]] = {old_snap_id: {}, new_snap_id: {}}
    rows = conn.execute(
        "SELECT snapshot_id, pr_number, po_number, pr_creator_name "
        "FROM po_records WHERE snapshot_id IN (?,?) AND pr_number IS NOT NULL",
        (old_snap_id, new_snap_id),
    ).fetchall()
    for r in rows:
        sid = r["snapshot_id"]
        pr_no = r["pr_number"]
        po_no = str(r["po_number"] or "").strip()
        if po_no:
            numbers_by_snap[sid].setdefault(pr_no, set()).add(po_no)
        cr_name = str(r["pr_creator_name"] or "").strip()
        if cr_name:
            creators_by_snap[sid].setdefault(pr_no, set()).add(cr_name)
    return creators_by_snap, numbers_by_snap


def classify_movement(a: list, b: list, pr: str, oldpo: set, newpo: set, osrc: list, nsrc: list, ostage: list, nstage: list) -> str | None:
    """Return the movement classification label for a single PR across two snapshots."""
    if not a and b:
        return "New PR"
    if pr not in oldpo and pr in newpo:
        return "PO generated"
    if a and b and osrc != nsrc and len(osrc) == 1 and len(nsrc) == 1:
        return "Ownership transferred"
    if a and b and osrc != nsrc:
        return "Multiple sourcing groups / review"
    if a and b and ostage != nstage:
        return "Workflow stage changed"
    if a and b:
        return "No movement"
    if pr in oldpo and pr not in newpo:
        return "PO record no longer present / verify"
    if a and not b and pr not in newpo:
        return "No longer pending / verify"
    if not a and not b and pr not in oldpo and pr not in newpo:
        return "Not found in either report"
    return None
