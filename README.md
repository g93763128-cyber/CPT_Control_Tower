# JSW PR-to-PO Control Tower

Internal JSW procurement dashboard. **Microsoft SQL Server is the only production data store and the single source of truth.** The web dashboard is for viewing and administration; Ariba Excel ingestion is a separate administrator-side command-line program.

## Architecture at a glance

```text
IT one-time setup
  └─ SQL Server database + complete schema + approved department master
       ├─ Dashboard web application (read / authorised configuration writes)
       │    └─ LDAP authentication and server-side role/department scope
       └─ Separate administrator laptop importer
            └─ Configured OneDrive-synced folder or explicitly selected .xlsx/.xlsm files
                 └─ validated transactional writes to SQL Server
```

- The initial SQL database contains the application tables, indexes, default settings, approved mapping master, and empty Ariba snapshot tables.
- There is **no Excel upload, import, or folder-scanning control or endpoint in the dashboard frontend**.
- The importer is `import_ariba_reports.py`. It runs separately on an authorised administrator's laptop, scans the configured local OneDrive-synced folder by default, and also accepts explicit file paths or a `--folder` override. It does not send workbooks through the web application.
- All dashboard users read PR/PO report data from SQL Server. A successful import advances the central data revision so the dashboard can refresh against the newly published snapshot.

## Folder map

| Path | Purpose |
|---|---|
| `app/` | FastAPI application, APIs, authentication, SQL access and static dashboard |
| `config/` | Approved department/storage-location mapping master |
| `sql_loader/` | Workbook validation, transformation and transactional SQL import; used only by the standalone importer |
| `initialize_sql_schema.py` | One-time schema and approved department-master initializer |
| `provision_super_admin.py` | One-time initial Super Admin provisioning |
| `run_server.py` | Shared web application launcher |
| `run_dashboard.py` | Local loopback testing launcher |
| `import_ariba_reports.py` | Separate administrator-side Ariba importer |
| `.env.example` | Single private SQL Server and web-runtime configuration template (IT supplies the real `.env` separately) |
| `.env.importer.example` | Private importer SQL identity template |
| `docs/` | Deployment, schema, import and troubleshooting guides |

## Quick start

Read `docs/DEPLOYMENT_AND_OPERATIONS_GUIDE.md` before running the application. The short sequence is:

1. IT creates/approves the SQL Server database and dedicated SQL identities.
2. IT installs the dependencies from `requirements.txt` and provides the private `.env` separately.
3. Run `python initialize_sql_schema.py` once to create application tables inside the existing `CPTControlTower` database. This does not create a SQL Server database.
4. Provision the initial Super Admin with `python provision_super_admin.py --email approved.admin@jsw.in`.
5. Start the web application with `python run_server.py` behind the approved HTTPS reverse proxy.
6. On the administrator laptop, install the dependencies, configure `.env.importer`, and run `import_ariba_reports.py` to scan the configured OneDrive-synced report folder.

The report tables are intentionally empty after step 3 until the administrator imports the first report.

## SQL Server connection information

The supplied target is `172.21.25.113:1433`, database `CPTControlTower`, using Microsoft ODBC Driver 18. Connection secrets are intentionally not included in this ZIP. Ask JSW IT/DBA for separate least-privilege identities for schema initialization, web runtime, and importer writes. Do not use `sa` as the normal application or importer identity.

## Important production boundaries

- Production backend is SQL Server. SQLite is supported only by the automated unit-test adapter.
- The web application must not be exposed directly to the public internet. IT must configure internal DNS, HTTPS termination, secure cookies, firewall rules and certificate trust.
- The current server launcher uses one ASGI worker. The 200–300 concurrent-user target is **not load-certified** by the unit test suite; conduct a representative load test in the JSW environment before production approval.
- SQL Server connectivity, LDAP integration, the exact Ariba workbook version, and production HTTPS have not been verified by this source package's local test run.

## Tests

From the project root:

```powershell
.venv\Scripts\python.exe -m pytest -q
```

Tests use a test-only SQLite adapter. Passing tests do not replace integration testing against the target SQL Server and JSW Active Directory.


## Canonical role model

- `SUPER_ADMIN`: full application administration and all-data access.
- `ALL_DEPARTMENT`: organization-wide read-only access, including authorized Excel exports.
- `USER_DEPARTMENT`: read-only access and exports limited server-side to approved plant + storage-location pairs for the assigned department.

Administrative API routes are denied to both non-Super-Admin roles. Role/department/plant-scope changes revoke existing sessions. See `docs/DEPLOYMENT_AND_OPERATIONS_GUIDE.md` for the complete permission matrix.
