# Deployment and Operations Guide

## 1. What this system does

The PR-to-PO Control Tower is a SQL Server-backed dashboard. SQL Server stores the application's users, access roles, configuration, approved department mappings, report snapshots and audit/session records.

**The dashboard does not import Excel.** It has no Ariba Excel upload screen, workbook-import API, or report-folder scanner. Ariba report ingestion is performed by a separately maintained utility on the authorised administrator's local computer. That utility is outside this GitHub repository and publishes validated report data directly to the same central SQL Server database.

### Responsibility split

| Activity | Owner | Where it runs |
|---|---|---|
| Create database and SQL identities | JSW DBA / IT | SQL Server |
| Create application tables and approved mapping master | IT / deployment operator | Application server, one time |
| Configure LDAP, HTTPS and runtime connection | JSW IT | Application server / reverse proxy |
| Provision first Super Admin | IT / authorised deployment operator | Application server, one time |
| View dashboard | Authorised JSW users | Browser |
| Store and serve report data | Application | Central SQL Server |

## 2. Target environment details

The SQL Server endpoint supplied for this deployment is:

- Host: `172.21.25.113`
- SQL Server name: `STEELDNA` (verified by a live connection)
- Port: `1433`
- Database: `CPTControlTower`
- Driver: `ODBC Driver 18 for SQL Server`
- Encryption: enabled; certificate validation is temporarily bypassed (`TrustServerCertificate=yes`) because the current SQL Server certificate is expired or not yet valid.

`TrustServerCertificate=yes` encrypts traffic but skips server certificate validation. Use it only as a temporary, IT-approved workaround; have the DBA renew or correct the SQL Server certificate and then set `JSW_SQLSERVER_TRUST_CERT=no`.

The SQL password is not included in this package. Have IT create separate accounts and provide credentials securely:

1. **Schema identity:** temporary DDL permissions needed only to initialize/upgrade the schema. Revoke DDL permissions after successful initialization.
2. **Web runtime identity:** only the data access permissions required by the running dashboard. No schema DDL permission.
3. The separately maintained local importer requires its own least-privilege SQL identity for report snapshot writes; that utility is configured and operated outside this repository.

Do not use the SQL Server `sa` account for normal application operation. If IT explicitly approves a temporary exception, `JSW_SQLSERVER_ALLOW_SA=yes` is required in the private `.env`; this grants the application the `sa` account's unrestricted SQL Server privileges. Remove the exception and switch to a dedicated least-privilege identity as soon as possible. The separate local importer must also use its own least-privilege identity.

## 3. Application-server installation

Use a supported Windows Server host with Python 3.11 or newer, outbound access to the approved internal package source, network access to SQL Server, and the approved ODBC Driver 18 installed.

1. Extract the complete release into a stable folder, for example `C:\JSW\PRPO_Control_Tower`.
2. IT creates the Python virtual environment and installs the dependencies using its approved deployment process. For a manual installation:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

3. IT places the private `.env` file in the project root. The same `.env` is used by the dashboard and migration runner. The separate local importer is configured independently on the administrator's computer; its files and credentials are not part of this repository.

## 4. Apply SQL Server schema migrations

1. Ask the DBA to confirm that the existing database `CPTControlTower` is available. The application does not create a SQL Server database.
2. Configure the SQL connection once in `.env` (host, port, existing database name, authentication mode and credentials supplied by IT). The dashboard and migration runner read these same settings. Keep `JSW_SQLSERVER_DRIVER=ODBC Driver 18 for SQL Server` and `JSW_SQLSERVER_ENCRYPT=yes`. Set `JSW_SQLSERVER_TRUST_CERT=yes` only for the approved temporary workaround described above; restore `no` after the certificate is renewed or corrected.
3. Confirm the configured SQL identity has `dbo` as its default schema and the required table/index creation permissions for the pending migrations.
4. During an approved deployment window, run:

```powershell
.venv\Scripts\python.exe migrate_database.py
```

The migration runner applies pending changes and records their versions and checksums in `dbo.schema_migrations`. On a fresh database the baseline creates the application schema, indexes, session constraints, default dashboard settings and approved department/storage-location master. The Ariba report tables (`snapshot_runs`, `pending_tasks`, `po_records`, `nfa_denied_cases`) have no report rows on a fresh database. Existing installations retain report rows.
5. If IT grants temporary DDL permissions to the configured identity, ask the DBA to revoke those permissions after successful migration. The same `.env` connection settings remain in use; do not create a second schema connection file.

Do not manually create a second copy of these tables. `migrate_database.py` is the primary schema change command. `initialize_sql_schema.py` remains a backward-compatible alias. Readiness remains unhealthy when the database schema is behind or ahead of the running release. See [SCHEMA_MIGRATIONS.md](SCHEMA_MIGRATIONS.md) before adding or applying future migrations.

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
.venv\Scripts\python.exe run_dashboard.py
```

For a shared deployment, configure the approved Windows service/process supervisor so the application starts and restarts under the designated service identity. Keep logs in the protected log directory.

## 6. External Ariba report ingestion boundary

The Ariba importer is maintained and executed separately on the authorised administrator's local computer. It is intentionally not included in this GitHub repository or installed on the IT application server. The importer connects directly to the existing `CPTControlTower` SQL Server database using credentials provisioned by IT.

The importer owner and IT/DBA must separately validate the local utility, workbook version, transactional publishing, duplicate detection, retention behavior and database permissions before production use. After a successful report publication, the dashboard reads the centrally stored data; dashboard users do not need the importer installed.

## 7. Daily dashboard operation

1. The authorised administrator runs the separately maintained importer on their local computer according to its own operating procedure.
2. The importer publishes validated data to the central SQL Server database.
3. The administrator confirms the latest report date and expected row counts in SQL Server/dashboard.
4. Dashboard users access the same centrally stored data; they never import Excel themselves.

## 9. First deployment acceptance checks

Complete these with IT before production sign-off:

- [ ] SQL Server connectivity from the application server and importer laptop.
- [ ] `migrate_database.py` completes, records the expected schema version in `dbo.schema_migrations`, and creates all required tables/indexes in `dbo`.
- [ ] Fresh database has zero report snapshots and zero PR/PO/NFA report rows.
- [ ] Runtime identity can read required tables and perform only approved configuration writes.
- [ ] The separately maintained local importer is integration-tested with an approved workbook and least-privilege SQL identity.
- [ ] LDAP login works for the provisioned Super Admin and sample department users.
- [ ] Department scope and role permissions are enforced server-side.
- [ ] A report published by the separately maintained importer appears in SQL Server and dashboard; a second user sees the same latest report.
- [ ] HTTPS, secure cookies, reverse proxy, internal DNS, backups and restore are verified.
- [ ] Load test reflects the expected concurrent-user target (200–300 users if required).

The package's automated tests are local unit tests. They do not certify live SQL Server, LDAP, HTTPS, backup/restore, or 200–300-user performance.

## 10. Backup and recovery

The DBA must include `CPTControlTower` in the corporate SQL Server backup and restore policy. Define RPO/RTO with IT. Test restore to a non-production database before go-live. The `PO_Database` folder is not the central production database; do not back up or restore a local SQLite file as a replacement for SQL Server.

## 11. Troubleshooting

| Symptom | Likely check |
|---|---|
| Schema initialization says missing `.env` | Ask IT to place the separately supplied private `.env` in the project root and configure the existing SQL Server database connection. |
| ODBC driver not found | Install the approved 64-bit Microsoft ODBC Driver 18 matching Python architecture. |
| Login timeout / server unavailable | Check internal routing, firewall from the host/laptop to TCP 1433, SQL service and server name. |
| Login failed | Confirm SQL authentication mode, account enabled, password, database access and account lockout. |
| Schema identity default schema error | DBA must set the identity's default schema to `dbo`. |
| Dashboard reports missing or outdated schema | Run `migrate_database.py` using the same `.env` as the dashboard; verify the configured SQL identity can access all required tables and that readiness reports the current schema version. |
| LDAP login fails | Check LDAP host, port 636, TLS certificate trust, base DN, domain and network route with IT. |
| Dashboard appears to show old data after a report publication | Confirm the report date in SQL `snapshot_runs`, check dashboard API responses and reload; ask IT to inspect data revision and cache behavior. |
| One user sees different data | Check role/plant/department scope and confirm all app instances use the same SQL database. |

## 12. Security reminders

- Never put SQL passwords, LDAP bind credentials, certificates, report workbooks, employee data, exports or logs in Git.
- Never use `sa` for normal application or importer connections.
- Do not share the private `.env` in the source ZIP. The separate local importer has its own private configuration outside this repository.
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
