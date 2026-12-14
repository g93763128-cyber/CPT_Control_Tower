from app.importer.schema_registry import validate_workbook, canonicalize_headers

def test_column_positions_are_irrelevant():
    headers = ("Task Owner", "PR Number", "Plant Code", "Current Workflow Task")
    found = canonicalize_headers(headers)
    assert found["prnumber"] == 1
    assert found["plant"] == 2
    assert found["stepname"] == 3

def test_known_sheet_aliases_are_accepted():
    sheets = ["Summary", "Pending Cases", "PR to PO Analysis"]
    headers = {
        "Summary": ("Report Date",),
        "Pending Cases": ("PR Number", "Current Workflow Task"),
        "PR to PO Analysis": ("PR Number", "Purchase Order Number"),
    }
    resolved = validate_workbook(sheets, headers)
    assert resolved["pending"] == "Pending Cases"
    assert resolved["po"] == "PR to PO Analysis"


def test_procurement_metadata_headers_are_canonicalized():
    found = canonicalize_headers(("Purchasing Group", "PAC", "Material Group", "Description", "PR Document Type"))
    assert set(found) == {"purchasinggroup", "pac", "materialgroup", "description", "prdocumenttype"}
