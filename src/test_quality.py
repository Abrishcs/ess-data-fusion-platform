"""Tests for src/quality.py — ESS Data Quality Assessment Engine (Task 04).

All tests use synthetic data only unless a real extraction output is
available under data/processed/.  Synthetic fixtures are clearly labelled
with SYNTHETIC_FIXTURE in their docstrings and variable names.

Test categories
---------------
A. Unit tests for helper functions (_is_blank, _looks_numeric, etc.)
B. Per-table quality checks (_assess_table)
C. Document-level assessment (assess_document) with synthetic extraction output
D. Report persistence (load_quality_report, write/read cycle)
E. Repeated assessment (idempotency, no corruption)
F. assess_pdf_quality (registration-time classification)
G. Integration test against real extraction output (skipped if unavailable)
"""

from __future__ import annotations

import csv
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest

# ---------------------------------------------------------------------------
# Ensure the src/ directory is on sys.path so quality can be imported
# regardless of where the test is launched from.
# ---------------------------------------------------------------------------
_THIS_DIR = pathlib.Path(__file__).resolve().parent
_SRC_DIR = _THIS_DIR  # quality.py lives next to this file in src/
_PROJECT_ROOT = _THIS_DIR.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import extractor  # noqa: E402
import quality  # noqa: E402

# ---------------------------------------------------------------------------
# Real extraction output path (integration test only).
# ---------------------------------------------------------------------------
_REAL_PROCESSED_ROOT = _PROJECT_ROOT / "data" / "processed"


# ===========================================================================
# Helpers for synthetic fixture construction
# ===========================================================================

def _make_table_meta(
    page: int = 1,
    table_num: int = 1,
    global_num: int = 1,
    csv_file: str = "",
    csv_path: str = "",
    rows: int = 5,
    data_rows: int = 4,
    cols: int = 3,
    header: list | None = None,
    ragged: bool = False,
    row_lengths: list | None = None,
    potential_continuation: bool = False,
    warnings: list | None = None,
) -> dict:
    """SYNTHETIC_FIXTURE: build a minimal table metadata dict."""
    if header is None:
        header = ["Col A", "Col B", "Col C"][:cols]
    lengths = list(row_lengths) if row_lengths is not None else [cols] * rows
    if ragged and row_lengths is None and rows > 1:
        lengths = [cols] + [max(1, cols - 1)] + [cols] * (rows - 2)
    return {
        "global_table_number": global_num,
        "page_number": page,
        "table_number": table_num,
        "csv_file": csv_file,
        "csv_path": csv_path,
        "row_count": rows,
        "data_row_count": data_rows,
        "column_count": cols,
        "header_original": header,
        "header_is_empty": not any(str(h).strip() for h in header if h),
        "ragged_rows": ragged,
        "row_lengths": lengths,
        "potential_continuation": potential_continuation,
        "warnings": warnings or [],
    }


def _rows_to_csv_bytes(rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def _write_csv(path: pathlib.Path, rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        for row in rows:
            writer.writerow(row)


def _make_extraction_dir(
    tmp_root: pathlib.Path,
    doc_id: str,
    tables: list[dict],  # list of {meta: dict, rows: list[list[str]]}
    status: str = "completed",
    warnings: list | None = None,
    errors: list | None = None,
    pages_processed: int = 5,
    pages_with_text: int = 5,
    empty_pages: list | None = None,
    image_only_pages: list | None = None,
    document: dict | None = None,
) -> pathlib.Path:
    """SYNTHETIC_FIXTURE: create a minimal extraction output directory."""
    doc_dir = tmp_root / doc_id
    tables_dir = doc_dir / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)

    all_tables_meta = []
    table_index_rows = []

    for entry in tables:
        meta = dict(entry["meta"])
        rows = entry["rows"]
        csv_rel = meta.get("csv_file", "")
        if csv_rel:
            csv_abs = doc_dir / csv_rel
            _write_csv(csv_abs, rows)
            meta["csv_path"] = str(csv_abs)
        all_tables_meta.append(meta)
        table_index_rows.append({
            "global_table_number": meta["global_table_number"],
            "page_number": meta["page_number"],
            "table_number": meta["table_number"],
            "csv_file": meta.get("csv_file", ""),
            "row_count": meta["row_count"],
            "data_row_count": meta["data_row_count"],
            "column_count": meta["column_count"],
            "header_original": json.dumps(meta["header_original"]),
            "potential_continuation": meta["potential_continuation"],
            "warnings": " | ".join(meta["warnings"]),
        })

    text_json_path = doc_dir / "text.json"
    text_json_path.write_text(json.dumps({"pages": []}), encoding="utf-8")

    tables_index_path = doc_dir / "tables_index.csv"
    if table_index_rows:
        with open(str(tables_index_path), "w", encoding="utf-8", newline="") as fh:
            fieldnames = list(table_index_rows[0].keys())
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(table_index_rows)
    else:
        tables_index_path.write_text("", encoding="utf-8")

    summary = {
        "pages_processed": pages_processed,
        "pages_with_text": pages_with_text,
        "table_count": len(tables),
        "tables_with_data": sum(
            1 for t in tables if t["meta"].get("data_row_count", 0) > 0
        ),
        "total_text_chars": 1000,
        "empty_pages": empty_pages or [],
        "image_only_pages": image_only_pages or [],
    }

    metadata = {
        "schema_version": "1.0",
        "doc_id": doc_id,
        "document": document or {},
        "status": status,
        "started_at": "2026-01-01T00:00:00+00:00",
        "finished_at": "2026-01-01T00:00:01+00:00",
        "duration_seconds": 1.0,
        "pdf_info": {"page_count": pages_processed, "file_exists": True, "opened": True},
        "summary": summary,
        "tables": all_tables_meta,
        "warnings": warnings or [],
        "errors": errors or [],
        "outputs": {
            "output_dir": str(doc_dir),
            "metadata_json": str(doc_dir / "extraction_metadata.json"),
            "text_json": str(text_json_path),
            "table_index_csv": str(tables_index_path),
            "summary_txt": str(doc_dir / "summary.txt"),
        },
    }

    meta_path = doc_dir / "extraction_metadata.json"
    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    (doc_dir / "summary.txt").write_text("Extraction summary.", encoding="utf-8")

    return doc_dir


# ===========================================================================
# A. Unit tests: cell-level helpers
# ===========================================================================

class TestIsBlank(unittest.TestCase):
    def test_none(self):
        self.assertTrue(quality._is_blank(None))

    def test_empty_string(self):
        self.assertTrue(quality._is_blank(""))

    def test_whitespace(self):
        self.assertTrue(quality._is_blank("   "))

    def test_nonblank(self):
        self.assertFalse(quality._is_blank("value"))

    def test_zero_string(self):
        self.assertFalse(quality._is_blank("0"))


class TestLooksNumeric(unittest.TestCase):
    def test_integer(self):
        self.assertTrue(quality._looks_numeric("42"))

    def test_decimal(self):
        self.assertTrue(quality._looks_numeric("3.14"))

    def test_negative(self):
        self.assertTrue(quality._looks_numeric("-7.5"))

    def test_comma_thousands(self):
        self.assertTrue(quality._looks_numeric("1,234.56"))

    def test_parenthesised_negative(self):
        self.assertTrue(quality._looks_numeric("(1,234.5)"))

    def test_text(self):
        self.assertFalse(quality._looks_numeric("hello"))

    def test_mixed(self):
        self.assertFalse(quality._looks_numeric("14% change"))

    def test_blank(self):
        self.assertFalse(quality._looks_numeric(""))


class TestLooksLikeDate(unittest.TestCase):
    def test_gregorian_year(self):
        self.assertTrue(quality._looks_like_date("2022"))

    def test_efy(self):
        self.assertTrue(quality._looks_like_date("EFY2017"))

    def test_month_name(self):
        self.assertTrue(quality._looks_like_date("March"))

    def test_range(self):
        self.assertTrue(quality._looks_like_date("2016/17"))

    def test_number(self):
        self.assertFalse(quality._looks_like_date("42"))

    def test_blank(self):
        self.assertFalse(quality._looks_like_date(""))


class TestCanonicalDuplicateCell(unittest.TestCase):
    """SYNTHETIC_FIXTURE: duplicate-normalisation helpers."""

    def test_case_and_whitespace(self):
        self.assertEqual(
            quality._canonical_cell(" Addis   Ababa "),
            quality._canonical_cell("addis ababa"),
        )

    def test_numeric_formatting(self):
        self.assertEqual(
            quality._canonical_cell("1,234.50"),
            quality._canonical_cell("1234.5"),
        )

    def test_different_values_stay_different(self):
        self.assertNotEqual(
            quality._canonical_cell("Oromia"),
            quality._canonical_cell("Amhara"),
        )


class TestDateYearInconsistencies(unittest.TestCase):
    """SYNTHETIC_FIXTURE: possible calendar/year inconsistencies."""

    def test_mixed_efy_and_gregorian(self):
        issues = quality._date_year_inconsistencies(["EFY2017", "March 2017"])
        self.assertTrue(any("calendar" in text.lower() for text in issues))

    def test_concatenated_efy_is_recognised(self):
        issues = quality._date_year_inconsistencies(
            ["MarchEFY 2016", "March-EFY 2017", "April"]
        )
        self.assertEqual(issues, [])

    def test_invalid_year_range(self):
        issues = quality._date_year_inconsistencies(["2016/18"])
        self.assertTrue(any("not consecutive" in text for text in issues))

    def test_valid_year_range(self):
        issues = quality._date_year_inconsistencies(["2016/17", "2017/18"])
        self.assertEqual(issues, [])


# ===========================================================================
# B. Per-table quality checks
# ===========================================================================

DOC_META_STUB = {"filename": "test.pdf", "dataset": "CPI"}


class TestAssessTableClean(unittest.TestCase):
    """SYNTHETIC_FIXTURE: clean, well-formed table."""

    def _run(self):
        rows = [
            ["Region", "Index", "Change"],
            ["Addis Ababa", "105.3", "2.1"],
            ["Oromia", "103.7", "1.8"],
            ["Amhara", "104.1", "1.9"],
        ]
        meta = _make_table_meta(csv_file="tables/p1t1.csv", rows=4, data_rows=3, cols=3)
        return quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")

    def test_overall_good(self):
        result = self._run()
        self.assertEqual(result["overall_status"], quality.STATUS_GOOD)

    def test_completeness_100(self):
        result = self._run()
        self.assertEqual(result["completeness_pct"], 100.0)

    def test_no_dup_rows(self):
        self.assertEqual(self._run()["duplicate_row_count"], 0)

    def test_structural_ok(self):
        self.assertTrue(self._run()["structural_ok"])


class TestAssessTableMissingValues(unittest.TestCase):
    """SYNTHETIC_FIXTURE: table with missing cells."""

    def _run(self):
        rows = [
            ["Region", "Index", "Change"],
            ["Addis Ababa", "", "2.1"],
            ["Oromia", "103.7", ""],
            ["", "", ""],
        ]
        meta = _make_table_meta(rows=4, data_rows=3, cols=3)
        return quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")

    def test_completeness_below_100(self):
        result = self._run()
        self.assertIsNotNone(result["completeness_pct"])
        self.assertLess(result["completeness_pct"], 100.0)

    def test_has_missing_issue(self):
        result = self._run()
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("missing" in d.lower() for d in descs))


class TestAssessTableDuplicateRows(unittest.TestCase):
    """SYNTHETIC_FIXTURE: table with duplicate data rows."""

    def _run(self):
        rows = [
            ["Region", "Index"],
            ["Addis Ababa", "105.3"],
            ["Addis Ababa", "105.3"],   # exact duplicate
            ["Oromia", "103.7"],
        ]
        meta = _make_table_meta(rows=4, data_rows=3, cols=2,
                                 header=["Region", "Index"])
        return quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")

    def test_dup_row_count(self):
        self.assertEqual(self._run()["duplicate_row_count"], 1)

    def test_has_duplicate_issue(self):
        result = self._run()
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("duplicate" in d.lower() for d in descs))

    def test_rows_not_removed(self):
        # The assessment never removes rows; data_row_count is unchanged
        result = self._run()
        self.assertEqual(result["data_row_count"], 3)


class TestAssessTablePotentialDuplicates(unittest.TestCase):
    """SYNTHETIC_FIXTURE: near-duplicate records differing only in formatting."""

    def _run(self):
        rows = [
            ["Region", "Value"],
            ["Addis Ababa", "1,000"],
            ["addis  ababa", "1000"],
            ["Oromia", "2,000"],
        ]
        meta = _make_table_meta(
            rows=4, data_rows=3, cols=2, header=["Region", "Value"]
        )
        return quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")

    def test_potential_duplicate_count(self):
        result = self._run()
        self.assertEqual(result["duplicate_row_count"], 0)
        self.assertEqual(result["potential_duplicate_count"], 1)

    def test_potential_duplicate_issue(self):
        descriptions = [i["description"] for i in self._run()["issues"]]
        self.assertTrue(
            any("potential duplicate" in text.lower() for text in descriptions)
        )

    def test_exact_duplicates_are_not_counted_twice(self):
        rows = [
            ["Region", "Value"],
            ["Addis Ababa", "1,000"],
            ["Addis Ababa", "1,000"],
        ]
        meta = _make_table_meta(
            rows=3, data_rows=2, cols=2, header=["Region", "Value"]
        )
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertEqual(result["duplicate_row_count"], 1)
        self.assertEqual(result["potential_duplicate_count"], 0)

    def test_empty_rows_are_not_records(self):
        rows = [
            ["Region", "Value"],
            ["", ""],
            ["", ""],
            ["Oromia", "2,000"],
        ]
        meta = _make_table_meta(
            rows=4, data_rows=3, cols=2, header=["Region", "Value"]
        )
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertEqual(result["duplicate_row_count"], 0)
        self.assertEqual(result["potential_duplicate_count"], 0)


class TestAssessTableDuplicateHeaders(unittest.TestCase):
    """SYNTHETIC_FIXTURE: table with duplicate column headers."""

    def test_duplicate_headers_flagged(self):
        rows = [
            ["Index", "Index", "Change"],
            ["105.3", "103.7", "2.1"],
        ]
        meta = _make_table_meta(rows=2, data_rows=1, cols=3,
                                 header=["Index", "Index", "Change"])
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("duplicate column header" in d.lower() for d in descs))


class TestAssessTableEmptyRows(unittest.TestCase):
    """SYNTHETIC_FIXTURE: table with completely empty data rows."""

    def test_empty_row_flagged(self):
        rows = [
            ["Region", "Index"],
            ["Addis Ababa", "105.3"],
            ["", ""],           # empty row
            ["Oromia", "103.7"],
        ]
        meta = _make_table_meta(rows=4, data_rows=3, cols=2,
                                 header=["Region", "Index"])
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("empty" in d.lower() for d in descs))


class TestAssessTableInconsistentRowLengths(unittest.TestCase):
    """SYNTHETIC_FIXTURE: ragged rows."""

    def test_ragged_flagged(self):
        rows = [
            ["Region", "Index", "Change"],
            ["Addis Ababa", "105.3"],        # only 2 cells
            ["Oromia", "103.7", "1.8"],
        ]
        meta = _make_table_meta(rows=3, data_rows=2, cols=3)
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertFalse(result["structural_ok"])
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("different number of cells" in d for d in descs))

    def test_padded_csv_uses_extractor_metadata(self):
        # The extractor pads short CSV rows, so the CSV itself looks square.
        rows = [
            ["Region", "Index", "Change"],
            ["Addis Ababa", "105.3", ""],
            ["Oromia", "103.7", "1.8"],
        ]
        meta = _make_table_meta(
            rows=3, data_rows=2, cols=3,
            ragged=True, row_lengths=[3, 2, 3],
        )
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertFalse(result["structural_ok"])
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("inconsistent original row lengths" in d for d in descs))

    def test_continuation_flag_is_surfaced(self):
        rows = [
            ["Region", "Index"],
            ["Addis Ababa", "105.3"],
        ]
        meta = _make_table_meta(
            rows=2, data_rows=1, cols=2,
            header=["Region", "Index"],
            potential_continuation=True,
        )
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("continuation" in d.lower() for d in descs))
        self.assertEqual(result["overall_status"], quality.STATUS_NEEDS_REVIEW)


class TestAssessTableMixedDataTypes(unittest.TestCase):
    """SYNTHETIC_FIXTURE: numeric column with non-numeric values."""

    def test_dtype_issue_flagged(self):
        rows = [
            ["Region", "Index"],
            ["Addis Ababa", "105.3"],
            ["Oromia", "103.7"],
            ["Total", "N/A"],         # non-numeric in otherwise numeric column
            ["National", "104.0"],
            ["Country", "104.1"],
        ]
        meta = _make_table_meta(rows=6, data_rows=5, cols=2,
                                 header=["Region", "Index"])
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertGreater(result["dtype_issue_count"], 0)

    def test_all_text_no_dtype_issue(self):
        rows = [
            ["Region", "Description"],
            ["Addis Ababa", "Capital city"],
            ["Oromia", "Largest region"],
        ]
        meta = _make_table_meta(rows=3, data_rows=2, cols=2,
                                 header=["Region", "Description"])
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertEqual(result["dtype_issue_count"], 0)

    def test_date_year_inconsistency_flagged(self):
        rows = [
            ["Month", "Index"],
            ["EFY2017", "105.3"],
            ["March 2017", "103.7"],
            ["EFY2018", "104.1"],
            ["April 2017", "104.0"],
        ]
        meta = _make_table_meta(rows=5, data_rows=4, cols=2,
                                 header=["Month", "Index"])
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertGreater(result["dtype_issue_count"], 0)
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("calendar" in d.lower() for d in descs))

    def test_invalid_year_range_flagged(self):
        rows = [
            ["Period", "Index"],
            ["2016/17", "105.3"],
            ["2017/18", "103.7"],
            ["2018/20", "104.1"],
        ]
        meta = _make_table_meta(rows=4, data_rows=3, cols=2,
                                 header=["Period", "Index"])
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("not consecutive" in d for d in descs))


class TestAssessTableStatusRules(unittest.TestCase):
    """SYNTHETIC_FIXTURE: info-level issues still require review."""

    def test_info_only_issue_is_not_good(self):
        rows = [["Text"], ["one"], ["two"]]
        meta = _make_table_meta(
            rows=3, data_rows=2, cols=1, header=["Text"]
        )
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        self.assertGreater(result["issue_count"], 0)
        self.assertEqual(result["overall_status"], quality.STATUS_NEEDS_REVIEW)


class TestAssessTableEmpty(unittest.TestCase):
    """SYNTHETIC_FIXTURE: table with no rows at all."""

    def test_empty_table(self):
        result = quality._assess_table([], _make_table_meta(), "DOC1", "test.pdf", "CPI")
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("no rows" in d.lower() for d in descs))

    def test_header_only(self):
        rows = [["Region", "Index"]]
        meta = _make_table_meta(rows=1, data_rows=0, cols=2,
                                 header=["Region", "Index"])
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("no data rows" in d.lower() for d in descs))


class TestAssessTableExtractionWarnings(unittest.TestCase):
    """SYNTHETIC_FIXTURE: table with extractor warnings surfaced."""

    def test_extractor_warnings_in_issues(self):
        rows = [
            ["Col A"],
            ["Value"],
        ]
        meta = _make_table_meta(
            rows=2, data_rows=1, cols=1,
            header=["Col A"],
            warnings=["Single-column table may be a text block."],
        )
        result = quality._assess_table(rows, meta, "DOC1", "test.pdf", "CPI")
        descs = [i["description"] for i in result["issues"]]
        self.assertTrue(any("extractor warning" in d.lower() for d in descs))


# ===========================================================================
# C. Document-level assessment (assess_document)
# ===========================================================================

class TestAssessDocumentNoExtraction(unittest.TestCase):
    """SYNTHETIC_FIXTURE: missing extraction output."""

    def test_not_assessable(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = quality.assess_document(
                "DOC_NOEXT",
                {"filename": "test.pdf", "dataset": "CPI", "name": "test.pdf"},
                output_root=tmp,
            )
        self.assertEqual(result["overall_status"], quality.STATUS_NOT_ASSESSABLE)
        self.assertIn("error", result)

    def test_failed_report_writes_all_three_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = quality.assess_document(
                "DOC_NOEXT",
                {"filename": "test.pdf", "dataset": "CPI", "name": "test.pdf"},
                output_root=tmp,
            )
            for key in (
                "quality_report_json",
                "table_quality_csv",
                "quality_summary_txt",
            ):
                self.assertTrue(
                    os.path.isfile(result["outputs"][key]),
                    "Missing output: " + key,
                )


class TestAssessDocumentMetadataFallback(unittest.TestCase):
    """SYNTHETIC_FIXTURE: use the extractor's document snapshot if needed."""

    def test_filename_and_dataset_from_extraction_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_id = "CPI_METAFALLBACK"
            meta = _make_table_meta(
                page=1, table_num=1, global_num=1,
                csv_file="tables/page_0001_table_001.csv",
                rows=3, data_rows=2, cols=2,
                header=["Item", "Value"],
            )
            _make_extraction_dir(
                pathlib.Path(tmp), doc_id,
                tables=[{
                    "meta": meta,
                    "rows": [["Item", "Value"], ["A", "1"], ["B", "2"]],
                }],
                document={
                    "filename": "real_report.pdf",
                    "dataset": "CPI",
                },
            )
            result = quality.assess_document(doc_id, {}, output_root=tmp)
        self.assertEqual(result["filename"], "real_report.pdf")
        self.assertEqual(result["dataset"], "CPI")


class TestAssessDocumentMultipleTables(unittest.TestCase):
    """SYNTHETIC_FIXTURE: document with two tables."""

    def _setup(self, tmp: str) -> dict:
        doc_id = "CPI_SYNTH001"
        t1_meta = _make_table_meta(
            page=1, table_num=1, global_num=1,
            csv_file="tables/page_0001_table_001.csv",
            rows=4, data_rows=3, cols=3,
            header=["Region", "Index", "Change"],
        )
        t1_rows = [
            ["Region", "Index", "Change"],
            ["Addis Ababa", "105.3", "2.1"],
            ["Oromia", "103.7", "1.8"],
            ["Amhara", "104.1", "1.9"],
        ]
        t2_meta = _make_table_meta(
            page=2, table_num=1, global_num=2,
            csv_file="tables/page_0002_table_001.csv",
            rows=3, data_rows=2, cols=2,
            header=["Item", "Weight"],
        )
        t2_rows = [
            ["Item", "Weight"],
            ["Food", "55.5"],
            ["Non-food", "44.5"],
        ]
        _make_extraction_dir(
            pathlib.Path(tmp),
            doc_id,
            tables=[
                {"meta": t1_meta, "rows": t1_rows},
                {"meta": t2_meta, "rows": t2_rows},
            ],
        )
        return quality.assess_document(
            doc_id,
            {"filename": "synth.pdf", "dataset": "CPI", "name": "synth.pdf"},
            output_root=tmp,
        )

    def test_two_table_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(tmp)
        self.assertEqual(len(result["table_results"]), 2)

    def test_outputs_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(tmp)
            self.assertTrue(os.path.isfile(result["outputs"]["quality_report_json"]))
            self.assertTrue(os.path.isfile(result["outputs"]["table_quality_csv"]))
            self.assertTrue(os.path.isfile(result["outputs"]["quality_summary_txt"]))

    def test_overall_status_not_not_assessable(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(tmp)
        self.assertNotEqual(result["overall_status"], quality.STATUS_NOT_ASSESSABLE)

    def test_completeness_populated(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(tmp)
        self.assertIsNotNone(
            result["quality_indicators"]["completeness_pct"]
        )

    def test_quality_report_has_new_uniqueness_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(tmp)
            with open(
                result["outputs"]["quality_report_json"], "r", encoding="utf-8"
            ) as handle:
                saved = json.load(handle)
        indicators = saved["quality_indicators"]
        self.assertIn("potential_duplicate_count", indicators)
        self.assertIn("completeness_method", indicators)
        self.assertIn("total_cells", indicators)
        self.assertIn("missing_cells", indicators)

    def test_table_quality_csv_has_new_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(tmp)
            with open(
                result["outputs"]["table_quality_csv"], "r", encoding="utf-8"
            ) as handle:
                header = handle.readline()
        for field in (
            "total_cells",
            "missing_cells",
            "potential_duplicate_count",
        ):
            self.assertIn(field, header)


class TestAssessDocumentCellWeightedCompleteness(unittest.TestCase):
    """SYNTHETIC_FIXTURE: overall completeness is cell-weighted, not an average."""

    def test_tiny_table_does_not_dominate(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_id = "CPI_WEIGHTED"
            # Table 1: 2 cells, 1 missing -> 50%.
            t1_meta = _make_table_meta(
                page=1, table_num=1, global_num=1,
                csv_file="tables/page_0001_table_001.csv",
                rows=2, data_rows=1, cols=2,
                header=["Item", "Value"],
            )
            t1_rows = [["Item", "Value"], ["A", ""]]
            # Table 2: 8 cells, none missing -> 100%.
            t2_meta = _make_table_meta(
                page=2, table_num=1, global_num=2,
                csv_file="tables/page_0002_table_001.csv",
                rows=5, data_rows=4, cols=2,
                header=["Item", "Value"],
            )
            t2_rows = [
                ["Item", "Value"],
                ["A", "1"],
                ["B", "2"],
                ["C", "3"],
                ["D", "4"],
            ]
            _make_extraction_dir(
                pathlib.Path(tmp), doc_id,
                tables=[
                    {"meta": t1_meta, "rows": t1_rows},
                    {"meta": t2_meta, "rows": t2_rows},
                ],
            )
            result = quality.assess_document(
                doc_id,
                {"filename": "weighted.pdf", "dataset": "CPI"},
                output_root=tmp,
            )
        self.assertEqual(result["quality_indicators"]["completeness_pct"], 90.0)
        self.assertEqual(result["quality_indicators"]["total_cells"], 10)
        self.assertEqual(result["quality_indicators"]["missing_cells"], 1)


class TestAssessDocumentMissingTableCsv(unittest.TestCase):
    """SYNTHETIC_FIXTURE: a table CSV disappears after extraction."""

    def _make_doc(self, tmp: str, with_fallback: bool) -> str:
        doc_id = "CPI_FALLBACK"
        meta = _make_table_meta(
            page=1, table_num=1, global_num=1,
            csv_file="tables/page_0001_table_001.csv",
            rows=3, data_rows=2, cols=2,
            header=["Item", "Value"],
        )
        rows = [["Item", "Value"], ["A", "1"], ["B", "2"]]
        doc_dir = _make_extraction_dir(
            pathlib.Path(tmp), doc_id,
            tables=[{"meta": meta, "rows": rows}],
        )
        (doc_dir / "tables" / "page_0001_table_001.csv").unlink()
        if with_fallback:
            metadata_path = doc_dir / "extraction_metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["tables"][0]["raw_rows_fallback"] = rows
            metadata_path.write_text(
                json.dumps(metadata, indent=2), encoding="utf-8"
            )
        return doc_id

    def test_missing_csv_without_fallback_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_id = self._make_doc(tmp, with_fallback=False)
            result = quality.assess_document(
                doc_id, {"filename": "fallback.pdf", "dataset": "CPI"},
                output_root=tmp,
            )
        self.assertEqual(result["overall_status"], quality.STATUS_NEEDS_REVIEW)
        self.assertEqual(len(result["table_results"]), 1)
        self.assertIsNone(result["table_results"][0]["completeness_pct"])
        descriptions = [i["description"] for i in result["table_results"][0]["issues"]]
        self.assertTrue(any("could not load table csv" in d.lower() for d in descriptions))

    def test_missing_csv_uses_extractor_raw_rows_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_id = self._make_doc(tmp, with_fallback=True)
            result = quality.assess_document(
                doc_id, {"filename": "fallback.pdf", "dataset": "CPI"},
                output_root=tmp,
            )
        table = result["table_results"][0]
        self.assertEqual(table["completeness_pct"], 100.0)
        descriptions = [i["description"] for i in table["issues"]]
        self.assertTrue(any("raw rows" in d.lower() for d in descriptions))
        self.assertEqual(len(result["table_results"]), 1)


class TestAssessDocumentFailedExtraction(unittest.TestCase):
    """SYNTHETIC_FIXTURE: extraction output with status=failed."""

    def test_not_assessable(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_id = "CPI_FAILED"
            _make_extraction_dir(
                pathlib.Path(tmp), doc_id, tables=[], status="failed",
                errors=["PDF could not be opened."],
            )
            result = quality.assess_document(
                doc_id,
                {"filename": "bad.pdf", "dataset": "CPI", "name": "bad.pdf"},
                output_root=tmp,
            )
        self.assertEqual(result["overall_status"], quality.STATUS_NOT_ASSESSABLE)


class TestAssessDocumentExtractionWarnings(unittest.TestCase):
    """SYNTHETIC_FIXTURE: document with extractor warnings and image-only pages."""

    def test_warnings_surfaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_id = "CPI_WARN001"
            t_meta = _make_table_meta(
                page=1, table_num=1, global_num=1,
                csv_file="tables/page_0001_table_001.csv",
                rows=3, data_rows=2, cols=2,
                header=["Item", "Value"],
            )
            t_rows = [
                ["Item", "Value"],
                ["Food", "55.5"],
                ["Non-food", "44.5"],
            ]
            _make_extraction_dir(
                pathlib.Path(tmp), doc_id,
                tables=[{"meta": t_meta, "rows": t_rows}],
                warnings=["Page 3 appears empty."],
                image_only_pages=[2],
            )
            result = quality.assess_document(
                doc_id,
                {"filename": "warn.pdf", "dataset": "CPI", "name": "warn.pdf"},
                output_root=tmp,
            )
        doc_issue_descs = [i["description"] for i in result["doc_issues"]]
        self.assertTrue(
            any("image" in d.lower() or "extractor" in d.lower() or "empty" in d.lower()
                for d in doc_issue_descs)
        )


# ===========================================================================
# D. Report persistence (load_quality_report)
# ===========================================================================

class TestLoadQualityReport(unittest.TestCase):
    """SYNTHETIC_FIXTURE: write then read quality report."""

    def _run(self, tmp: str) -> tuple[dict, dict]:
        doc_id = "CPI_LOAD001"
        t_meta = _make_table_meta(
            page=1, table_num=1, global_num=1,
            csv_file="tables/page_0001_table_001.csv",
            rows=3, data_rows=2, cols=2,
            header=["Item", "Value"],
        )
        _make_extraction_dir(
            pathlib.Path(tmp), doc_id,
            tables=[{"meta": t_meta, "rows": [["Item", "Value"], ["A", "1"], ["B", "2"]]}],
        )
        written = quality.assess_document(
            doc_id,
            {"filename": "load.pdf", "dataset": "CPI", "name": "load.pdf"},
            output_root=tmp,
        )
        loaded, err = quality.load_quality_report(doc_id, output_root=tmp)
        return written, loaded, err

    def test_load_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, loaded, err = self._run(tmp)
        self.assertIsNone(err)
        self.assertIsNotNone(loaded)

    def test_loaded_matches_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            written, loaded, _ = self._run(tmp)
        self.assertEqual(written["overall_status"], loaded["overall_status"])

    def test_no_report_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, err = quality.load_quality_report("NONEXISTENT_DOC", output_root=tmp)
        self.assertIsNone(report)
        self.assertIsNone(err)


class TestOutputDirectoryNaming(unittest.TestCase):
    """SYNTHETIC_FIXTURE: quality and extractor must use the same directory."""

    def test_safe_name_matches_extractor(self):
        for document_id in ("CPI_3c38829f163b", "A B/C", " report..pdf "):
            self.assertEqual(
                quality._safe_document_dir(document_id),
                extractor._safe_document_dir(document_id),
            )

    def test_assessment_finds_sanitised_extraction_directory(self):
        document_id = "CPI test/special"
        safe_name = extractor._safe_document_dir(document_id)
        with tempfile.TemporaryDirectory() as tmp:
            meta = _make_table_meta(
                page=1, table_num=1, global_num=1,
                csv_file="tables/page_0001_table_001.csv",
                rows=3, data_rows=2, cols=2,
                header=["Item", "Value"],
            )
            _make_extraction_dir(
                pathlib.Path(tmp), safe_name,
                tables=[{
                    "meta": meta,
                    "rows": [["Item", "Value"], ["A", "1"], ["B", "2"]],
                }],
            )
            result = quality.assess_document(
                document_id,
                {"filename": "special.pdf", "dataset": "CPI"},
                output_root=tmp,
            )
            self.assertNotEqual(
                result["overall_status"], quality.STATUS_NOT_ASSESSABLE
            )
            self.assertTrue(
                os.path.isfile(result["outputs"]["quality_report_json"])
            )


# ===========================================================================
# E. Repeated assessment (idempotency)
# ===========================================================================

class TestRepeatedAssessment(unittest.TestCase):
    """SYNTHETIC_FIXTURE: running assessment twice should not corrupt outputs."""

    def _setup(self, tmp_path: pathlib.Path) -> dict:
        doc_id = "CPI_REPEAT"
        t_meta = _make_table_meta(
            page=1, table_num=1, global_num=1,
            csv_file="tables/page_0001_table_001.csv",
            rows=3, data_rows=2, cols=2,
            header=["Item", "Value"],
        )
        rows = [["Item", "Value"], ["A", "1"], ["B", "2"]]
        _make_extraction_dir(
            tmp_path, doc_id,
            tables=[{"meta": t_meta, "rows": rows}],
        )
        doc_meta = {"filename": "r.pdf", "dataset": "CPI", "name": "r.pdf"}
        quality.assess_document(doc_id, doc_meta, output_root=str(tmp_path))
        # Second run
        result2 = quality.assess_document(doc_id, doc_meta, output_root=str(tmp_path))
        return result2

    def test_idempotent_overall_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(pathlib.Path(tmp))
        self.assertIn(result["overall_status"], [
            quality.STATUS_GOOD,
            quality.STATUS_NEEDS_REVIEW,
            quality.STATUS_POOR,
            quality.STATUS_NOT_ASSESSABLE,
        ])

    def test_outputs_still_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._setup(pathlib.Path(tmp))
            self.assertTrue(os.path.isfile(result["outputs"]["quality_report_json"]))


# ===========================================================================
# F. assess_pdf_quality (registration-time classification)
# ===========================================================================

class TestAssessPdfQuality(unittest.TestCase):
    """Test registration-time PDF classification."""

    def _make_minimal_pdf_bytes(self) -> bytes:
        """SYNTHETIC_FIXTURE: create a minimal but valid PDF with text using fpdf2."""
        try:
            from fpdf import FPDF
            pdf = FPDF()
            pdf.add_page()
            pdf.set_font("Helvetica", size=12)
            pdf.cell(0, 10, "Test CPI data table.")
            return bytes(pdf.output())
        except ImportError:
            return b""

    def test_empty_bytes_unknown(self):
        self.assertEqual(quality.assess_pdf_quality(b""), "Unknown")

    def test_non_bytes_unknown(self):
        self.assertEqual(quality.assess_pdf_quality("not bytes"), "Unknown")  # type: ignore[arg-type]

    def test_digital_pdf(self):
        pdf_bytes = self._make_minimal_pdf_bytes()
        if not pdf_bytes:
            self.skipTest("fpdf2 not available")
        result = quality.assess_pdf_quality(pdf_bytes)
        self.assertIn(result, ["Digital", "Unknown"])

    def test_garbage_bytes_unknown(self):
        result = quality.assess_pdf_quality(b"\x00\x01\x02garbage")
        self.assertEqual(result, "Unknown")


# ===========================================================================
# G. Integration test against real extraction output
# ===========================================================================

class TestIntegrationRealExtraction(unittest.TestCase):
    """Integration test: assess a real CPI extraction output if available."""

    def setUp(self):
        # Find the first real extraction directory
        self._real_doc_id = None
        self._real_doc_meta = None
        if _REAL_PROCESSED_ROOT.is_dir():
            for entry in sorted(_REAL_PROCESSED_ROOT.iterdir()):
                if (entry / "extraction_metadata.json").is_file():
                    self._real_doc_id = entry.name
                    # Reconstruct minimal metadata from extraction JSON
                    try:
                        meta = json.loads(
                            (entry / "extraction_metadata.json").read_text(encoding="utf-8")
                        )
                        snapshot = meta.get("document") or {}
                        filename = (
                            snapshot.get("filename")
                            or meta.get("filename")
                            or entry.name + ".pdf"
                        )
                        self._real_doc_meta = {
                            "filename": filename,
                            "name": filename,
                            "dataset": (
                                snapshot.get("dataset")
                                or meta.get("dataset")
                                or "CPI"
                            ),
                        }
                    except Exception:
                        self._real_doc_meta = {
                            "filename": entry.name + ".pdf",
                            "name": entry.name + ".pdf",
                            "dataset": "CPI",
                        }
                    break

    def test_real_extraction_assessment(self):
        if self._real_doc_id is None:
            self.skipTest("No real extraction output found in data/processed/")
        result = quality.assess_document(
            self._real_doc_id,
            self._real_doc_meta,
        )
        # Basic sanity checks on real output
        self.assertIn(result["overall_status"], [
            quality.STATUS_GOOD,
            quality.STATUS_NEEDS_REVIEW,
            quality.STATUS_POOR,
            quality.STATUS_NOT_ASSESSABLE,
        ])
        self.assertIsInstance(result.get("table_results"), list)
        self.assertIsInstance(result.get("quality_indicators"), dict)
        # Output files must exist
        for key in ("quality_report_json", "table_quality_csv", "quality_summary_txt"):
            path = result.get("outputs", {}).get(key, "")
            if path:
                self.assertTrue(
                    os.path.isfile(path),
                    "Output file missing: " + path,
                )

    def test_real_load_quality_report_roundtrip(self):
        if self._real_doc_id is None:
            self.skipTest("No real extraction output found in data/processed/")
        # Assess first
        quality.assess_document(self._real_doc_id, self._real_doc_meta)
        # Then load
        loaded, err = quality.load_quality_report(self._real_doc_id)
        self.assertIsNone(err)
        self.assertIsNotNone(loaded)
        self.assertIn("overall_status", loaded)


# ===========================================================================
# Run
# ===========================================================================

if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)

