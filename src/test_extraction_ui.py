"""
End-to-end UI test for the Extraction screen.

The test seeds an isolated SQLite registry with one clearly labelled synthetic
PDF fixture, opens app.py with Streamlit's AppTest harness, selects that
document on the Extraction screen, runs extraction, and checks the saved
artefacts.  The real data/ess_registry.db, data/processed, and data/raw are
never touched.

Run from the project root:
    python src/test_extraction_ui.py
"""
import hashlib
import os
import pathlib
import shutil
import sys
import tempfile

from fpdf import FPDF

_SRC_DIR = pathlib.Path(__file__).parent.resolve()
_PROJECT_ROOT = _SRC_DIR.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

_TEMP_ROOT = pathlib.Path(tempfile.mkdtemp(prefix="ess_extraction_ui_"))
_DB_PATH = _TEMP_ROOT / "ess_registry.db"
_PROCESSED_ROOT = _TEMP_ROOT / "processed"
_FIXTURE_ROOT = _TEMP_ROOT / "fixtures"
_FIXTURE_ROOT.mkdir(parents=True, exist_ok=True)

# These must be set before app.py imports registry and extractor.
os.environ["ESS_REGISTRY_DB"] = str(_DB_PATH)
os.environ["ESS_PROCESSED_DIR"] = str(_PROCESSED_ROOT)

import registry  # noqa: E402

from streamlit.testing.v1 import AppTest  # noqa: E402

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
_results = []

DOC_ID = "CPI_technical_uiflow"


def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    _results.append((label, condition))


def cleanup():
    shutil.rmtree(_TEMP_ROOT, ignore_errors=True)


def make_fixture_pdf(path):
    """Create a one-page technical fixture with a drawn, extractable table."""
    pdf = FPDF(unit="mm", format="A4")
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()
    pdf.set_font("helvetica", "B", 12)
    pdf.cell(
        0,
        8,
        "TECHNICAL UI TEST FIXTURE - NOT ESS DATA",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("helvetica", "", 9)
    headers = ["Item", "Value A", "Value B"]
    rows = [["TECH-UI", "10", "20"], ["TECH-UI-2", "", "40"]]
    widths = [55, 35, 35]
    y = 32
    for row_index, row in enumerate([headers] + rows):
        x = 15
        for column_index, value in enumerate(row):
            pdf.set_xy(x, y + row_index * 8)
            pdf.cell(
                widths[column_index],
                8,
                value,
                border=1,
                align="L",
            )
            x += widths[column_index]
    pdf.output(str(path))


def seed_document(fixture_path):
    data = fixture_path.read_bytes()
    checksum = hashlib.sha256(data).hexdigest()
    doc = {
        "id": DOC_ID,
        "dataset": "CPI",
        "name": "technical_ui_fixture.pdf",
        "year": 2024,
        "sub": "01",
        "checksum": checksum,
        "disk_path": str(fixture_path.resolve()),
        "size": len(data),
        "method": "Technical test fixture",
        "source_url": "",
        "retrieved_at": "",
        "pdf_quality": "Not assessed",
        "status": "registered",
        "stored_at": "2024-01-01 00:00:00",
    }
    error = registry.init_db()
    if error:
        return None, error
    status, error = registry.register_document(doc)
    if error:
        return None, error
    if status != "added":
        return None, "unexpected registry status: " + str(status)
    return doc, None


def run_test():
    print("\n=== Extraction screen UI test ===\n")

    fixture_path = _FIXTURE_ROOT / "technical_ui_fixture.pdf"
    make_fixture_pdf(fixture_path)
    doc, seed_error = seed_document(fixture_path)
    check("fixture document registered in isolated registry", doc is not None, str(seed_error))
    if doc is None:
        return

    at = AppTest.from_file(
        str(_PROJECT_ROOT / "app.py"), default_timeout=30
    ).run()
    check("initial app run has no exceptions", len(at.exception) == 0, str(list(at.exception)))

    at.radio(key="nav_page").set_value("🔍 Extraction").run()
    check(
        "Extraction screen renders with a registered document",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    source_select = at.selectbox(key="ext_src_sel")
    check("source selector exists", source_select is not None)
    source_select.select(DOC_ID).run()
    check(
        "source selector retains the document",
        at.selectbox(key="ext_src_sel").value == DOC_ID,
        str(at.selectbox(key="ext_src_sel").value),
    )
    check(
        "Extraction screen still has no exceptions after selection",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    run_button = at.button(key="ext_run_btn")
    check("run extraction button exists", run_button is not None)
    run_button.click().run()
    check(
        "run extraction has no UI exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    metadata_path = _PROCESSED_ROOT / DOC_ID / "extraction_metadata.json"
    check("metadata output was published under data/processed", metadata_path.is_file(), str(metadata_path))
    check(
        "output directory is the isolated processed root",
        metadata_path.parent.parent == _PROCESSED_ROOT,
        str(metadata_path.parent.parent),
    )

    import extractor  # imported after app so the environment override is in effect

    metadata, load_error = extractor.load_extraction(DOC_ID)
    check("saved extraction metadata reloads", metadata is not None and load_error is None, str(load_error))
    if metadata is None:
        return
    check(
        "extraction completed for the fixture",
        metadata.get("status") in ("completed", "completed_with_warnings"),
        str(metadata.get("status")),
    )
    check(
        "page count is correct",
        metadata.get("summary", {}).get("pages_processed") == 1,
        str(metadata.get("summary", {}).get("pages_processed")),
    )
    check(
        "table was extracted from the fixture",
        metadata.get("summary", {}).get("table_count", 0) >= 1,
        str(metadata.get("summary", {}).get("table_count")),
    )
    tables = metadata.get("tables", [])
    check("table metadata is present", bool(tables))
    if tables:
        table = tables[0]
        check(
            "original table headers are preserved",
            table.get("header_original") == ["Item", "Value A", "Value B"],
            str(table.get("header_original")),
        )
        rows, row_error = extractor.read_table_rows(table.get("csv_path", ""))
        check("table CSV reloads", row_error is None, str(row_error))
        check(
            "table CSV starts with the original header row",
            bool(rows) and rows[0] == ["Item", "Value A", "Value B"],
            str(rows[:1]),
        )
        check(
            "table values are preserved",
            rows[1:3]
            == [["TECH-UI", "10", "20"], ["TECH-UI-2", "", "40"]],
            str(rows[1:3]),
        )
        check(
            "empty table cell remains empty",
            any(row == ["TECH-UI-2", "", "40"] for row in rows),
        )

    text_path = _PROCESSED_ROOT / DOC_ID / "text.json"
    check("text output exists", text_path.is_file(), str(text_path))
    pages, text_error = extractor.load_text_pages(DOC_ID)
    check("saved page text reloads", text_error is None, str(text_error))
    check(
        "saved page text contains the fixture label",
        any("TECHNICAL UI TEST FIXTURE" in page.get("text", "") for page in pages),
    )

    # The screen reads saved outputs on its next run, rather than relying on
    # session-only state from the button click.
    at.run()
    check(
        "Extraction screen re-renders saved outputs without exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )
    table_selector = at.selectbox(key="ext_table_sel_" + DOC_ID)
    check("table preview selector exists after extraction", table_selector is not None)
    text_area = at.text_area(key="ext_text_value_" + DOC_ID + "_1")
    check("page text preview exists after extraction", text_area is not None)
    check(
        "run button changes to re-run after extraction",
        at.button(key="ext_run_btn").label == "Re-run extraction",
        str(at.button(key="ext_run_btn").label),
    )

    at.button(key="ext_run_btn").click().run()
    check(
        "re-run extraction has no UI exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )
    check(
        "re-run leaves no temporary output directory",
        list(_PROCESSED_ROOT.glob("." + DOC_ID + ".tmp-*")) == [],
    )


def main():
    try:
        run_test()
    finally:
        cleanup()
    total = len(_results)
    passed = sum(1 for _, ok in _results if ok)
    print(f"\n=== Results: {passed}/{total} passed ===")
    failed = [name for name, ok in _results if not ok]
    if failed:
        print("FAILED:")
        for name in failed:
            print("  - " + name)
        sys.exit(1)
    print("All extraction UI tests passed.")


if __name__ == "__main__":
    main()
