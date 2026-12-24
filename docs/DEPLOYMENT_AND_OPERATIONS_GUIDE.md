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
- Port: `1433`
- Database: `CPTControlTower`
- Driver: `ODBC Driver 18 for SQL Server`
- Encryption: enabled; certificate validation enabled (`TrustServerCertificate=no`)

The SQL password is not included in this package. Have IT create separate accounts and provide credentials securely:

1. **Schema identity:** temporary DDL permissions needed only to initialize/upgrade the schema. Revoke DDL permissions after successful initialization.
2. **Web runtime identity:** only the data access permissions required by the running dashboard. No schema DDL permission.
3. The separately maintained local importer requires its own least-privilege SQL identity for report snapshot writes; that utility is configured and operated outside this repository.

Do not use the SQL Server `sa` account for normal application operation. The separate local importer must also use its own least-privilege identity.

## 3. Application-server installation

Use a supported Windows Server host with Python 3.11 or newer, outbound access to the approved internal package source, network access to SQL Server, and the approved ODBC Driver 18 installed.

1. Extract the complete release into a stable folder, for example `C:\JSW\PRPO_Control_Tower`.
2. IT creates the Python virtual environment and installs the dependencies using its approved deployment process. For a manual installation:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

3. IT places the private `.env` file in the project root. The separate local importer is configured independently on the administrator's computer; its files and credentials are not part of this repository.

## 4. Initialize the SQL Server schema

1. Ask the DBA to confirm that the existing database `CPTControlTower` is available. The application does not create a SQL Server database.
2. For a fresh installation or approved schema change, configure `.env` with the temporary schema identity. Keep `JSW_SQLSERVER_DRIVER` set to the driver installed on the server, `JSW_SQLSERVER_ENCRYPT=yes`, and `JSW_SQLSERVER_TRUST_CERT=no` unless IT's certificate design requires an approved change.
3. During the deployment window, run `python provision_super_admin.py --email <approved-jsw-email>` (add `--employee-id <employee-id>` if AD returns a separate employee ID). It applies the idempotent schema bootstrap and provisions that application role. Existing Ariba report rows are retained. A fresh database receives empty report tables. It will not replace a different active Super Admin.
4. Replace the temporary schema credentials in `.env` with the least-privilege runtime identity. For an already initialized database with no schema changes, skip the bootstrap and configure the runtime identity directly.
5. Run `run_dashboard.py`. Normal startup performs read-only schema verification; it does not run schema DDL or scan/delete expired sessions before Uvicorn starts.

The current release does not use a versioned `dbo.schema_migrations` ledger. Keep the runtime identity separate from the temporary schema identity and do not manually create a second copy of the tables. See [SCHEMA_MIGRATIONS.md](SCHEMA_MIGRATIONS.md) for the bootstrap and runtime verification behavior.

## 5. Configure the web application

1. After any one-time bootstrap, `.env` on the application server must use the runtime SQL identity supplied by IT and point to the same SQL Server host, port and database.
2. Configure LDAP values using the actual JSW AD/LDAP details from IT: `JSW_LDAP_HOST`, `JSW_LDAP_PORT`, `JSW_LDAP_USE_SSL`, `JSW_LDAP_BASE_DN`, and `JSW_LDAP_DOMAIN`.
3. Keep `JSW_DATABASE_BACKEND=sqlserver`, `JSW_ENVIRONMENT=production`, `JSW_AUTH_PROVIDER=ldap`, `JSW_LDAP_ENABLED=1`, and `JSW_COOKIE_SECURE=1` for production.
   Configure the reverse proxy to preserve the public Host and port so same-origin checks match. The application compares the browser Origin or Referer host with the request Host and continues to reject browser requests marked cross-site.
   The app removes configuration audit entries older than two calendar months at startup and once per day. The runtime SQL identity therefore needs `DELETE` permission on `dbo.config_audit_log`; grant no broader delete access for this retention job.
4. Keep the application bound to loopback behind an approved internal HTTPS reverse proxy unless IT has explicitly designed another secure topology. The reverse proxy handles HTTPS and internal DNS; do not expose the Uvicorn port directly to untrusted networks.
   The default SQLAlchemy pool is 20 connections plus up to 20 overflow connections per application process. Tune `JSW_SQLSERVER_POOL_SIZE` and `JSW_SQLSERVER_MAX_OVERFLOW` with the DBA after measuring SQL Server capacity and concurrent dashboard use.
5. Start the application:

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
- [ ] One-time schema bootstrap completes using the approved schema identity; normal startup verifies required tables/indexes in `dbo` without DDL.
- [ ] Fresh database has zero report snapshots and zero PR/PO/NFA report rows.
- [ ] Runtime identity can read required tables and perform only approved configuration writes.
- [ ] The separately maintained local importer is integration-tested with an approved workbook and least-privilege SQL identity.
- [ ] LDAP login works for the provisioned Super Admin and sample department users.
- [ ] Department scope and role permissions are enforced server-side.
- [ ] A report published by the separately maintained importer appears in SQL Server and dashboard; a second user sees the same latest report.
- [ ] HTTPS, secure cookies, reverse proxy, internal DNS, backups and restore are verified.
- [ ] Load test reflects the requested target of at least 50 concurrent users against the IT application host and SQL Server.

The package's automated tests are local unit tests. They do not certify live SQL Server, LDAP, HTTPS, backup/restore, or 50-user performance; complete the load test on the target IT environment before confirming that capacity.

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
| Dashboard reports missing or outdated schema | Apply the one-time schema bootstrap using the approved schema identity, then restart and check `/health/ready`; do not grant DDL to the normal runtime identity. |
| Dashboard data request returns SQL Server error 8632 | Deploy the release with temp-table-based inactive-creator and movement creator filtering, then restart the application; verify `/api/build-info` returns `JSW-PRPO-PUBLIC-ORIGIN-24DEC2026-AUTHFIX4`. This fix requires no database schema change or Ariba re-import. |
| Login page shows 401 for `/api/auth/config` | That configuration endpoint must be publicly readable for the sign-in page. Verify the deployed build and ensure the reverse proxy does not require an existing login for `/api/auth/config`. |
| Login POST returns 504 or HTML instead of JSON | Check `dashboard.log` for the sign-in stage (`LDAP sign-in`, `SQL dashboard account lookup`, or `SQL session creation`) and have IT verify server connectivity to LDAPS and SQL Server. The browser reports HTTP errors without trying to parse gateway HTML as JSON. |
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
