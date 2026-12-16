# SQL Data Flow

The detailed data flow and responsibility split are documented in:

- `DATA_FLOW_AND_OPERATING_MODEL.md` — system architecture and data ownership.
- `SQL_SERVER_SCHEMA_REFERENCE.md` — table inventory, columns, indexes and fresh-install state.
- `DEPLOYMENT_AND_OPERATIONS_GUIDE.md` — application deployment and operating sequence.

The core rule is unchanged: SQL Server is the sole production data store. The dashboard contains no Excel upload/import/folder scan feature. Ariba ingestion is performed by a separately maintained utility on the authorised administrator's local computer; that utility is intentionally outside this repository and writes validated snapshots directly to the same SQL Server database.
