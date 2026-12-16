# SQL Server Schema Reference

## Authority and initialization

The authoritative schema is created and upgraded by `migrate_database.py` using the versioned migrations in `app/database/migrations/`. The runner records checksums in `dbo.schema_migrations`, serializes concurrent runs with a SQL Server application lock, and requires the SQL identity's default schema to be `dbo`. `initialize_sql_schema.py` remains a backward-compatible alias. The baseline migration invokes the application's portable DDL, translated to Microsoft SQL Server through `app/database/sqlserver.py`.

**Do not independently create tables from this document.** This file is the human-readable data dictionary; the registered migrations are the executable schema source. Run the migration command for a new database and for each approved release that adds schema changes.

## Database boundary

- Database: `CPTControlTower`
- Schema: `dbo`
- Production engine: Microsoft SQL Server
- Fresh-install report data: empty
- Dashboard reads report data from SQL Server only.
- Excel workbooks are parsed only by the separate administrator-side importer; the dashboard has no Excel upload/import endpoint.

## Table inventory

| Table | Category | Purpose | Initial state |
|---|---|---|---|
| `snapshot_runs` | Report metadata | One record per published report date; source filename, import time, hash, file signature and row counts | Empty |
| `pending_tasks` | Report facts | Pending PR workflow rows per snapshot | Empty |
| `po_records` | Report facts | PR-to-PO conversion rows per snapshot | Empty |
| `nfa_denied_cases` | Report facts | NFA denied-case rows per snapshot | Empty |
| `department_storage_master` | Reference data | Approved plant + storage-location-code to department mapping | Seeded from approved versioned workbook/JSON master |
| `supply_creator_master` | Reference/admin | Active/inactive Supply creator administration | Created; seeded/managed by application logic |
| `dashboard_users` | Identity/authorization | Employee email, role, department, plant scope and active status | Empty until accounts are provisioned |
| `dashboard_config` | Configuration | Supply defaults, mappings and dashboard configuration | Default configuration seeded |
| `app_meta` | Revision control | `config_revision` and `data_revision` values | Seeded (`1` and `0`) |
| `config_audit_log` | Audit | Configuration changes and actor metadata | Empty initially |
| `auth_sessions` | Authentication | Hashed session token, user payload and session activity/expiry metadata | Empty initially |

## Report metadata and fact columns

### `snapshot_runs`

- `id` — generated primary key.
- `report_date` — unique report date.
- `file_name`, `imported_at` — source file and import timestamp.
- `pending_rows`, `po_rows`, `nfa_rows` — imported row counts.
- `file_hash`, `file_size`, `file_mtime_ns` — duplicate/unchanged detection metadata.
- `pending_source_rows`, `pending_skipped_rows`, `po_source_rows`, `po_skipped_rows`, `nfa_source_rows`, `nfa_skipped_rows` — source and skipped row counts.

### `pending_tasks`

- `id`, `snapshot_id`
- `flag`, `project_id`, `rfq`, `sourcing`, `location`, `business`, `plant`
- `step_name`, `pr_number`, `project_owner`, `begin_date`, `task_start_date`
- `tat_status`, `task_owner`, `state`, `report`, `tat_days`, `total_days`
- `pr_creator`, `pr_creator_name`, `pr_value`
- `storage_location_code`, `storage_location`, `aggregation_flag`, `consolidation_flag`
- `purchasing_group`, `pac`, `material_group`, `description`, `pr_document_type`

### `po_records`

- `id`, `snapshot_id`
- `flag`, `project_id`, `rfq`, `sourcing`, `location`, `business`, `plant`
- `pr_number`, `pr_creator`, `pr_creator_name`, `pr_value`
- `aggregation_flag`, `consolidation_flag`, `project_start_date`, `state`
- `po_number`, `po_creator_id`, `po_creator`, `po_date`, `gbs_po_flag`, `report`, `po_count`
- `purchasing_group`, `pac`, `material_group`, `description`, `pr_document_type`

### `nfa_denied_cases`

- `id`, `snapshot_id`, `pr_number`, `project_id`, `status`, `task_name`, `task_owner`, `pr_value`, `po_number`, `raw_json`

## Reference, configuration and identity columns

### `department_storage_master`

- Composite key: `plant_code`, `storage_location_code`.
- Other fields: `storage_location_name`, `department`, `location_name`, `supply_pending_rows`, `mapping_status`, `reviewer_comments`, `master_version`.
- Only approved plant/code combinations are mapped. Unknown or unapproved combinations resolve to `Unmapped`; do not infer departments from names.

### `dashboard_users`

- `employee_id` — primary employee key.
- `display_name`, `role`, `department`, `plant_codes_json`, `active`, `updated_at`, `email`.
- Canonical role values are exactly `SUPER_ADMIN`, `ALL_DEPARTMENT`, and `USER_DEPARTMENT`.
- `SUPER_ADMIN`: full application and configuration access; the primary account is provisioned separately.
- `ALL_DEPARTMENT`: read-only access across all configured departments and plants.
- `USER_DEPARTMENT`: read-only access limited to the assigned approved department.
- Existing legacy values `VIEWER` and `DEPARTMENT_USER` are migrated automatically to `ALL_DEPARTMENT` and `USER_DEPARTMENT` during schema initialization. New API writes and records use canonical values only.
- One active Super Admin is enforced by a filtered unique index. Email uniqueness is also enforced for nonblank emails.

### `supply_creator_master`

- `creator_name` — primary key.
- `status`, `source`, `first_seen`, `updated_at`.

### `dashboard_config`

- `config_key` — primary key.
- `config_value` — serialized configuration value.

### `app_meta`

- `meta_key` — primary key.
- `meta_value` — string value representing configuration/data revision.
- `data_revision` starts at `0` and advances after a successful report publish.

### `config_audit_log`

- `id`, `revision`, `actor_employee_id`, `actor_role`, `action`, `changed_at`, `old_value`, `new_value`.

### `auth_sessions`

- `token_hash` — primary key; raw session tokens are not stored.
- `user_json`, `expires_at`, `created_at`, `employee_key`, `last_seen_at`, `last_activity_at`.
- A filtered unique index enforces at most one active stored session per non-null employee key.

## Indexes and constraints

The baseline schema migration creates indexes for:

- Pending rows by `(snapshot_id, pr_number)`, `pr_number`, `(pr_number, snapshot_id)`, `(snapshot_id, task_owner)`, `(snapshot_id, storage_location)`, `(snapshot_id, plant)`, `(snapshot_id, pr_creator_name)`, and `(snapshot_id, step_name)`.
- PO rows by `(snapshot_id, pr_number)`, `pr_number`, `(pr_number, snapshot_id)`, and `(snapshot_id, pr_creator_name)`.
- Department mapping by `department` and `(plant_code, storage_location_code)`.
- User email lookup and uniqueness.
- Session employee lookup and uniqueness.
- One active Super Admin.

The SQL Server schema verification checks that required filtered unique indexes and the exact release-required migration version exist before the application starts.

## Fresh database expected state

After `migrate_database.py` succeeds on a brand-new database:

- All eleven application tables above exist in `dbo`.
- `snapshot_runs`, `pending_tasks`, `po_records`, and `nfa_denied_cases` contain no report data.
- The approved department master is loaded.
- Default dashboard configuration exists.
- `app_meta.config_revision` is initialized and `app_meta.data_revision` is `0`.
- `dashboard_users` has no provisioned Super Admin until `provision_super_admin.py` is run.

## Read-only DBA verification query

Run in SQL Server Management Studio after initialization:

```sql
SELECT
    s.name AS schema_name,
    t.name AS table_name,
    SUM(p.rows) AS row_count
FROM sys.tables AS t
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
LEFT JOIN sys.partitions AS p
    ON p.object_id = t.object_id AND p.index_id IN (0, 1)
WHERE s.name = N'dbo'
  AND t.name IN (
    N'snapshot_runs', N'pending_tasks', N'po_records', N'nfa_denied_cases',
    N'department_storage_master', N'supply_creator_master', N'dashboard_users',
    N'dashboard_config', N'app_meta', N'config_audit_log', N'auth_sessions'
  )
GROUP BY s.name, t.name
ORDER BY t.name;
```

For a fresh database, verify that the four report tables have zero rows. `department_storage_master`, `dashboard_config` and `app_meta` are expected to be populated by initialization.

## Retention

The standalone importer applies the configured rolling retention period (30 days by default) to report snapshots after a successful import. This is snapshot retention, not a replacement for SQL Server backup policy. The DBA must retain backups according to corporate requirements.
