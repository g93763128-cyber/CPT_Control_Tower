# Data Flow and Operating Model

## Core principle

**SQL Server is the one source of truth.** No user's browser reads Excel files, and no dashboard user triggers a scan/import process.

## Runtime data path

```mermaid
flowchart TD
    DBA[JSW DBA / IT] --> DB[(CPTControlTower SQL Server)]
    INIT[Idempotent schema bootstrap] --> DB
    ADMIN[Authorised administrator laptop] -->|explicit file paths| CLI[Separately maintained local importer]
    CLI -->|validate + transactional publish| DB
    BROWSER[Authorised users' browsers] --> WEB[Dashboard web application]
    WEB -->|LDAP identity + role scope| AD[JSW Active Directory]
    WEB -->|SQL reads / permitted configuration writes| DB
    DB -->|latest committed snapshot + revisions| WEB
    WEB --> BROWSER
```

## Fresh install sequence

1. Create database and SQL identities in SQL Server.
2. On first installation or an approved schema change, run the one-time schema bootstrap with the schema identity. Normal `run_dashboard.py` startup performs read-only schema verification and does not run DDL.
3. Ariba report tables remain empty.
4. Provision Super Admin role against an existing JSW AD email.
5. Start dashboard. It displays an empty-data state until the first report is published.
6. Administrator imports a report using the separate CLI on their laptop.
7. SQL Server receives a complete committed snapshot and data revision increments.
8. All users read the latest available report data from the same database.

## What does not happen

- No Excel upload page in the dashboard.
- No `/api/admin/import-ariba` endpoint.
- No automatic scan of a folder, Downloads or OneDrive.
- No Excel importer process on every user's machine.
- No browser-to-SQL Server direct connection.
- No per-user copy of report data.

## Data ownership

| Data | System of record |
|---|---|
| PR pending workflow snapshots | SQL Server `pending_tasks` + `snapshot_runs` |
| PO conversion snapshots | SQL Server `po_records` + `snapshot_runs` |
| NFA denied-case snapshots | SQL Server `nfa_denied_cases` + `snapshot_runs` |
| Department mapping | SQL Server `department_storage_master`, seeded from approved master |
| User roles and department/plant scope | SQL Server `dashboard_users` |
| Dashboard configuration | SQL Server `dashboard_config` |
| Revision tracking | SQL Server `app_meta` |
| Configuration audit | SQL Server `config_audit_log` |
| Session records | SQL Server `auth_sessions` |

## Important limitation

The dashboard is snapshot-based, not a live connection to Ariba. Data changes only when the separately maintained local importer publishes a new report to SQL Server. The SQL database is central; the Excel workbook is only an input to that external utility.

## Vertical & Owners: complete workload Excel export

The Vertical & Owners panel includes a **Export CPT + GBS + COMMERCIAL Excel** action. It exports the complete ongoing PR workload for the three workflow verticals using the currently applied dashboard filters (company, plant, location, department, sourcing, stage, TAT, creator cohort, procurement prefix and scope). It intentionally removes the selected owner and selected workflow-vertical drilldown so the export covers all owners and all three verticals.

The workbook contains four worksheets: `All Verticals`, `CPT`, `GBS`, and `COMMERCIAL`. The combined sheet contains each PR once. `LB` is displayed as `COMMERCIAL`. The export is available to `SUPER_ADMIN` and `ALL_DEPARTMENT`; `USER_DEPARTMENT` is denied by the server-side authorization check and must continue to use its assigned-department data view.

## Vertical & Owners Excel export permissions

The complete CPT + GBS + COMMERCIAL workload export and the selected Vertical & Owners drilldown export are available to all three application roles:

- `SUPER_ADMIN`: can export the complete workload across all departments.
- `ALL_DEPARTMENT`: can export the complete workload across all departments.
- `USER_DEPARTMENT`: can export the workload only within their assigned department scope. Department restrictions are enforced by the server-side record queries, not by frontend filters.

The `USER_DEPARTMENT` role must never receive cross-department records through either export endpoint.


## Department-scoped Vertical & Owners and Data Quality

For `USER_DEPARTMENT`, the Vertical & Owners endpoint applies the approved plant + storage-location pairs before aggregating owner counts or vertical totals. Its PO exclusion lookup is restricted to the same report snapshot and resolves the PR department through the approved mapping. The Data Quality Report is visible in the dashboard and applies the same approved department-pair boundary to both its counts and exception rows. Users without approved department mappings fail closed and receive no department-scoped records. `SUPER_ADMIN` and `ALL_DEPARTMENT` retain organization-wide visibility.
