"""Ariba workbook validation and transactional SQL importer for the standalone utility."""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path

from app.database.sqlserver import connect

_logger = logging.getLogger("sql_loader")
MAX_IMPORT_FILE_BYTES = 100 * 1024 * 1024
MAX_IMPORT_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
MAX_IMPORT_ZIP_RATIO = 100
MAX_IMPORT_ROWS_PER_SHEET = 100_000
RETENTION_DAYS = max(1, int(os.environ.get("JSW_DATA_RETENTION_DAYS", "30")))
_import_lock = threading.Lock()
_import_state = {"total_files": 0, "completed_files": 0}


@contextmanager
def db():
    connection = connect()
    try:
        yield connection
        if connection.in_transaction:
            connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()

def _header_key(value):
    return re.sub(r'[^a-z0-9]+','',str(value or '').strip().lower())

def _excel_date(value):
    if value in (None,'','-'): return None
    if isinstance(value,(datetime.datetime,datetime.date)):
        return value.date().isoformat() if isinstance(value,datetime.datetime) else value.isoformat()
    text=str(value).strip()
    for fmt in ('%m/%d/%Y','%d/%m/%Y','%Y-%m-%d','%m/%d/%y','%d-%m-%Y'):
        try: return datetime.datetime.strptime(text,fmt).date().isoformat()
        except ValueError: pass
    return text

def _excel_num(value):
    if value in (None,'','-','NA','N/A'): return None
    try: return float(str(value).replace(',','').replace('₹','').strip())
    except Exception: return None

def _cell_text(value):
    if value is None: return None
    text=str(value).strip()
    return text if text not in ('','-','None','nan') else None

def _rows_by_header(ws):
    iterator=ws.iter_rows(values_only=True)
    try: headers=next(iterator)
    except StopIteration: return
    from sql_loader.schema_registry import ALIASES
    keys=[ALIASES.get(_header_key(x), _header_key(x)) for x in headers]
    for values in iterator:
        if not any(v not in (None,'') for v in values): continue
        yield {keys[i]:values[i] for i in range(min(len(keys),len(values))) if keys[i]}

def _get(row,*keys):
    for key in keys:
        value=row.get(_header_key(key))
        if value not in (None,''): return value
    return None

def _validate_report_headers(wb, path):
    from sql_loader.schema_registry import validate_workbook
    headers = {}
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        try:
            headers[sheet_name] = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
        except StopIteration:
            headers[sheet_name] = tuple()
    try:
        return validate_workbook(list(wb.sheetnames), headers)
    except ValueError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc

def _report_date(wb,path):
    match=re.search(r'(\d{2})[_-](\d{2})[_-](\d{4})',path.stem)
    if match:
        try: return datetime.datetime.strptime('_'.join(match.groups()),'%d_%m_%Y').date().isoformat()
        except ValueError: pass
    if 'Summary' in wb.sheetnames:
        ws=wb['Summary']
        for row in ws.iter_rows(min_row=1,max_row=min(ws.max_row,5),min_col=1,max_col=3,values_only=True):
            for value in row:
                if isinstance(value,(datetime.datetime,datetime.date)):
                    return value.date().isoformat() if isinstance(value,datetime.datetime) else value.isoformat()
    return datetime.date.fromtimestamp(path.stat().st_mtime).isoformat()

def _sha256_file(path):
    digest=hashlib.sha256()
    with open(path,'rb') as source:
        for chunk in iter(lambda: source.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()

class _CalamineSheetAdapter:
    """Small openpyxl-compatible read-only adapter backed by Rust Calamine."""
    def __init__(self, sheet):
        self._sheet=sheet
        self._rows=None
    def iter_rows(self, min_row=1, max_row=None, min_col=1, max_col=None, values_only=False):
        if max_row is not None and min_row == 1 and self._rows is None:
            rows=self._sheet.to_python(skip_empty_area=False,nrows=max_row)
        else:
            if self._rows is None:
                self._rows=self._sheet.to_python(skip_empty_area=False)
            rows=self._rows
        end=max_row if max_row is not None else len(rows)
        for row_idx,row in enumerate(rows, start=1):
            if row_idx < min_row:
                continue
            if row_idx > end:
                break
            left=max(0,min_col-1)
            right=max_col if max_col is not None else len(row)
            yield tuple(row[left:right])

class _CalamineWorkbookAdapter:
    def __init__(self, workbook):
        self._workbook=workbook
        self.sheetnames=list(workbook.sheet_names)
        self._sheets={}
    def __getitem__(self, name):
        if name not in self._sheets:
            self._sheets[name]=_CalamineSheetAdapter(self._workbook.get_sheet_by_name(name))
        return self._sheets[name]
    def close(self):
        self._workbook.close()

def _open_fast_workbook(path):
    """Prefer Rust-backed Calamine; fall back to openpyxl if dependency unavailable."""
    try:
        from python_calamine import CalamineWorkbook
        return _CalamineWorkbookAdapter(CalamineWorkbook.from_path(str(path))), 'calamine'
    except ImportError:
        from openpyxl import load_workbook as _load_workbook
        return _load_workbook(path,read_only=True,data_only=True), 'openpyxl-fallback'

def import_report_file(path):
    path=Path(path)
    if path.name.startswith('~$') or path.suffix.lower() not in ('.xlsx','.xlsm'):
        return {'status':'ignored','file':path.name}
    stat=path.stat(); file_size=stat.st_size; file_mtime_ns=stat.st_mtime_ns
    if file_size > MAX_IMPORT_FILE_BYTES:
        raise ValueError(f'{path.name}: workbook exceeds the {MAX_IMPORT_FILE_BYTES // (1024 * 1024)} MB import limit.')
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            expanded_size = sum(info.file_size for info in infos)
            if expanded_size > MAX_IMPORT_UNCOMPRESSED_BYTES:
                raise ValueError(f'{path.name}: workbook expands beyond the allowed import size.')
            if len(infos) > 10_000:
                raise ValueError(f'{path.name}: workbook contains too many archive entries.')
            if any(info.file_size and info.compress_size == 0 or
                   (info.compress_size and info.file_size / info.compress_size > MAX_IMPORT_ZIP_RATIO)
                   for info in infos):
                raise ValueError(f'{path.name}: workbook contains an unsafe compression ratio.')
    except zipfile.BadZipFile as exc:
        raise ValueError(f'{path.name}: workbook is not a valid Excel archive.') from exc
    filename_match=re.search(r'(\d{2})[_-](\d{2})[_-](\d{4})',path.stem)
    quick_date=None; prior=None
    if filename_match:
        try:
            quick_date=datetime.datetime.strptime('_'.join(filename_match.groups()),'%d_%m_%Y').date().isoformat()
            with db() as quick_conn:
                prior=quick_conn.execute('SELECT file_hash,file_name,imported_at,file_size,file_mtime_ns FROM snapshot_runs WHERE report_date=?',(quick_date,)).fetchone()
            # Fast path for reports already checked by this version: no hashing or Excel read.
            if prior and prior['file_size']==file_size and prior['file_mtime_ns']==file_mtime_ns:
                return {'status':'unchanged','file':path.name,'report_date':quick_date}
            # One-time migration for older databases without file stat metadata. If the
            # same filename was imported after its current modified time, trust that
            # committed snapshot and record the stat signature without re-reading Excel.
            if prior and prior['file_name']==path.name and prior['imported_at']:
                try:
                    imported=datetime.datetime.fromisoformat(prior['imported_at']).timestamp()
                    if imported >= stat.st_mtime - 1:
                        with db() as update_conn:
                            update_conn.execute('UPDATE snapshot_runs SET file_size=?,file_mtime_ns=? WHERE report_date=?',(file_size,file_mtime_ns,quick_date))
                        return {'status':'unchanged','file':path.name,'report_date':quick_date,'fast_migrated':True}
                except (ValueError,TypeError):
                    pass
        except ValueError:
            pass
    digest=_sha256_file(path)
    if prior and prior['file_hash']==digest:
        with db() as update_conn:
            update_conn.execute('UPDATE snapshot_runs SET file_size=?,file_mtime_ns=? WHERE report_date=?',(file_size,file_mtime_ns,quick_date))
        return {'status':'unchanged','file':path.name,'report_date':quick_date}
    wb,reader_engine=_open_fast_workbook(path)
    try:
        sheet_map = _validate_report_headers(wb,path)
        report_date=_report_date(wb,path)
        pending=[]; pending_source_rows=0; pending_skipped_rows=0
        for row in _rows_by_header(wb[sheet_map['pending']]):
            pending_source_rows+=1
            if pending_source_rows > MAX_IMPORT_ROWS_PER_SHEET:
                raise ValueError(f'{path.name}: pending sheet exceeds the row limit.')
            pr=_cell_text(_get(row,'PRNumber','PR Number'))
            if not pr:
                pending_skipped_rows+=1
                continue
            pending.append((
                _cell_text(_get(row,'Flag')),_cell_text(_get(row,'Project ID')),_cell_text(_get(row,'RFQ')),
                _cell_text(_get(row,'Sourcing Managed By')),_cell_text(_get(row,'Location')),
                _cell_text(_get(row,'Business')),_cell_text(_get(row,'Plant')),
                _cell_text(_get(row,'Step Name')),_cell_text(pr),_cell_text(_get(row,'Project Owner')),
                _excel_date(_get(row,'Begin Date')),_excel_date(_get(row,'Task Start Date')),
                _cell_text(_get(row,'TAT Status')),_cell_text(_get(row,'Task Owner')),
                _cell_text(_get(row,'State')),_cell_text(_get(row,'REPORT')),
                int(_excel_num(_get(row,'TAT Days')) or 0),int(_excel_num(_get(row,'Total Days')) or 0),
                _cell_text(_get(row,'PR Creator')),_cell_text(_get(row,'PR Creator Name')),
                _excel_num(_get(row,'PR Value')),_cell_text(_get(row,'Storage Location Code')),
                _cell_text(_get(row,'Storage Location')),_cell_text(_get(row,'Aggregation Flag')),
                _cell_text(_get(row,'Consolidation Flag')),_cell_text(_get(row,'Purchasing Group')),
                _cell_text(_get(row,'PAC')),_cell_text(_get(row,'Material Group')),
                _cell_text(_get(row,'Description')),_cell_text(_get(row,'PR Document Type'))
            ))
        po=[]; po_source_rows=0; po_skipped_rows=0
        for row in _rows_by_header(wb[sheet_map['po']]):
            po_source_rows+=1
            if po_source_rows > MAX_IMPORT_ROWS_PER_SHEET:
                raise ValueError(f'{path.name}: PO sheet exceeds the row limit.')
            pr=_cell_text(_get(row,'PRNumber','PR Number'))
            if not pr:
                po_skipped_rows+=1
                continue
            po.append((
                _cell_text(_get(row,'Flag')),_cell_text(_get(row,'Project ID')),_cell_text(_get(row,'RFQ')),
                _cell_text(_get(row,'Sourcing Managed By')),_cell_text(_get(row,'Location')),
                _cell_text(_get(row,'Business')),_cell_text(_get(row,'Plant')),_cell_text(pr),
                _cell_text(_get(row,'PR Creator')),_cell_text(_get(row,'PR Creator Name')),
                _excel_num(_get(row,'PR Value')),_cell_text(_get(row,'Aggregation Flag')),
                _cell_text(_get(row,'Consolidation Flag')),_excel_date(_get(row,'Project Start Date')),
                _cell_text(_get(row,'State')),_cell_text(_get(row,'PO Number')),
                _cell_text(_get(row,'PO Creator ID')),_cell_text(_get(row,'PO Creator')),
                _excel_date(_get(row,'PO Date')),_cell_text(_get(row,'GBS PO FLAG')),
                _cell_text(_get(row,'REPORT')),int(_excel_num(_get(row,'PO Count')) or 0),
                _cell_text(_get(row,'Purchasing Group')),_cell_text(_get(row,'PAC')),
                _cell_text(_get(row,'Material Group')),_cell_text(_get(row,'Description')),
                _cell_text(_get(row,'PR Document Type'))
            ))
        nfa=[]; nfa_source_rows=0; nfa_skipped_rows=0
        if 'nfa' in sheet_map:
            for row in _rows_by_header(wb[sheet_map['nfa']]):
                nfa_source_rows+=1
                if nfa_source_rows > MAX_IMPORT_ROWS_PER_SHEET:
                    raise ValueError(f'{path.name}: NFA sheet exceeds the row limit.')
                pr=_cell_text(_get(row,'PRNumber','PR Number'))
                if pr:
                    nfa.append((pr,_cell_text(_get(row,'Project ID')),_cell_text(_get(row,'Status')),
                        _cell_text(_get(row,'Task Name')),_cell_text(_get(row,'Task Owner')),
                        _excel_num(_get(row,'PR Value')),_cell_text(_get(row,'PO Number')),
                        json.dumps({k:str(v) for k,v in row.items()},ensure_ascii=False)))
                else:
                    nfa_skipped_rows+=1
    finally:
        wb.close()
    final_stat=path.stat()
    if final_stat.st_size!=file_size or final_stat.st_mtime_ns!=file_mtime_ns:
        raise RuntimeError(f"{path.name}: file changed while being imported; close the workbook and retry")
    with db() as c:
        old=c.execute('SELECT id,file_hash FROM snapshot_runs WHERE report_date=?',(report_date,)).fetchone()
        if old and old['file_hash']==digest:
            return {'status':'unchanged','file':path.name,'report_date':report_date,
                    'pending_rows':len(pending),'po_rows':len(po)}
        if old:
            sid=old['id']
            for table in ('pending_tasks','po_records','nfa_denied_cases'):
                c.execute(f'DELETE FROM {table} WHERE snapshot_id=?',(sid,))
            c.execute('UPDATE snapshot_runs SET file_name=?,imported_at=?,pending_rows=?,po_rows=?,nfa_rows=?,file_hash=?,file_size=?,file_mtime_ns=?,pending_source_rows=?,pending_skipped_rows=?,po_source_rows=?,po_skipped_rows=?,nfa_source_rows=?,nfa_skipped_rows=? WHERE id=?',
                (path.name,datetime.datetime.now().isoformat(timespec='seconds'),len(pending),len(po),len(nfa),digest,file_size,file_mtime_ns,pending_source_rows,pending_skipped_rows,po_source_rows,po_skipped_rows,nfa_source_rows,nfa_skipped_rows,sid))
        else:
            cur=c.execute('INSERT INTO snapshot_runs(report_date,file_name,imported_at,pending_rows,po_rows,nfa_rows,file_hash,file_size,file_mtime_ns,pending_source_rows,pending_skipped_rows,po_source_rows,po_skipped_rows,nfa_source_rows,nfa_skipped_rows) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (report_date,path.name,datetime.datetime.now().isoformat(timespec='seconds'),len(pending),len(po),len(nfa),digest,file_size,file_mtime_ns,pending_source_rows,pending_skipped_rows,po_source_rows,po_skipped_rows,nfa_source_rows,nfa_skipped_rows))
            sid=cur.lastrowid
        c.executemany("""INSERT INTO pending_tasks(flag,project_id,rfq,sourcing,location,business,plant,step_name,pr_number,
          project_owner,begin_date,task_start_date,tat_status,task_owner,state,report,tat_days,total_days,pr_creator,
          pr_creator_name,pr_value,storage_location_code,storage_location,aggregation_flag,consolidation_flag,purchasing_group,
          pac,material_group,description,pr_document_type,snapshot_id)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",[tuple(row)+(sid,) for row in pending])
        c.executemany("""INSERT INTO po_records(flag,project_id,rfq,sourcing,location,business,plant,pr_number,pr_creator,
          pr_creator_name,pr_value,aggregation_flag,consolidation_flag,project_start_date,state,po_number,po_creator_id,
          po_creator,po_date,gbs_po_flag,report,po_count,purchasing_group,pac,material_group,description,pr_document_type,snapshot_id)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",[tuple(row)+(sid,) for row in po])
        c.executemany("""INSERT INTO nfa_denied_cases(pr_number,project_id,status,task_name,task_owner,pr_value,po_number,raw_json,snapshot_id)
          VALUES(?,?,?,?,?,?,?,?,?)""",[tuple(row)+(sid,) for row in nfa])
        current_rev=c.execute("SELECT meta_value FROM app_meta WHERE meta_key='data_revision'").fetchone()
        if not current_rev:
            raise RuntimeError('SQL Server schema is not initialized; start the application once before importing.')
        # Atomic increment prevents simultaneous report workers from losing a
        # revision update and leaving dashboard caches stale.
        c.execute("UPDATE app_meta SET meta_value=CAST(meta_value AS INTEGER)+1 WHERE meta_key='data_revision'")
        c.commit()
    return {'status':'imported','file':path.name,'report_date':report_date,'reader':reader_engine,
            'pending_rows':len(pending),'pending_source_rows':pending_source_rows,'pending_skipped_rows':pending_skipped_rows,
            'po_rows':len(po),'po_source_rows':po_source_rows,'po_skipped_rows':po_skipped_rows,
            'nfa_rows':len(nfa),'nfa_source_rows':nfa_source_rows,'nfa_skipped_rows':nfa_skipped_rows}



# -------------------- Rolling 30-day database retention --------------------
def apply_rolling_data_retention(reference_date=None):
    """Keep the latest live snapshot plus snapshots from the rolling retention window.

    Child rows are removed before snapshot metadata. The newest snapshot is always
    preserved as the current-state baseline, even if the next Ariba report is late.
    """
    today = reference_date or datetime.date.today()
    cutoff = (today - datetime.timedelta(days=RETENTION_DAYS - 1)).isoformat()
    with db() as c:
        newest = c.execute(
            "SELECT id FROM snapshot_runs ORDER BY report_date DESC, id DESC LIMIT 1"
        ).fetchone()
        newest_id = newest['id'] if newest else None
        old_rows = c.execute(
            "SELECT id FROM snapshot_runs WHERE report_date < ? AND (? IS NULL OR id <> ?)",
            (cutoff, newest_id, newest_id)
        ).fetchall()
        old_ids = [int(row['id']) for row in old_rows]
        if not old_ids:
            return {'cutoff_date': cutoff, 'deleted_snapshots': 0,
                    'deleted_pending_rows': 0, 'deleted_po_rows': 0,
                    'deleted_nfa_rows': 0}
        placeholders = ','.join('?' for _ in old_ids)
        counts = {}
        for table in ('pending_tasks', 'po_records', 'nfa_denied_cases'):
            cur = c.execute(
                f"DELETE FROM {table} WHERE snapshot_id IN ({placeholders})",
                old_ids
            )
            counts[table] = max(0, cur.rowcount)
        cur = c.execute(
            f"DELETE FROM snapshot_runs WHERE id IN ({placeholders})", old_ids
        )
        return {'cutoff_date': cutoff, 'deleted_snapshots': max(0, cur.rowcount),
                'deleted_pending_rows': counts.get('pending_tasks', 0),
                'deleted_po_rows': counts.get('po_records', 0),
                'deleted_nfa_rows': counts.get('nfa_denied_cases', 0)}

