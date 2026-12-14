# JSW Supply Department Master — approved release

Version: `jsw-supply-department-master-2026-12-12-v1`

Source: `JSW_Storage_Location_Department_Mapping_APPROVED.xlsx` (Mapping Review sheet).

- 139 records are loaded as `CONFIRMED`, based on the user's approval of the Reviewer Comments column.
- Scope: Supply PR numbers beginning `160` or `084`.
- Matching key: exact `plant_code` + `storage_location_code`.
- Any missing/unknown plant + storage-code pair resolves to `Unmapped`; no department is inferred from a storage-location name.
- The master table is `department_storage_master` in the application SQLite database.
- Super Admin read endpoint: `GET /api/admin/department-master`.
- `ensure_department_master()` seeds/updates the table idempotently during application database initialization.

The original workbook is retained unchanged as the source artifact. The JSON file is the normalized runtime seed. Subsequent business changes should be versioned and approved before updating the JSON seed.


## Runtime enforcement (final integration)

- Department grouping and department-user scope resolve against `plant_code + storage_location_code` only.
- Supply PR prefixes are `160` and `084`.
- Any unmatched plant/code pair is `Unmapped`; storage-location names are display-only and are never used as lookup keys.
- All 139 master rows are `CONFIRMED`.
- Employee access management uses company email ID as the sole visible/account identity; employee ID is not requested or displayed in the Admin Panel.
