# JSW PR-to-PO Control Tower

Internal procurement dashboard for authorised JSW users. Production data is stored in Microsoft SQL Server.

## Application files

- `app/` — application, API, authentication, database access and UI assets.
- `config/` — approved department/storage-location master.
- `provision_super_admin.py` — initial Super Admin provisioning.
- `run_server.py` — server entry point.
- `run_dashboard.py` — local dashboard entry point.
- `setup_server.py` — Python environment setup.
- `requirements.txt` — runtime dependencies.
- `.env.example` — configuration variable names only; IT creates the private `.env`.

## Configuration boundary

Do not commit `.env`, credentials, certificates, employee data, Ariba reports, exports, logs, database files or backups. Configure SQL Server and directory-service values in the server-side `.env`.

## Tests

Run `python -m pytest -q`. Tests use a test-only SQLite adapter; this does not replace integration testing against the target SQL Server.


### SQL Server connection settings

Set `JSW_SQLSERVER_HOST`, `JSW_SQLSERVER_PORT`, `JSW_SQLSERVER_DATABASE`, and `JSW_SQLSERVER_AUTH` in the private server-side `.env`. For SQL authentication, also set `JSW_SQLSERVER_USERNAME` and `JSW_SQLSERVER_PASSWORD`. Never commit `.env` to source control.
