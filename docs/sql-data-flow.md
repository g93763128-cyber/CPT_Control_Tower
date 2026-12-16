# SQL Data Flow

The detailed data flow and responsibility split are documented in:

- `DATA_FLOW_AND_OPERATING_MODEL.md` — system architecture and data ownership.
- `SQL_SERVER_SCHEMA_REFERENCE.md` — table inventory, columns, indexes and fresh-install state.
- `DEPLOYMENT_AND_OPERATIONS_GUIDE.md` — complete deployment and operating sequence.
- `IMPORTER_OPERATOR_GUIDE.md` — separate administrator-side Excel importer.

The core rule is unchanged: SQL Server is the sole production data store. The dashboard contains no Excel upload/import/folder scan feature. An authorised administrator runs `import_ariba_reports.py` separately and explicitly supplies workbook file paths; that utility writes the validated snapshots directly to SQL Server.
