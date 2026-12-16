# Standalone Ariba Importer — Operator Guide

## Purpose

This is a separate administrator-side programme. It is not a dashboard feature and is not installed for normal dashboard users. It scans the configured local OneDrive-synchronised source folder by default, or accepts explicit Excel file paths, and writes to the central SQL Server database. It is not a dashboard feature.

## One-time preparation

1. Obtain the approved release package and install Python 3.11+ and Microsoft ODBC Driver 18.
2. Create a virtual environment and install `requirements.txt` using the approved installation process (for manual setup: `python -m venv .venv` followed by `.venv\Scripts\python.exe -m pip install -r requirements.txt`).
3. If `.env.importer` is not present, create it:

```powershell
Copy-Item .env.importer.example .env.importer
```

4. Ask IT for the importer-specific SQL identity and configure `.env.importer` privately. Use host `172.21.25.113`, port `1433`, database `CPTControlTower`, SQL authentication and ODBC Driver 18 as supplied for this deployment. Enter the username/password only in the private file.
5. Confirm the laptop can reach SQL Server over the internal network.

## Configure the OneDrive source folder

Set this in the private `.env.importer` file:

```env
JSW_ARIBA_SOURCE_DIR=C:\Users\1105520\OneDrive - JSW\PO_Database
```

The default source folder is already set to the same path in the importer if the variable is omitted. Keep the folder flat: place eligible Ariba `.xlsx` and `.xlsm` reports directly inside it. The importer does not recursively scan subfolders.

## Import all eligible files from the OneDrive folder

```powershell
.venv\Scripts\python.exe import_ariba_reports.py
```

This performs the initial historical folder scan. On subsequent runs it checks the same eligible files again; the SQL snapshot file hash prevents unchanged workbooks from being imported again. Changed files are reprocessed according to the report-date replacement logic.

## Import a specific file or override the folder

```powershell
.venv\Scripts\python.exe import_ariba_reports.py "C:\Reports\Ariba_Report.xlsx"
.venv\Scripts\python.exe import_ariba_reports.py --folder "D:\Ariba\PO_Database"
```

The importer ignores Excel lock files (names beginning `~$`), hidden dot-files, unsupported extensions and zero-byte files. OneDrive must finish synchronising a workbook before you run the importer. The programme does not monitor OneDrive continuously; run it again when new reports arrive.

## Result meanings

- `IMPORTED` — validated report was published to SQL Server.
- `UNCHANGED` — report content/file signature already matches the stored snapshot; no duplicate publish was needed.
- `IGNORED` — unsupported extension or temporary Excel lock file.
- `FAILED` — validation, connection or transaction failed. Review the displayed error and retain the last known-good SQL snapshot.

The output includes report date and pending/PO/NFA imported row counts where available. Confirm the expected report date in the dashboard after a successful import.

## Workbook expectations

The current registry recognises these logical worksheets (known naming variants are supported):

- Pending: `Pending Cases Analysis`
- PO: `PR to POAnalysis`
- NFA: `NFA Denied Cases` (optional data sheet)
- Summary: `Summary` (optional metadata sheet)

Required headers are PR number and workflow step/task name on the Pending sheet, and PR number and PO number on the PO sheet. The registry accepts configured aliases such as `PR Number`, `Purchase Requisition Number`, `Task Name`, and `Purchase Order Number`. This workbook schema is based on the supplied 11-Dec-2026 report; if Ariba changes worksheet names or required columns, update and test `sql_loader/schema_registry.py` before production use.

## Safety and operational rules

- Do not import a workbook while it is still being downloaded or edited.
- Do not rename files to fabricate a report date. The importer derives report date from the supported filename pattern, Summary metadata or file timestamp fallback.
- Do not run simultaneous imports from multiple administrator sessions unless IT has tested that operating mode.
- Do not delete SQL rows manually to correct an import. Preserve the error output and ask the application owner/DBA to investigate.
- Keep source workbooks according to JSW records policy; SQL snapshot retention is 30 days by default and does not define source-file retention.
- Never send `.env.importer` or SQL passwords to dashboard users.
