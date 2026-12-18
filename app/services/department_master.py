"""Approved JSW Supply plant + storage-location department master.

The workbook is the source of truth for Supply PRs (160*/084*). Unknown
plant/code combinations are deliberately left Unmapped; no name guessing.
"""
from __future__ import annotations
import json
from pathlib import Path

MASTER_PATH = Path(__file__).resolve().parents[2] / 'config' / 'department_storage_master.json'
MASTER_VERSION = 'jsw-supply-department-master-2026-12-12-v1'
UNMAPPED = 'Unmapped'

_DEPARTMENT_CACHE: dict[tuple[str, str], str] | None = None


def invalidate_department_cache() -> None:
    global _DEPARTMENT_CACHE
    _DEPARTMENT_CACHE = None


def _get_department_map(conn) -> dict[tuple[str, str], str]:
    global _DEPARTMENT_CACHE
    if _DEPARTMENT_CACHE is not None:
        return _DEPARTMENT_CACHE
    rows = conn.execute(
        "SELECT plant_code, storage_location_code, department FROM department_storage_master WHERE mapping_status='CONFIRMED'"
    ).fetchall()
    mapping = {
        (str(r[0]).strip(), str(r[1]).strip()): str(r[2])
        for r in rows
    }
    if mapping:
        _DEPARTMENT_CACHE = mapping
    return mapping


def read_master():
    payload = json.loads(MASTER_PATH.read_text(encoding='utf-8'))
    if payload.get('version') != MASTER_VERSION or len(payload.get('records', [])) != 139:
        raise ValueError('Approved department master failed version/record-count validation.')
    return payload


def ensure_department_master(conn, *, create_schema=True):
    payload = read_master()
    if create_schema:
        conn.execute('''CREATE TABLE IF NOT EXISTS department_storage_master (
            plant_code TEXT NOT NULL,
            storage_location_code TEXT NOT NULL,
            storage_location_name TEXT NOT NULL DEFAULT '',
            department TEXT NOT NULL,
            location_name TEXT NOT NULL DEFAULT '',
            supply_pending_rows INTEGER NOT NULL DEFAULT 0,
            mapping_status TEXT NOT NULL DEFAULT 'CONFIRMED',
            reviewer_comments TEXT NOT NULL DEFAULT '',
            master_version TEXT NOT NULL,
            PRIMARY KEY (plant_code, storage_location_code)
        )''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_department_storage_department ON department_storage_master(department)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_department_storage_code ON department_storage_master(plant_code, storage_location_code)')
    for r in payload['records']:
        conn.execute('''INSERT INTO department_storage_master
            (plant_code,storage_location_code,storage_location_name,department,location_name,
             supply_pending_rows,mapping_status,reviewer_comments,master_version)
            VALUES(?,?,?,?,?,?, 'CONFIRMED',?,?)
            ON CONFLICT(plant_code,storage_location_code) DO UPDATE SET
             storage_location_name=excluded.storage_location_name,
             department=excluded.department, location_name=excluded.location_name,
             supply_pending_rows=excluded.supply_pending_rows,
             mapping_status='CONFIRMED', reviewer_comments=excluded.reviewer_comments,
             master_version=excluded.master_version''',
            (r['plant_code'],r['storage_location_code'],r['storage_location_name'],r['department'],
             r['location'],r['supply_pending_rows'],r['reviewer_comments'],MASTER_VERSION))
    conn.execute('''INSERT INTO dashboard_config(config_key,config_value) VALUES('department_master_version',?)
        ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value''',(MASTER_VERSION,))
    invalidate_department_cache()
    return payload


def lookup_department(conn, plant_code, storage_location_code):
    p = str(plant_code or '').strip()
    s = str(storage_location_code or '').strip()
    if not p or not s or s == '-':
        return UNMAPPED
    return _get_department_map(conn).get((p, s), UNMAPPED)
