# Final correction notes

## PR detail department isolation
- Current PO detail rows now use the same approved department attribution rule as PO lists.
- PO history is restricted through any retained workflow snapshot for the PR, so completed PRs without a pending task in the PO snapshot remain attributable.
- Creator fallback lookups are also department-scoped.
- PO attribution remains fail-closed when no confirmed department mapping exists.

## OneDrive folder importer
- The separate importer scans `C:\Users\1105520\OneDrive - JSW\PO_Database` by default.
- `JSW_ARIBA_SOURCE_DIR` can override the path in private `.env.importer`.
- Initial run processes eligible historical workbooks; later runs use SQL snapshot file hashes to skip unchanged files.
- Only top-level `.xlsx` and `.xlsm` files are scanned. Temporary Excel lock files and zero-byte files are ignored.
- The main dashboard remains free of Excel import controls and folder scanning.

## Validation
- 73 automated tests passed.
- Python compilation passed.
- Two FastAPI startup deprecation warnings remain.
- Live JSW SQL Server, OneDrive sync behaviour, LDAP and production load have not been tested in this environment.
