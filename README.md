# JSW PR-to-PO Control Tower

Internal JSW procurement dashboard. **Microsoft SQL Server is the production data store and single source of truth.** This repository contains the dashboard application and its IT deployment components. The Ariba Excel importer is maintained and operated separately on the authorised administrator's local computer; it is not distributed in this repository.

## Architecture

```text
JSW IT application server
  ├─ FastAPI dashboard (run_dashboard.py)
  ├─ LDAP authentication and server-side role/department scope
  └─ Existing SQL Server database: CPTControlTower

Authorised administrator's local computer (separate utility)
  └─ Ariba report importer ── validated report data ──> same CPTControlTower database
```

- The dashboard has no Excel upload, import, or folder-scanning control or endpoint.
- All dashboard users read PR/PO data from the same central SQL Server database.
- The local importer is a separately maintained utility and is not part of this source package or GitHub repository.
- The initial schema contains application tables and approved department mappings; report tables remain empty until the separate importer publishes the first report.

## Repository contents

| Path | Purpose |
|---|---|
| `app/` | FastAPI application, APIs, authentication, SQL access and dashboard assets |
| `config/` | Approved department/storage-location mapping master |
| `docs/` | Application deployment, data flow and SQL schema documentation |
| `tests/` | Automated application and authorization regression tests |
| `initialize_sql_schema.py` | One-time schema initializer for the existing SQL database |
| `provision_super_admin.py` | Initial Super Admin provisioning |
| `run_dashboard.py` | Dashboard application launcher |
| `requirements.txt` | Python runtime dependencies |
| `pytest.ini` | Test configuration |

## Deployment outline

1. JSW IT confirms that the existing SQL Server database `CPTControlTower` is available and provisions least-privilege SQL identities.
2. IT installs Python 3.11 or newer, Microsoft ODBC Driver 18, and dependencies from `requirements.txt`.
3. IT supplies the private `.env` file separately and places it in the project root. Do not commit it.
4. Run `python initialize_sql_schema.py` once to create the application's tables and indexes inside the existing `CPTControlTower` database. This script does **not** create a SQL Server database.
5. Provision the initial Super Admin with `python provision_super_admin.py --email approved.admin@jsw.in`.
6. Start the dashboard with `python run_dashboard.py` behind the approved internal HTTPS reverse proxy.
7. The separately maintained local importer publishes Ariba reports to the same SQL Server database. It is not installed on the application server by this repository.

Read `docs/DEPLOYMENT_AND_OPERATIONS_GUIDE.md` before deployment.

## SQL Server target

The deployment target supplied by the project is `172.21.25.113:1433`, database `CPTControlTower`, using Microsoft ODBC Driver 18. Connection secrets are intentionally not included. IT must provide the private `.env` and dedicated least-privilege credentials securely. Do not use `sa` for normal application operation.

## Production boundaries

- Production backend is Microsoft SQL Server. SQLite is used only by automated unit tests.
- Do not expose the application directly to the public internet. IT must configure internal DNS, HTTPS termination, secure cookies, firewall rules and certificate trust.
- The current launcher uses one ASGI worker. The 200–300 concurrent-user target is not load-certified; conduct a representative load test in the JSW environment.
- Live SQL Server connectivity, JSW LDAP integration, production HTTPS and the separate local importer integration have not been verified by the repository's unit tests.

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

Administrative API routes are denied to both non-Super-Admin roles. Role/department/plant-scope changes revoke existing sessions. See `docs/DEPLOYMENT_AND_OPERATIONS_GUIDE.md` for the permission boundary.
