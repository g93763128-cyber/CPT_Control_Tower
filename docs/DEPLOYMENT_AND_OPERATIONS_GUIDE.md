# Deployment and Operations Guide

## 1. What this system does

The PR-to-PO Control Tower is a SQL Server-backed dashboard. SQL Server stores the application's users, access roles, configuration, approved department mappings, report snapshots and audit/session records.

**The dashboard does not import Excel.** It has no Ariba Excel upload screen, workbook-import API, or report-folder scanner. The separate `import_ariba_reports.py` programme is run by an authorised administrator from their laptop. It scans the configured OneDrive-synced source folder by default, or accepts explicit file paths / a `--folder` override, and writes validated data directly to central SQL Server.

### Responsibility split

| Activity | Owner | Where it runs |
|---|---|---|
| Create database and SQL identities | JSW DBA / IT | SQL Server |
| Create application tables and approved mapping master | IT / deployment operator | Application server, one time |
| Configure LDAP, HTTPS and runtime connection | JSW IT | Application server / reverse proxy |
| Provision first Super Admin | IT / authorised deployment operator | Application server, one time |
| View dashboard | Authorised JSW users | Browser |
| Select and import Ariba workbooks | Authorised administrator | Administrator laptop, separate CLI |
| Store and serve report data | Application | Central SQL Server |

## 2. Target environment details

The SQL Server endpoint supplied for this deployment is:

- Host: `172.21.25.113`
- Port: `1433`
- Database: `CPTControlTower`
- Driver: `ODBC Driver 18 for SQL Server`
- Encryption: enabled; certificate validation enabled (`TrustServerCertificate=no`)

The SQL password is not included in this package. Have IT create separate accounts and provide credentials securely:

1. **Schema identity:** temporary DDL permissions needed only to initialize/upgrade the schema. Revoke DDL permissions after successful initialization.
2. **Web runtime identity:** only the data access permissions required by the running dashboard. No schema DDL permission.
3. **Importer identity:** only the required read/write permissions for report snapshot tables, metadata/revision and retention operations. No general DBA permission.

Do not use the SQL Server `sa` account for the web application or regular importer operation. The examples use blank username/password placeholders for IT to populate privately.

## 3. Application-server installation

Use a supported Windows Server host with Python 3.11 or newer, outbound access to the approved internal package source, network access to SQL Server, and the approved ODBC Driver 18 installed.

1. Extract the complete release into a stable folder, for example `C:\JSW\PRPO_Control_Tower`.
2. IT creates the Python virtual environment and installs the dependencies using its approved deployment process. For a manual installation:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

3. IT places the private `.env` file in the project root. The same `.env` is used by the dashboard and schema initializer. The importer has its own private `.env.importer` on the administrator's laptop.

## 4. Initialize SQL Server schema once

1. Ask the DBA to confirm that the existing database `CPTControlTower` is available. The application does not create a SQL Server database.
2. Configure the SQL connection once in `.env` (host, port, existing database name, authentication mode and credentials supplied by IT). The dashboard and schema initializer read these same settings. Keep `JSW_SQLSERVER_DRIVER=ODBC Driver 18 for SQL Server`, `JSW_SQLSERVER_ENCRYPT=yes`, and `JSW_SQLSERVER_TRUST_CERT=no` unless IT's certificate design requires an approved change.
3. Confirm the configured SQL identity has `dbo` as its default schema and the required table/index creation permissions for this one-time initialization.
4. Run once:

```powershell
.venv\Scripts\python.exe initialize_sql_schema.py
```

The initializer creates/upgrades the application schema, indexes, session constraints, default dashboard settings and the approved department/storage-location master. The Ariba report tables (`snapshot_runs`, `pending_tasks`, `po_records`, `nfa_denied_cases`) have no report rows on a fresh database.
5. If IT grants temporary DDL permissions to the configured identity, ask the DBA to revoke those permissions after successful initialization. The same `.env` connection settings remain in use; do not create a second schema connection file.

Do not manually create a second copy of these tables. `initialize_sql_schema.py` and the versioned application migrations are the authoritative schema definition.

## 5. Configure the web application

1. Edit `.env` on the application server using the runtime SQL identity supplied by IT. It should point to the same SQL Server host, port and database.
2. Configure LDAP values using the actual JSW AD/LDAP details from IT: `JSW_LDAP_HOST`, `JSW_LDAP_PORT`, `JSW_LDAP_USE_SSL`, `JSW_LDAP_BASE_DN`, and `JSW_LDAP_DOMAIN`.
3. Keep `JSW_DATABASE_BACKEND=sqlserver`, `JSW_ENVIRONMENT=production`, `JSW_AUTH_PROVIDER=ldap`, `JSW_LDAP_ENABLED=1`, and `JSW_COOKIE_SECURE=1` for production.
4. Keep the application bound to loopback behind an approved internal HTTPS reverse proxy unless IT has explicitly designed another secure topology. The reverse proxy handles HTTPS and internal DNS; do not expose the Uvicorn port directly to untrusted networks.
5. Provision the first Super Admin using the approved registered JSW AD email:

```powershell
.venv\Scripts\python.exe provision_super_admin.py --email approved.admin@jsw.in
```

The default email in the script is `gourav.kulaste@jsw.in`, but explicitly passing the approved email is preferred. This provisions the application role only; it does not create an AD account or set an AD password. Authentication remains with JSW LDAP.
6. Start the application:

```powershell
.venv\Scripts\python.exe run_server.py
```

For a shared deployment, configure the approved Windows service/process supervisor so the application starts and restarts under the designated service identity. Keep logs in the protected log directory.

## 6. Set up the separate administrator-side importer

This setup is performed on the administrator's laptop, not in the dashboard and not on each dashboard user's computer.

1. Copy the approved release folder to the administrator laptop, or obtain it from the internal software distribution location.
2. Install Python 3.11 or newer and Microsoft ODBC Driver 18. The laptop must have network connectivity and firewall permission to reach `172.21.25.113:1433`.
3. Create a virtual environment and install dependencies using the approved process. For a manual installation:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

4. Copy `.env.importer.example` to `.env.importer`, then enter the SQL host/port/database and dedicated importer SQL identity supplied by IT. Do not use `sa`.
5. Do not commit or email `.env.importer`; keep it local and protected.

### Import one report

```powershell
.venv\Scripts\python.exe import_ariba_reports.py "C:\Users\YourUser\Downloads\Ariba_Report_16-12-2026.xlsx"
```

### Import several explicitly selected reports

```powershell
.venv\Scripts\python.exe import_ariba_reports.py `
  "C:\Reports\Ariba_Report_15-12-2026.xlsx" `
  "C:\Reports\Ariba_Report_16-12-2026.xlsx"
```

Use the real file paths. With no file arguments, the importer scans the configured local OneDrive-synced source folder. It does not use the OneDrive API and does not recursively scan subfolders. It does not use the dashboard. It prints each file's status and imported row counts. An identical report is marked unchanged; unsupported or invalid files fail validation rather than silently replacing a good snapshot.

## 7. What happens after import

1. The importer validates workbook structure and data limits.
2. It computes a file hash and checks for an already imported report.
3. It stages and writes the report snapshot in a database transaction.
4. If the import fails, the previous committed snapshot remains available.
5. On success, the importer advances the SQL data revision and applies the rolling 30-day snapshot retention policy.
6. The dashboard reads the latest published data from SQL Server. Other users do not need the workbook or importer installed. They refresh/reload the dashboard to retrieve the newest SQL snapshot; the application also checks the central revision for refresh behavior.

## 8. Daily operating routine

1. Administrator downloads the official Ariba report workbook(s).
2. Administrator opens PowerShell in the importer project folder.
3. Administrator runs the separate importer command with the exact file path(s).
4. Administrator checks that each intended report shows `IMPORTED` or `UNCHANGED`, and that no file shows `FAILED`.
5. Administrator opens the dashboard and confirms the latest report date and expected row counts.
6. Other users continue using the dashboard; they never import Excel themselves.

## 9. First deployment acceptance checks

Complete these with IT before production sign-off:

- [ ] SQL Server connectivity from the application server and importer laptop.
- [ ] Schema initializer completes and creates all required tables/indexes in `dbo`.
- [ ] Fresh database has zero report snapshots and zero PR/PO/NFA report rows.
- [ ] Runtime identity can read required tables and perform only approved configuration writes.
- [ ] Import identity can publish a test report and run retention without DDL privileges.
- [ ] LDAP login works for the provisioned Super Admin and sample department users.
- [ ] Department scope and role permissions are enforced server-side.
- [ ] Test import appears in SQL Server and dashboard; a second user sees the same latest report.
- [ ] Duplicate report is detected as unchanged; invalid workbook does not damage the last good snapshot.
- [ ] HTTPS, secure cookies, reverse proxy, internal DNS, backups and restore are verified.
- [ ] Load test reflects the expected concurrent-user target (200–300 users if required).

The package's automated tests are local unit tests. They do not certify live SQL Server, LDAP, HTTPS, backup/restore, or 200–300-user performance.

## 10. Backup and recovery

The DBA must include `CPTControlTower` in the corporate SQL Server backup and restore policy. Define RPO/RTO with IT. Test restore to a non-production database before go-live. The `PO_Database` folder is not the central production database; do not back up or restore a local SQLite file as a replacement for SQL Server.

## 11. Troubleshooting

| Symptom | Likely check |
|---|---|
| Schema initialization says missing `.env` | Copy `.env.example` to `.env` and configure the existing SQL Server database connection. |
| ODBC driver not found | Install the approved 64-bit Microsoft ODBC Driver 18 matching Python architecture. |
| Login timeout / server unavailable | Check internal routing, firewall from the host/laptop to TCP 1433, SQL service and server name. |
| Login failed | Confirm SQL authentication mode, account enabled, password, database access and account lockout. |
| Schema identity default schema error | DBA must set the identity's default schema to `dbo`. |
| Dashboard reports missing schema | Run the one-time initializer using the same `.env` as the dashboard; verify the configured SQL identity can access all required tables. |
| LDAP login fails | Check LDAP host, port 636, TLS certificate trust, base DN, domain and network route with IT. |
| Importer says `.env.importer` missing | Copy `.env.importer.example` to `.env.importer` and configure the dedicated import account. |
| Workbook validation fails | Confirm the source is the supported Ariba export and that required worksheets/headers are present. |
| Import succeeds but dashboard appears old | Confirm the report date in SQL `snapshot_runs`, check dashboard API responses and reload; ask IT to inspect data revision and cache behavior. |
| One user sees different data | Check role/plant/department scope and confirm all app instances use the same SQL database. |

## 12. Security reminders

- Never put SQL passwords, LDAP bind credentials, certificates, report workbooks, employee data, exports or logs in Git.
- Never use `sa` for normal application or importer connections.
- Do not share `.env` or `.env.importer` in the source ZIP.
- Use dedicated service identities and least privilege.
- Keep SQL Server encryption enabled and certificate validation on.
- Use approved internal HTTPS, secure cookies, firewall controls and audit logging.

## Canonical role permissions and security boundary

The only supported application roles are `SUPER_ADMIN`, `ALL_DEPARTMENT`, and `USER_DEPARTMENT`.

| Capability | SUPER_ADMIN | ALL_DEPARTMENT | USER_DEPARTMENT |
|---|---|---|---|
| Dashboard, PR search, movement, vertical/owner workload, data-quality report | All configured data | All configured data | Approved department plant + storage-location pairs only |
| PR/owner/vertical Excel exports | All configured data | All configured data | Only approved department records |
| Configuration, mappings, creator defaults, employee/role management, audit administration | Full access | Denied | Denied |
| Write APIs | Allowed when explicitly authorized | Denied | Denied except read/query POST endpoints |

Department scope is enforced server-side from the approved `department_storage_master` plant + storage-location-code pairs. Do not use a user-supplied department, plant, location, or filter as authorization evidence. A user with no confirmed mapping must receive no department business records.

The middleware denies `/api/admin/*` to non-Super-Admin roles, makes `ALL_DEPARTMENT` read-only, and restricts `USER_DEPARTMENT` write methods. Editing a user's role, department, plant scope, or active status revokes their existing sessions; the next request requires re-authentication.

All read APIs, drilldowns, aggregates, movement comparisons, data-quality results and Excel exports must apply the same server-side department boundary. New endpoints must include direct API authorization and cross-department leakage tests before release.
