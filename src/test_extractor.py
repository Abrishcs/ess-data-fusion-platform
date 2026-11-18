"""
Focused tests for src/extractor.py.

All PDFs created by this test file are clearly labelled technical fixtures.
They are not ESS data and contain synthetic values only.

Run from the project root:
    python src/test_extractor.py

Outputs are written to a temporary directory and removed afterwards.  The
real data/processed directory and the real PDFs under data/raw are untouched.
"""
import csv
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile

from fpdf import FPDF
from PIL import Image, ImageDraw

_SRC_DIR = pathlib.Path(__file__).parent.resolve()
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import extractor

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
_results = []

_ORIGINAL_ROOT = extractor._PROCESSED_ROOT
_TEMP_ROOT = pathlib.Path(tempfile.mkdtemp(prefix="ess_extractor_test_"))
_FIXTURE_ROOT = _TEMP_ROOT / "fixtures"
_FIXTURE_ROOT.mkdir(parents=True, exist_ok=True)
extractor._PROCESSED_ROOT = _TEMP_ROOT / "processed"


def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    _results.append((label, condition))


def cleanup():
    shutil.rmtree(_TEMP_ROOT, ignore_errors=True)


def _new_pdf():
    pdf = FPDF(unit="mm", format="A4")
    pdf.set_auto_page_break(True, margin=15)
    return pdf


def _draw_table(pdf, headers, rows, x=15, y=45, row_height=8):
    widths = [55, 35, 35]
    pdf.set_font("helvetica", "", 9)
    for row_index, row in enumerate([headers] + rows):
        cell_x = x
        for column_index, value in enumerate(row):
            pdf.set_xy(cell_x, y + row_index * row_height)
            pdf.cell(
                widths[column_index],
                row_height,
                value,
                border=1,
                align="L",
            )
            cell_x += widths[column_index]


def make_table_pdf(path):
    """Two-page technical fixture with a real drawn table on each page."""
    pdf = _new_pdf()
    pdf.add_page()
    pdf.set_font("helvetica", "B", 12)
    pdf.cell(
        0,
        8,
        "TECHNICAL TEST FIXTURE - NOT ESS DATA",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    headers = ["Item", "Value A", "Value B"]
    rows = [["TECH-A", "1", "2"], ["TECH-B", "", "4"]]
    _draw_table(pdf, headers, rows, y=35)

    pdf.add_page()
    _draw_table(pdf, headers, [["TECH-C", "5", "6"]], y=25)
    pdf.output(str(path))


def make_text_pdf(path):
    """Digital PDF text with no table lines."""
    pdf = _new_pdf()
    pdf.add_page()
    pdf.set_font("helvetica", "B", 12)
    pdf.cell(
        0,
        10,
        "TECHNICAL TEST FIXTURE - NOT ESS DATA",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("helvetica", "", 10)
    pdf.multi_cell(
        0,
        6,
        "This synthetic document exists only to test page-by-page text "
        "extraction. It contains no ESS statistics, no real observations, "
        "and no table borders. The extractor must report text and zero "
        "tables without inventing a table.",
    )
    pdf.output(str(path))


def make_empty_pdf(path):
    """Valid PDF with one blank page."""
    pdf = _new_pdf()
    pdf.add_page()
    pdf.output(str(path))


def make_image_only_pdf(path, image_path):
    """Valid PDF containing an image and no text layer."""
    image = Image.new("RGB", (320, 140), "white")
    draw = ImageDraw.Draw(image)
    draw.text(
        (12, 55),
        "TECHNICAL IMAGE FIXTURE - NO TEXT LAYER",
        fill="black",
    )
    image.save(image_path)
    pdf = _new_pdf()
    pdf.add_page()
    pdf.image(str(image_path), x=20, y=20, w=160)
    pdf.output(str(path))


def make_doc(path, doc_id, name=None):
    data = path.read_bytes() if path.is_file() else b""
    checksum = hashlib.sha256(data).hexdigest() if data else "0" * 64
    return {
        "id": doc_id,
        "dataset": "TEST",
        "name": name or path.name,
        "checksum": checksum,
        "disk_path": str(path.resolve()) if path.exists() else str(path),
        "size": len(data),
        "method": "Technical test fixture",
        "year": 2024,
        "sub": "01",
        "source_url": "",
        "retrieved_at": "",
        "status": "registered",
    }


def _read_csv(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def run_tests():
    # --- T0: valid digital PDF with tables -----------------------------
    print("T0: Extract text and tables from a digital technical fixture")
    table_pdf = _FIXTURE_ROOT / "technical_table_fixture.pdf"
    make_table_pdf(table_pdf)
    before_hash = hashlib.sha256(table_pdf.read_bytes()).hexdigest()
    table_doc = make_doc(table_pdf, "technical_table_fixture")
    result = extractor.extract_document(table_doc)

    check(
        "extraction status is completed or completed_with_warnings",
        result.get("status") in ("completed", "completed_with_warnings"),
        str(result.get("status")),
    )
    check("PDF opened", result.get("pdf", {}).get("opened") is True)
    check("two pages processed", result.get("summary", {}).get("pages_processed") == 2)
    check("both pages have text", result.get("summary", {}).get("pages_with_text") == 2)
    check(
        "at least two tables detected",
        result.get("summary", {}).get("table_count", 0) >= 2,
        str(result.get("summary", {}).get("table_count")),
    )
    check(
        "extractable text detected",
        result.get("summary", {}).get("has_extractable_text") is True,
    )
    check("not classified as scanned", result.get("summary", {}).get("likely_scanned") is False)

    tables = result.get("tables", [])
    first_table = next((t for t in tables if t.get("page_number") == 1), None)
    second_table = next((t for t in tables if t.get("page_number") == 2), None)
    check("page 1 table metadata exists", first_table is not None)
    check("page 2 table metadata exists", second_table is not None)
    if first_table:
        check(
            "original headers preserved",
            first_table.get("header_original") == ["Item", "Value A", "Value B"],
            str(first_table.get("header_original")),
        )
        check("table CSV exists", pathlib.Path(first_table.get("csv_path", "")).is_file())
        rows, error = extractor.read_table_rows(first_table.get("csv_path", ""))
        check("table CSV reads without error", error is None, str(error))
        check(
            "original header row is the CSV's first row",
            bool(rows) and rows[0] == ["Item", "Value A", "Value B"],
            str(rows[:1]),
        )
        check(
            "extracted values preserved",
            rows[1:3]
            == [
                ["TECH-A", "1", "2"],
                ["TECH-B", "", "4"],
            ],
            str(rows[1:3]),
        )
        check(
            "empty cell preserved rather than invented",
            any(row == ["TECH-B", "", "4"] for row in rows),
        )
        check(
            "original row lengths recorded",
            first_table.get("row_lengths") == [3, 3, 3],
            str(first_table.get("row_lengths")),
        )
        check("page number recorded", first_table.get("page_number") == 1)
        check("table number recorded", first_table.get("table_number") == 1)
        check(
            "global table number recorded",
            first_table.get("global_table_number") >= 1,
        )
        check(
            "CSV path is under the processed output directory",
            str(result.get("outputs", {}).get("output_dir", ""))
            in str(first_table.get("csv_path", "")),
        )
    if second_table:
        check(
            "same header on the next page is marked as a possible continuation",
            second_table.get("potential_continuation") is True,
        )

    outputs = result.get("outputs", {})
    for key in ("metadata_json", "text_json", "summary_txt", "table_index_csv"):
        check(
            key + " exists",
            bool(outputs.get(key)) and pathlib.Path(outputs[key]).is_file(),
            str(outputs.get(key)),
        )
    with open(outputs.get("summary_txt", ""), "r", encoding="utf-8") as handle:
        summary_text = handle.read()
    check("summary states OCR was not performed", "OCR was not performed" in summary_text)
    check(
        "text output records the fixture label",
        any(
            "TECHNICAL TEST FIXTURE" in page.get("text", "")
            for page in extractor.load_text_pages("technical_table_fixture")[0]
        ),
    )
    check(
        "metadata document id preserved",
        result.get("document", {}).get("id") == "technical_table_fixture",
    )
    check(
        "metadata original filename preserved",
        result.get("document", {}).get("filename") == table_pdf.name,
    )
    check(
        "source PDF was not modified",
        hashlib.sha256(table_pdf.read_bytes()).hexdigest() == before_hash,
    )

    table_index = _read_csv(outputs.get("table_index_csv", ""))
    check("table index has a header", bool(table_index))
    check(
        "table index records original headers",
        bool(table_index)
        and "header_original" in table_index[0]
        and any("Item" in ",".join(row) for row in table_index[1:]),
    )
    metadata, metadata_error = extractor.load_extraction(
        "technical_table_fixture"
    )
    check("saved metadata reloads", metadata is not None and metadata_error is None)
    check("saved status matches", metadata.get("status") == result.get("status"))

    # --- T1: text but no tables ---------------------------------------
    print("\nT1: Text-only PDF with no table structure")
    text_pdf = _FIXTURE_ROOT / "technical_text_only.pdf"
    make_text_pdf(text_pdf)
    text_result = extractor.extract_document(
        make_doc(text_pdf, "technical_text_only")
    )
    check("text-only extraction completes", text_result.get("status") == "completed", str(text_result.get("status")))
    check("text-only PDF has text", text_result.get("summary", {}).get("has_extractable_text") is True)
    check("text-only PDF reports zero tables", text_result.get("summary", {}).get("table_count") == 0)
    check("text-only PDF has no errors", text_result.get("errors") == [])
    check(
        "text-only PDF does not invent a table warning",
        text_result.get("warnings") == [],
        str(text_result.get("warnings")),
    )
    text_pages, text_error = extractor.load_text_pages("technical_text_only")
    check("text pages reload without error", text_error is None, str(text_error))
    check(
        "extracted text contains the fixture label",
        any("TECHNICAL TEST FIXTURE" in page.get("text", "") for page in text_pages),
    )

    # --- T2: blank page -----------------------------------------------
    print("\nT2: Valid PDF with an empty page")
    empty_pdf = _FIXTURE_ROOT / "technical_empty.pdf"
    make_empty_pdf(empty_pdf)
    empty_result = extractor.extract_document(
        make_doc(empty_pdf, "technical_empty")
    )
    check(
        "empty-page extraction completes with warnings",
        empty_result.get("status") == "completed_with_warnings",
        str(empty_result.get("status")),
    )
    check(
        "empty page detected",
        empty_result.get("summary", {}).get("empty_pages") == [1],
        str(empty_result.get("summary", {}).get("empty_pages")),
    )
    check(
        "empty PDF has no extractable text",
        empty_result.get("summary", {}).get("has_extractable_text") is False,
    )
    check(
        "blank page is not falsely labelled scanned",
        empty_result.get("summary", {}).get("likely_scanned") is False,
    )
    check(
        "empty-page warning is reported",
        any("appears empty" in warning for warning in empty_result.get("warnings", [])),
    )

    # --- T3: image-only / scanned-like page ---------------------------
    print("\nT3: Image-only technical fixture")
    image_pdf = _FIXTURE_ROOT / "technical_image_only.pdf"
    image_path = _FIXTURE_ROOT / "technical_image.png"
    make_image_only_pdf(image_pdf, image_path)
    image_result = extractor.extract_document(
        make_doc(image_pdf, "technical_image_only")
    )
    check(
        "image-only extraction completes with warnings",
        image_result.get("status") == "completed_with_warnings",
        str(image_result.get("status")),
    )
    check(
        "image-only page detected",
        image_result.get("summary", {}).get("image_only_pages") == [1],
        str(image_result.get("summary", {}).get("image_only_pages")),
    )
    check(
        "image-only PDF is likely scanned",
        image_result.get("summary", {}).get("likely_scanned") is True,
    )
    check(
        "OCR limitation is reported",
        any(
            "OCR is not implemented" in warning
            for warning in image_result.get("warnings", [])
        ),
    )
    check("image-only PDF has no fabricated text", image_result.get("summary", {}).get("pages_with_text") == 0)

    # --- T4: invalid PDF ----------------------------------------------
    print("\nT4: Invalid PDF")
    invalid_pdf = _FIXTURE_ROOT / "technical_invalid.pdf"
    invalid_pdf.write_bytes(b"this is not a PDF")
    invalid_result = extractor.extract_document(
        make_doc(invalid_pdf, "technical_invalid")
    )
    check("invalid PDF fails cleanly", invalid_result.get("status") == "failed", str(invalid_result.get("status")))
    check("invalid PDF did not open", invalid_result.get("pdf", {}).get("opened") is False)
    check("invalid PDF error is reported", bool(invalid_result.get("errors")))
    check(
        "failure metadata is persisted",
        bool(invalid_result.get("outputs", {}).get("metadata_json"))
        and pathlib.Path(
            invalid_result.get("outputs", {}).get("metadata_json", "")
        ).is_file(),
    )

    # --- T5: missing path ---------------------------------------------
    print("\nT5: Missing PDF path")
    missing_path = _FIXTURE_ROOT / "does_not_exist.pdf"
    missing_result = extractor.extract_document(
        make_doc(missing_path, "technical_missing")
    )
    check("missing path fails cleanly", missing_result.get("status") == "failed", str(missing_result.get("status")))
    check(
        "missing path error is specific",
        any("does not exist" in error for error in missing_result.get("errors", [])),
        str(missing_result.get("errors")),
    )
    check("missing path has no pages", missing_result.get("summary", {}).get("pages_processed") == 0)

    # --- T6: missing document id --------------------------------------
    print("\nT6: Missing document id")
    no_id_result = extractor.extract_document(
        {"disk_path": str(table_pdf), "name": "no_id.pdf"}
    )
    check("missing document id fails cleanly", no_id_result.get("status") == "failed")
    check(
        "missing document id error is reported",
        any("Document ID" in error for error in no_id_result.get("errors", [])),
    )

    # --- T7: output reader failure ------------------------------------
    print("\nT7: Missing table CSV reader")
    rows, error = extractor.read_table_rows(
        str(_TEMP_ROOT / "missing_table.csv")
    )
    check("missing table CSV returns an error", rows == [] and error is not None)

    # --- T8: re-extraction replaces output safely ---------------------
    print("\nT8: Re-run extraction")
    rerun = extractor.extract_document(table_doc)
    check("re-run completes", rerun.get("status") in ("completed", "completed_with_warnings"))
    temp_outputs = list(
        extractor.processed_root().glob(".technical_table_fixture.tmp-*")
    )
    check("re-run leaves no temporary output directory", temp_outputs == [], str(temp_outputs))
    check(
        "re-run output directory still exists",
        pathlib.Path(rerun.get("outputs", {}).get("output_dir", "")).is_dir(),
    )


def main():
    print("\n=== extractor.py test suite ===\n")
    try:
        run_tests()
    finally:
        cleanup()
        extractor._PROCESSED_ROOT = _ORIGINAL_ROOT

    total = len(_results)
    passed = sum(1 for _, ok in _results if ok)
    print(f"\n=== Results: {passed}/{total} passed ===")
    failed = [name for name, ok in _results if not ok]
    if failed:
        print("FAILED:")
        for name in failed:
            print("  - " + name)
        sys.exit(1)
    print("All extractor tests passed.")


if __name__ == "__main__":
    main()
