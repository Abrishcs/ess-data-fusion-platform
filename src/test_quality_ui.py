"""
End-to-end UI test for the Task 04 quality-assessment panel.

The test seeds an isolated SQLite registry and a synthetic extraction output
under an isolated processed root.  It then opens app.py with Streamlit's
AppTest harness, selects the extracted document, runs quality assessment,
checks the displayed results, filters issues by severity, checks the
download buttons, and re-runs the assessment.

The real data/ess_registry.db, data/processed, data/raw and the real quality
reports are never touched.

Run from the project root:
    python src/test_quality_ui.py
"""
import hashlib
import json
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

_TEMP_ROOT = pathlib.Path(tempfile.mkdtemp(prefix="ess_quality_ui_"))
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

DOC_ID = "CPI_quality_uiflow"


def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    _results.append((label, condition))


def cleanup():
    shutil.rmtree(_TEMP_ROOT, ignore_errors=True)


def make_fixture_pdf(path):
    """Create a small valid PDF; quality assessment uses synthetic output."""
    pdf = FPDF(unit="mm", format="A4")
    pdf.add_page()
    pdf.set_font("helvetica", "B", 12)
    pdf.cell(0, 8, "TECHNICAL QUALITY UI FIXTURE - NOT ESS DATA")
    pdf.output(str(path))


def seed_document(fixture_path):
    data = fixture_path.read_bytes()
    checksum = hashlib.sha256(data).hexdigest()
    doc = {
        "id": DOC_ID,
        "dataset": "CPI",
        "name": "technical_quality_ui_fixture.pdf",
        "year": 2024,
        "sub": "01",
        "checksum": checksum,
        "disk_path": str(fixture_path.resolve()),
        "size": len(data),
        "method": "Technical test fixture",
        "source_url": "",
        "retrieved_at": "",
        "pdf_quality": "Digital",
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


def write_extraction_output():
    """Write a synthetic extraction directory that the app can load."""
    doc_dir = _PROCESSED_ROOT / DOC_ID
    tables_dir = doc_dir / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)

    csv_path = tables_dir / "page_0001_table_001.csv"
    csv_path.write_text(
        "Item,Value\n"
        "A,10\n"
        "B,\n"
        "A,10\n"
        "a,10.0\n",
        encoding="utf-8",
    )

    text_path = doc_dir / "text.json"
    text_path.write_text(
        json.dumps(
            {
                "doc_id": DOC_ID,
                "pages": [
                    {
                        "page_number": 1,
                        "text": "TECHNICAL QUALITY UI FIXTURE - NOT ESS DATA",
                        "char_count": 46,
                        "word_count": 7,
                        "line_count": 1,
                        "has_text": True,
                        "table_count": 1,
                        "image_count": 0,
                        "is_empty": False,
                        "likely_image_only": False,
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    index_path = doc_dir / "tables_index.csv"
    index_path.write_text(
        "global_table_number,page_number,table_number,csv_file,row_count,"
        "data_row_count,column_count\n"
        "1,1,1,tables/page_0001_table_001.csv,5,4,2\n",
        encoding="utf-8",
    )
    summary_path = doc_dir / "summary.txt"
    summary_path.write_text(
        "SYNTHETIC QUALITY UI FIXTURE - NOT ESS DATA\n",
        encoding="utf-8",
    )

    table = {
        "global_table_number": 1,
        "page_number": 1,
        "table_number": 1,
        "csv_file": "tables/page_0001_table_001.csv",
        "csv_path": str(csv_path),
        "row_count": 5,
        "data_row_count": 4,
        "column_count": 2,
        "header_original": ["Item", "Value"],
        "header_is_empty": False,
        "ragged_rows": False,
        "row_lengths": [2, 2, 2, 2, 2],
        "potential_continuation": False,
        "warnings": ["Technical fixture warning: inspect this table."],
    }
    metadata = {
        "schema_version": "1.0",
        "doc_id": DOC_ID,
        "status": "completed_with_warnings",
        "started_at": "2024-01-01T00:00:00+00:00",
        "finished_at": "2024-01-01T00:00:01+00:00",
        "duration_seconds": 0.5,
        "pdf_info": {
            "page_count": 1,
            "file_exists": True,
            "opened": True,
        },
        "summary": {
            "pages_processed": 1,
            "pages_with_text": 1,
            "table_count": 1,
            "tables_with_data": 1,
            "total_text_chars": 46,
            "empty_pages": [],
            "image_only_pages": [],
            "likely_scanned": False,
        },
        "tables": [table],
        "warnings": ["Technical fixture warning: inspect this table."],
        "errors": [],
        "outputs": {
            "output_dir": str(doc_dir),
            "metadata_json": str(doc_dir / "extraction_metadata.json"),
            "text_json": str(text_path),
            "table_index_csv": str(index_path),
            "summary_txt": str(summary_path),
        },
    }
    (doc_dir / "extraction_metadata.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )
    return doc_dir


def run_test():
    print("\n=== Quality assessment UI test ===\n")

    fixture_path = _FIXTURE_ROOT / "technical_quality_ui_fixture.pdf"
    make_fixture_pdf(fixture_path)
    doc, seed_error = seed_document(fixture_path)
    check(
        "fixture document registered in isolated registry",
        doc is not None,
        str(seed_error),
    )
    if doc is None:
        return
    check(
        "registry points at the isolated database",
        registry.db_path() == _DB_PATH,
        str(registry.db_path()),
    )

    doc_dir = write_extraction_output()
    check(
        "synthetic extraction metadata exists under isolated processed root",
        (doc_dir / "extraction_metadata.json").is_file(),
        str(doc_dir),
    )

    at = AppTest.from_file(
        str(_PROJECT_ROOT / "app.py"), default_timeout=45
    ).run()
    check(
        "initial app run has no exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    at.radio(key="nav_page").set_value("🔍 Extraction").run()
    check(
        "Extraction screen renders with an extracted document",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    at.selectbox(key="ext_src_sel").select(DOC_ID).run()
    check(
        "source selector retains the document",
        at.selectbox(key="ext_src_sel").value == DOC_ID,
        str(at.selectbox(key="ext_src_sel").value),
    )
    check(
        "Extraction screen has no exceptions after selection",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    quality_button = at.button(key="quality_run_btn_" + DOC_ID)
    check("quality run button exists", quality_button is not None)
    check(
        "quality run button is enabled when extraction exists",
        not quality_button.disabled,
    )
    check(
        "quality button starts as 'Run quality assessment'",
        quality_button.label == "Run quality assessment",
        str(quality_button.label),
    )

    quality_button.click().run()
    check(
        "quality assessment has no UI exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    quality_dir = _PROCESSED_ROOT / DOC_ID / "quality"
    report_path = quality_dir / "quality_report.json"
    table_csv_path = quality_dir / "table_quality.csv"
    summary_path = quality_dir / "quality_summary.txt"
    check("quality report JSON was written", report_path.is_file(), str(report_path))
    check("table quality CSV was written", table_csv_path.is_file(), str(table_csv_path))
    check("quality summary TXT was written", summary_path.is_file(), str(summary_path))

    report = None
    if report_path.is_file():
        report = json.loads(report_path.read_text(encoding="utf-8"))
    check(
        "report records the document id",
        report is not None and report.get("doc_id") == DOC_ID,
        str(report.get("doc_id") if report else None),
    )
    check(
        "report is assessable and needs review",
        report is not None
        and report.get("overall_status") == "Needs Review",
        str(report.get("overall_status") if report else None),
    )
    indicators = report.get("quality_indicators", {}) if report else {}
    check(
        "report contains completeness",
        indicators.get("completeness_pct") is not None,
        str(indicators.get("completeness_pct")),
    )
    check(
        "report records exact duplicate rows",
        indicators.get("duplicate_row_count") == 1,
        str(indicators.get("duplicate_row_count")),
    )
    check(
        "report records potential duplicate records",
        indicators.get("potential_duplicate_count") == 1,
        str(indicators.get("potential_duplicate_count")),
    )
    check(
        "report records the structural result",
        indicators.get("structural_ok") is True,
        str(indicators.get("structural_ok")),
    )

    check(
        "quality button changes to re-run after assessment",
        at.button(key="quality_run_btn_" + DOC_ID).label
        == "Re-run quality assessment",
        str(at.button(key="quality_run_btn_" + DOC_ID).label),
    )
    check(
        "severity filter exists",
        at.selectbox(key="quality_sev_filter_" + DOC_ID) is not None,
    )
    markdown_values = [getattr(item, "value", "") for item in at.markdown]
    check(
        "overall status is displayed",
        any("Overall status" in str(value) for value in markdown_values),
    )

    download_labels = [
        getattr(item, "label", "")
        for item in at.get("download_button")
    ]
    check(
        "quality JSON download button is displayed",
        any("quality report" in label.lower() for label in download_labels),
        str(download_labels),
    )
    check(
        "quality CSV download button is displayed",
        any("table quality" in label.lower() for label in download_labels),
        str(download_labels),
    )
    check(
        "quality TXT download button is displayed",
        any("quality summary" in label.lower() for label in download_labels),
        str(download_labels),
    )

    at.selectbox(key="quality_sev_filter_" + DOC_ID).set_value("warning").run()
    check(
        "severity filtering has no UI exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )

    at.button(key="quality_run_btn_" + DOC_ID).click().run()
    check(
        "re-run quality assessment has no UI exceptions",
        len(at.exception) == 0,
        str(list(at.exception)),
    )
    check(
        "re-run leaves all three report files in place",
        report_path.is_file()
        and table_csv_path.is_file()
        and summary_path.is_file(),
    )

    # The saved report must also drive the Dashboard and locked Approval view.
    at.radio(key="nav_page").set_value("📊 Dashboard").run()
    check(
        "Dashboard renders with a saved quality report",
        len(at.exception) == 0,
        str(list(at.exception)),
    )
    dashboard_captions = [
        str(getattr(item, "value", "")) for item in at.caption
    ]
    check(
        "Dashboard shows quality assessment progress",
        any("Quality assessment:" in text for text in dashboard_captions),
        str(dashboard_captions[-4:]),
    )
    check(
        "Dashboard shows the Needs Review status count",
        any("Needs Review: 1" in text for text in dashboard_captions),
        str(dashboard_captions[-4:]),
    )

    at.radio(key="nav_page").set_value("✅ Approval").run()
    check(
        "Approval screen renders with a saved quality report",
        len(at.exception) == 0,
        str(list(at.exception)),
    )
    checklist = None
    for frame_item in at.dataframe:
        value = getattr(frame_item, "value", None)
        if (
            value is not None
            and hasattr(value, "columns")
            and "Check" in value.columns
            and "Status" in value.columns
        ):
            checklist = value
            break
    check("Approval validation checklist exists", checklist is not None)
    if checklist is not None:
        status_by_check = dict(
            zip(checklist["Check"], checklist["Status"])
        )
        check(
            "Approval marks quality assessment as done",
            status_by_check.get("PDF quality assessed") == "Done",
            str(status_by_check.get("PDF quality assessed")),
        )
        check(
            "Approval shows the quality status mix",
            status_by_check.get("Quality report status") == "Needs Review: 1",
            str(status_by_check.get("Quality report status")),
        )
    authorize = at.button(key="authorize_fusion")
    check("Authorize Fusion button still exists", authorize is not None)
    check(
        "Authorize Fusion remains locked",
        authorize is not None and authorize.disabled,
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
    print("All quality UI tests passed.")


if __name__ == "__main__":
    main()
