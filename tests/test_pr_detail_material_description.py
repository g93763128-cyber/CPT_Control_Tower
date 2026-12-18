from pathlib import Path

def test_pr_detail_material_description_is_rendered_once_without_repeating_label():
    source = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "dashboard.js"
    js = source.read_text(encoding="utf-8")
    assert '<span>MATERIAL DESCRIPTION</span><strong>${esc(description)}</strong>' in js
    assert '<div>Material Description - ${esc(description)}</div>' not in js
