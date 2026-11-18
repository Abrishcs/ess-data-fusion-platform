"""ESS Data Fusion — Data Quality Assessment Engine (Task 04).

Evaluates the extracted tables produced by src/extractor.py and writes a
quality report under::

    data/processed/{document_id}/quality/
        quality_report.json
        table_quality.csv
        quality_summary.txt

Design principles
-----------------
* Read-only with respect to extraction outputs.  Nothing here modifies the
  original PDF, the extraction CSVs or the extraction metadata.
* Transparent statuses — Good / Needs Review / Poor / Not Assessable — with
  no hidden statistical weights.
* Every issue carries full source traceability (doc_id, filename, dataset,
  page number, table number, column name / row reference, description,
  severity).
* AgSS and CPI schemas are kept separate; no cross-dataset assumptions are made.
* Warnings from the extractor are surfaced verbatim, not re-interpreted.
* No automatic correction is applied to the extracted data.
* Extractor metadata (ragged rows, continuation flags, fallback rows) is used
  rather than re-guessed from the padded CSV files.

Public API
----------
assess_document(document_id, document_meta, output_root=None) -> dict
    Run assessment for one document.  Returns the full quality_report dict.

load_quality_report(document_id, output_root=None) -> (dict | None, str | None)
    Load a saved quality_report.json.  Returns (report, error).
    (None, None) means no report has been run yet.

assess_pdf_quality(pdf_bytes) -> str
    Lightweight registration-time PDF classification.
    Returns "Digital", "Likely Scanned", or "Unknown".
    Delegates to extractor.classify_pdf_bytes() so PDF classification is
    defined in one place.
"""

from __future__ import annotations

import csv
import io
import json
import os
import pathlib
import re
import sys
import tempfile
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Path setup — quality.py lives in src/; project root is one level up.
# ---------------------------------------------------------------------------
_SRC_DIR = pathlib.Path(__file__).resolve().parent
_PROJECT_ROOT = _SRC_DIR.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import extractor  # noqa: E402  (shared output naming, CSV reading, PDF class.)

# Allow tests to override the processed-output root via an environment
# variable (the same pattern used by extractor.py).
_DEFAULT_PROCESSED_ROOT = _PROJECT_ROOT / "data" / "processed"


# ---------------------------------------------------------------------------
# Severity levels (ordered from least to most severe)
# ---------------------------------------------------------------------------
SEVERITY_INFO = "info"
SEVERITY_WARN = "warning"
SEVERITY_ERROR = "error"

_SEVERITY_RANK = {SEVERITY_INFO: 0, SEVERITY_WARN: 1, SEVERITY_ERROR: 2}


def _sev_max(a: str, b: str) -> str:
    return a if _SEVERITY_RANK.get(a, 0) >= _SEVERITY_RANK.get(b, 0) else b


# ---------------------------------------------------------------------------
# Overall quality statuses
# ---------------------------------------------------------------------------
STATUS_GOOD = "Good"
STATUS_NEEDS_REVIEW = "Needs Review"
STATUS_POOR = "Poor"
STATUS_NOT_ASSESSABLE = "Not Assessable"


def _derive_overall_status(
    has_tables: bool,
    extraction_failed: bool,
    completeness_pct: float | None,
    dup_row_count: int,
    dtype_issue_count: int,
    structural_ok: bool,
    has_issues: bool,
) -> str:
    """Derive a transparent overall status.

    Rules (applied in order; first match wins):

    1. If extraction failed or no extraction output exists → Not Assessable.
    2. If no tables were extracted → Needs Review (text may still be useful).
    3. If completeness < 60 % OR structural check failed → Poor.
    4. If any issue was observed (including info-level extraction warnings,
       empty rows, duplicates, or data-type concerns) → Needs Review.
    5. Otherwise → Good (no issues and 100 % complete).

    The 60 % boundary is a documented review threshold, not a weighted score.
    Good means every check passed; Needs Review means a human should inspect
    the listed observations; Poor means the table structure or completeness is
    too weak to trust without repair.
    """
    if extraction_failed:
        return STATUS_NOT_ASSESSABLE
    if not has_tables:
        return STATUS_NEEDS_REVIEW
    if completeness_pct is not None and completeness_pct < 60.0:
        return STATUS_POOR
    if not structural_ok:
        return STATUS_POOR
    if has_issues or dup_row_count > 0 or dtype_issue_count > 0:
        return STATUS_NEEDS_REVIEW
    return STATUS_GOOD


# ---------------------------------------------------------------------------
# Cell normalisation helpers
# ---------------------------------------------------------------------------

def _is_blank(cell) -> bool:
    """True when a cell is None, empty string, or whitespace-only."""
    if cell is None:
        return True
    return str(cell).strip() == ""


def _looks_numeric(value: str) -> bool:
    """True when ``value`` looks like a number after light cleaning.

    Accepts: integers, decimals, negatives, comma-separated thousands
    (e.g. "1,234.5"), parenthesised negatives "(1,234.5)".
    Does NOT accept mixed text like "14% increase".
    """
    v = value.strip()
    if not v:
        return False
    # Strip parentheses used for negative numbers
    if v.startswith("(") and v.endswith(")"):
        v = "-" + v[1:-1]
    # Remove thousands separators (commas)
    v = v.replace(",", "")
    # Try parsing
    try:
        float(v)
        return True
    except ValueError:
        return False


_YEAR_PATTERN = re.compile(
    r"\b(?:19|20)\d{2}\b"           # Gregorian year
    r"|"
    r"\bEFY\s*\d{4}\b"             # Ethiopian fiscal year e.g. EFY2017
    r"|"
    r"\b\d{4}/\d{2,4}\b"           # Range e.g. 2016/17
    r"|"
    r"\b\d{4}-\d{2,4}\b"           # Range with dash
)

_MONTH_PATTERN = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?"
    r"|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?"
    r"|Dec(?:ember)?)\b",
    re.IGNORECASE,
)


def _looks_like_date(value: str) -> bool:
    v = value.strip()
    return bool(_YEAR_PATTERN.search(v) or _MONTH_PATTERN.search(v))


# No leading word boundary: extracted text sometimes concatenates the month
# and calendar label (for example "MarchEFY 2016").
_EFY_VALUE_RE = re.compile(r"EFY\s*(\d{4})\b", re.IGNORECASE)
_GREGORIAN_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_YEAR_RANGE_RE = re.compile(r"\b((?:19|20)\d{2})\s*[/-]\s*(\d{2,4})\b")
_WHITESPACE_RE = re.compile(r"\s+")


def _numeric_canonical(value: str):
    """Return a canonical numeric string, or None when the value is not numeric."""
    v = value.strip()
    if not v:
        return None
    if v.startswith("(") and v.endswith(")"):
        v = "-" + v[1:-1]
    v = v.replace(",", "")
    try:
        return format(float(v), ".15g")
    except ValueError:
        return None


def _canonical_cell(cell) -> str:
    """Normalise a cell for potential-duplicate detection only.

    This does not change the extracted data.  It ignores case, repeated
    whitespace, and equivalent numeric formatting (for example ``1,234`` and
    ``1234``), which are common sources of near-duplicate records.
    """
    if _is_blank(cell):
        return ""
    text = _WHITESPACE_RE.sub(" ", str(cell).strip()).casefold()
    numeric = _numeric_canonical(text)
    return numeric if numeric is not None else text


def _date_year_inconsistencies(values: list[str]) -> list[str]:
    """Return descriptions of possible calendar/year inconsistencies.

    Conservative checks only:
    * a column that mixes Ethiopian fiscal years (EFY) with Gregorian years;
    * a year range such as ``2016/18`` that is not consecutive.

    Ordinary descending or ascending years are not flagged.  Month names
    without years are ignored here and are covered by the date/number check.
    """
    calendars: set[str] = set()
    descriptions: list[str] = []

    for value in values:
        v = str(value).strip()
        if not v:
            continue

        efy = _EFY_VALUE_RE.search(v)
        if efy:
            calendars.add("EFY")
            continue

        year_range = _YEAR_RANGE_RE.search(v)
        if year_range:
            calendars.add("Gregorian")
            start = int(year_range.group(1))
            end_raw = year_range.group(2)
            end = int(end_raw)
            if len(end_raw) <= 2:
                end = (start // 100) * 100 + end
                if end < start:
                    end += 100
            if end != start + 1:
                descriptions.append(
                    "Year range '"
                    + v
                    + "' is not consecutive; expected an end year of "
                    + str(start + 1)
                    + "."
                )
            continue

        if _GREGORIAN_YEAR_RE.search(v):
            calendars.add("Gregorian")

    if "EFY" in calendars and "Gregorian" in calendars:
        descriptions.append(
            "Column mixes Ethiopian fiscal year (EFY) and Gregorian year "
            "values; confirm which reporting calendar applies."
        )

    return descriptions


# ---------------------------------------------------------------------------
# Single-table quality checks
# ---------------------------------------------------------------------------

def _assess_table(
    rows: list[list[str]],
    table_meta: dict,
    doc_id: str,
    filename: str,
    dataset: str,
) -> dict:
    """Assess one extracted table.  ``rows`` is the raw list-of-lists from the
    CSV (first row is the original header row).

    Returns a dict with keys:
        global_table_number, page_number, table_number, csv_file,
        row_count, data_row_count, column_count,
        issues,  # list of issue dicts
        completeness_pct, total_cells, missing_cells,
        structural_ok,
        duplicate_row_count, potential_duplicate_count,
        dtype_issue_count,
        overall_status
    """
    page = table_meta.get("page_number", 0)
    tnum = table_meta.get("table_number", 0)
    gnum = table_meta.get("global_table_number", 0)
    csv_file = table_meta.get("csv_file", "")

    issues: list[dict] = []

    def _issue(description: str, severity: str, col=None, row_ref=None):
        entry = {
            "doc_id": doc_id,
            "filename": filename,
            "dataset": dataset,
            "page_number": page,
            "table_number": tnum,
            "global_table_number": gnum,
            "csv_file": csv_file,
            "column": col or "",
            "row_reference": row_ref or "",
            "description": description,
            "severity": severity,
        }
        issues.append(entry)

    # --- Basic structure -------------------------------------------------------
    if not rows:
        _issue("Table has no rows at all.", SEVERITY_ERROR)
        return _table_result(
            table_meta, issues,
            completeness_pct=None,
            structural_ok=False,
            dup_row_count=0,
            dtype_issue_count=0,
        )

    header_row = rows[0]
    data_rows = rows[1:]
    n_cols = len(header_row)

    # Empty table (header only, no data rows)
    if not data_rows:
        _issue(
            "Table contains a header row but no data rows.",
            SEVERITY_WARN,
        )
        return _table_result(
            table_meta, issues,
            completeness_pct=None,
            structural_ok=True,
            dup_row_count=0,
            dtype_issue_count=0,
        )

    # --- Header checks ---------------------------------------------------------
    blank_header_cols = [i for i, c in enumerate(header_row) if _is_blank(c)]
    if len(blank_header_cols) == len(header_row):
        _issue(
            "All header cells are empty; column references cannot be established.",
            SEVERITY_WARN,
        )
    elif blank_header_cols:
        _issue(
            "Header row has "
            + str(len(blank_header_cols))
            + " blank cell(s) at column position(s): "
            + ", ".join(str(i + 1) for i in blank_header_cols)
            + ".",
            SEVERITY_INFO,
            col=", ".join(str(i + 1) for i in blank_header_cols),
        )

    # Duplicate column headers
    non_blank_headers = [str(c).strip() for c in header_row if not _is_blank(c)]
    seen_headers: dict[str, int] = {}
    for h in non_blank_headers:
        seen_headers[h] = seen_headers.get(h, 0) + 1
    dup_headers = [h for h, cnt in seen_headers.items() if cnt > 1]
    if dup_headers:
        _issue(
            "Duplicate column header(s): "
            + "; ".join(repr(h) for h in dup_headers)
            + ".",
            SEVERITY_WARN,
            col=", ".join(repr(h) for h in dup_headers),
        )

    # --- Row length consistency ------------------------------------------------
    structural_ok = True
    ragged_rows_indices = [
        i + 1  # 1-indexed data row
        for i, row in enumerate(data_rows)
        if len(row) != n_cols
    ]
    if ragged_rows_indices:
        structural_ok = False
        _issue(
            str(len(ragged_rows_indices))
            + " data row(s) have a different number of cells than the header ("
            + str(n_cols)
            + " expected). First mismatched data row(s): "
            + ", ".join(str(r) for r in ragged_rows_indices[:5])
            + ("..." if len(ragged_rows_indices) > 5 else "")
            + ".",
            SEVERITY_WARN,
            row_ref="data rows " + ", ".join(str(r) for r in ragged_rows_indices[:5]),
        )

    # The extractor pads short CSV rows with empty cells, so the CSV itself
    # cannot reveal the original ragged structure.  Its metadata can, and must
    # be used rather than silently treating the padded rows as structurally OK.
    if table_meta.get("ragged_rows"):
        structural_ok = False
        if not ragged_rows_indices:
            row_lengths = table_meta.get("row_lengths") or []
            mismatches = [
                str(index + 1) + ":" + str(length)
                for index, length in enumerate(row_lengths)
                if length != n_cols
            ]
            _issue(
                "Extractor metadata reports inconsistent original row lengths ("
                + str(n_cols)
                + " cells per row expected). CSV rows are padded; original "
                + "lengths are preserved in the metadata. Mismatches "
                + "(row:length): "
                + (", ".join(mismatches[:5]) or "not recorded")
                + ("..." if len(mismatches) > 5 else "")
                + ".",
                SEVERITY_WARN,
                row_ref=", ".join(mismatches[:5]),
            )

    # --- Empty rows ------------------------------------------------------------
    empty_data_rows = [
        i + 1 for i, row in enumerate(data_rows) if all(_is_blank(c) for c in row)
    ]
    if empty_data_rows:
        _issue(
            str(len(empty_data_rows))
            + " completely empty data row(s) found at data row position(s): "
            + ", ".join(str(r) for r in empty_data_rows[:5])
            + ("..." if len(empty_data_rows) > 5 else "")
            + ". Original rows are preserved.",
            SEVERITY_INFO,
            row_ref=", ".join(str(r) for r in empty_data_rows[:5]),
        )

    # --- Completeness (missing cells) -----------------------------------------
    # Pad short rows and ignore cells beyond the header width so the
    # denominator and numerator always describe the same set of cells.
    padded_data = []
    for row in data_rows:
        padded = list(row[:n_cols])
        while len(padded) < n_cols:
            padded.append(None)
        padded_data.append(padded)

    total_cells = len(padded_data) * n_cols
    missing_cells = sum(
        1 for row in padded_data for cell in row if _is_blank(cell)
    )
    completeness_pct: float | None = None
    if total_cells > 0:
        completeness_pct = round(100.0 * (total_cells - missing_cells) / total_cells, 1)

    if missing_cells > 0 and total_cells > 0:
        miss_pct = round(100.0 * missing_cells / total_cells, 1)
        sev = SEVERITY_WARN if miss_pct > 20.0 else SEVERITY_INFO
        _issue(
            str(missing_cells)
            + " missing cell(s) out of "
            + str(total_cells)
            + " ("
            + str(miss_pct)
            + "% missing).",
            sev,
        )

    # Columns with excessive missing values (> 50%)
    for col_idx in range(n_cols):
        col_blanks = sum(1 for row in padded_data if _is_blank(row[col_idx]))
        if col_blanks == len(padded_data):
            col_name = str(header_row[col_idx]).strip() if col_idx < len(header_row) else f"col_{col_idx+1}"
            _issue(
                "Column '"
                + col_name
                + "' (position "
                + str(col_idx + 1)
                + ") is completely empty.",
                SEVERITY_WARN,
                col=col_name,
            )
        elif col_blanks > 0 and len(padded_data) > 0:
            col_pct = round(100.0 * col_blanks / len(padded_data), 1)
            if col_pct > 50.0:
                col_name = str(header_row[col_idx]).strip() if col_idx < len(header_row) else f"col_{col_idx+1}"
                _issue(
                    "Column '"
                    + col_name
                    + "' (position "
                    + str(col_idx + 1)
                    + ") has "
                    + str(col_pct)
                    + "% missing values.",
                    SEVERITY_INFO,
                    col=col_name,
                )

    # --- Duplicate rows and potential duplicate records -----------------------
    # Completely empty rows are reported separately; they are not records and
    # must not inflate the duplicate-record count.
    non_empty_rows = [
        (position, tuple(row))
        for position, row in enumerate(padded_data, start=1)
        if any(not _is_blank(cell) for cell in row)
    ]

    exact_seen: set[tuple] = set()
    exact_duplicate_positions: list[int] = []
    normalised_positions: list[int] = []
    normalised_raw_seen: dict[tuple, set[tuple]] = {}

    for position, row_tuple in non_empty_rows:
        if row_tuple in exact_seen:
            exact_duplicate_positions.append(position)
        else:
            exact_seen.add(row_tuple)

        normalised_key = tuple(_canonical_cell(cell) for cell in row_tuple)
        if normalised_key in normalised_raw_seen:
            if row_tuple not in normalised_raw_seen[normalised_key]:
                normalised_positions.append(position)
                normalised_raw_seen[normalised_key].add(row_tuple)
        else:
            normalised_raw_seen[normalised_key] = {row_tuple}

    dup_row_count = len(exact_duplicate_positions)
    if dup_row_count > 0:
        _issue(
            str(dup_row_count)
            + " duplicate data row(s) detected. Rows are reported but NOT removed.",
            SEVERITY_WARN,
            row_ref=", ".join(str(r) for r in exact_duplicate_positions[:10]),
        )

    potential_duplicate_count = len(normalised_positions)
    if potential_duplicate_count > 0:
        _issue(
            str(potential_duplicate_count)
            + " potential duplicate record(s) detected after normalising case, "
            + "whitespace and numeric formatting. Rows are reported but NOT "
            + "removed.",
            SEVERITY_INFO,
            row_ref=", ".join(str(r) for r in normalised_positions[:10]),
        )

    # --- Data type consistency -------------------------------------------------
    dtype_issue_count = 0
    for col_idx in range(n_cols):
        col_values = [
            str(row[col_idx]).strip()
            for row in padded_data
            if not _is_blank(row[col_idx]) and col_idx < len(row)
        ]
        if not col_values:
            continue

        col_name = str(header_row[col_idx]).strip() if col_idx < len(header_row) else f"col_{col_idx+1}"

        numeric_count = sum(1 for v in col_values if _looks_numeric(v))
        date_count = sum(1 for v in col_values if _looks_like_date(v))
        total = len(col_values)

        # Numeric column with non-numeric values
        if numeric_count >= max(1, int(0.6 * total)):
            non_numeric = [v for v in col_values if not _looks_numeric(v)]
            if non_numeric:
                dtype_issue_count += 1
                _issue(
                    "Column '"
                    + col_name
                    + "' appears numeric but contains "
                    + str(len(non_numeric))
                    + " non-numeric value(s): "
                    + ", ".join(repr(v) for v in non_numeric[:3])
                    + ("..." if len(non_numeric) > 3 else "")
                    + ".",
                    SEVERITY_INFO,
                    col=col_name,
                )

        # Mixed dates and numbers in same column
        elif date_count >= max(1, int(0.5 * total)) and numeric_count > 0:
            dtype_issue_count += 1
            _issue(
                "Column '"
                + col_name
                + "' appears to contain a mix of date-like and numeric values.",
                SEVERITY_INFO,
                col=col_name,
            )

        # Potential calendar/year inconsistencies
        if date_count >= 1:
            for description in _date_year_inconsistencies(col_values):
                dtype_issue_count += 1
                _issue(
                    "Column '" + col_name + "': " + description,
                    SEVERITY_WARN,
                    col=col_name,
                )

    # --- Single-column table flag (from extractor metadata) -------------------
    if n_cols <= 1 and table_meta.get("column_count", n_cols) <= 1:
        _issue(
            "Table has only one column; it may be a text block rather than a "
            "statistical table.",
            SEVERITY_INFO,
        )

    # --- Continuation flag (from extractor metadata) --------------------------
    if table_meta.get("potential_continuation"):
        _issue(
            "Extractor metadata marks this table as a potential continuation "
            "of the previous page's table. Rows were not merged.",
            SEVERITY_INFO,
        )

    # --- Extractor warnings (surfaced verbatim) --------------------------------
    table_warnings = table_meta.get("warnings", [])
    if isinstance(table_warnings, str):
        table_warnings = [table_warnings]
    for w in table_warnings or []:
        _issue(
            "Extractor warning: " + str(w),
            SEVERITY_INFO,
        )

    return _table_result(
        table_meta, issues,
        completeness_pct=completeness_pct,
        structural_ok=structural_ok,
        dup_row_count=dup_row_count,
        dtype_issue_count=dtype_issue_count,
        total_cells=total_cells,
        missing_cells=missing_cells,
        potential_duplicate_count=potential_duplicate_count,
    )


def _table_result(
    table_meta: dict,
    issues: list[dict],
    completeness_pct: float | None,
    structural_ok: bool,
    dup_row_count: int,
    dtype_issue_count: int,
    total_cells: int = 0,
    missing_cells: int = 0,
    potential_duplicate_count: int = 0,
) -> dict:
    """Assemble the per-table quality result dict."""
    overall = _derive_overall_status(
        has_tables=True,
        extraction_failed=False,
        completeness_pct=completeness_pct,
        dup_row_count=dup_row_count,
        dtype_issue_count=dtype_issue_count,
        structural_ok=structural_ok,
        has_issues=bool(issues),
    )
    return {
        "global_table_number": table_meta.get("global_table_number"),
        "page_number": table_meta.get("page_number"),
        "table_number": table_meta.get("table_number"),
        "csv_file": table_meta.get("csv_file", ""),
        "row_count": table_meta.get("row_count", 0),
        "data_row_count": table_meta.get("data_row_count", 0),
        "column_count": table_meta.get("column_count", 0),
        "completeness_pct": completeness_pct,
        "total_cells": total_cells,
        "missing_cells": missing_cells,
        "structural_ok": structural_ok,
        "duplicate_row_count": dup_row_count,
        "potential_duplicate_count": potential_duplicate_count,
        "dtype_issue_count": dtype_issue_count,
        "issue_count": len(issues),
        "overall_status": overall,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Document-level assessment
# ---------------------------------------------------------------------------

def _processed_root(output_root=None) -> pathlib.Path:
    if output_root is not None:
        return pathlib.Path(output_root)
    env = os.environ.get("ESS_PROCESSED_DIR", "")
    if env:
        return pathlib.Path(env)
    return _DEFAULT_PROCESSED_ROOT


def _safe_document_dir(document_id: str) -> str:
    """Return the exact directory name used by the extractor.

    Reusing the extractor helper is essential: a different sanitisation rule
    would make quality assessment look in a directory that extraction never
    wrote to (especially for IDs containing spaces or punctuation).
    """
    return extractor._safe_document_dir(document_id)


def _atomic_write_text(path: pathlib.Path, content: str) -> None:
    """Write text atomically (temp file → rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        os.replace(tmp_path, str(path))
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _load_table_rows(csv_path: str) -> tuple[list[list[str]], str | None]:
    """Read a saved table CSV using the extractor's read-only helper."""
    return extractor.read_table_rows(csv_path)


def assess_document(
    document_id: str,
    document_meta: dict,
    output_root=None,
) -> dict:
    """Run data quality assessment for one document.

    Parameters
    ----------
    document_id:
        The document's unique identifier (e.g. ``"CPI_3c38829f163b"``).
    document_meta:
        The document record from the registry / session state.  Used for
        traceability fields (filename, dataset).
    output_root:
        Override for the processed-output root directory (used in tests).

    Returns
    -------
    dict
        The full quality_report structure.  Also written to disk under
        ``data/processed/{document_id}/quality/``.
    """
    document_meta = document_meta or {}
    root = _processed_root(output_root)
    try:
        dir_name = _safe_document_dir(document_id)
    except ValueError as exc:
        return _failed_report(document_id, document_meta, str(exc))

    extraction_dir = root / dir_name
    quality_dir = extraction_dir / "quality"

    filename = document_meta.get("filename") or document_meta.get("name", "")
    dataset = document_meta.get("dataset", "")

    started_at = datetime.now(timezone.utc).isoformat()

    # ---- Load extraction metadata -------------------------------------------
    metadata_path = extraction_dir / "extraction_metadata.json"
    if not metadata_path.is_file():
        return _failed_report(
            document_id, document_meta,
            "Extraction output not found. Run extraction before quality assessment.",
            quality_dir=quality_dir,
        )

    try:
        with open(str(metadata_path), "r", encoding="utf-8") as fh:
            extraction_meta = json.load(fh)
    except (OSError, ValueError) as exc:
        return _failed_report(
            document_id, document_meta,
            "Could not read extraction metadata: " + str(exc),
            quality_dir=quality_dir,
        )

    if not isinstance(extraction_meta, dict):
        return _failed_report(
            document_id, document_meta,
            "Extraction metadata has an unexpected structure.",
            quality_dir=quality_dir,
        )

    extraction_status = extraction_meta.get("status", "")
    extraction_failed = extraction_status == "failed"
    extraction_warnings = extraction_meta.get("warnings", []) or []
    extraction_errors = extraction_meta.get("errors", []) or []
    extraction_summary = extraction_meta.get("summary", {}) or {}
    extraction_tables = extraction_meta.get("tables", []) or []
    if isinstance(extraction_warnings, str):
        extraction_warnings = [extraction_warnings]
    if isinstance(extraction_errors, str):
        extraction_errors = [extraction_errors]
    if not isinstance(extraction_summary, dict):
        extraction_summary = {}
    if not isinstance(extraction_tables, list):
        extraction_tables = []

    # Fall back to the extractor's document snapshot when the caller supplies
    # an incomplete registry record.  This keeps the report's filename and
    # dataset traceable even for automated/read-only assessments.
    extraction_document = extraction_meta.get("document") or {}
    if not isinstance(extraction_document, dict):
        extraction_document = {}
    if not filename:
        filename = (
            extraction_document.get("filename")
            or extraction_document.get("name")
            or ""
        )
    if not dataset:
        dataset = extraction_document.get("dataset", "")

    # ---- Document-level issues (from extraction summary) --------------------
    doc_issues: list[dict] = []

    def _doc_issue(description: str, severity: str):
        doc_issues.append({
            "doc_id": document_id,
            "filename": filename,
            "dataset": dataset,
            "page_number": "",
            "table_number": "",
            "global_table_number": "",
            "csv_file": "",
            "column": "",
            "row_reference": "",
            "description": description,
            "severity": severity,
        })

    if extraction_failed:
        _doc_issue(
            "Extraction failed. Quality assessment is not possible.",
            SEVERITY_ERROR,
        )

    if extraction_errors:
        for e in extraction_errors:
            _doc_issue("Extraction error: " + str(e), SEVERITY_ERROR)

    empty_pages = extraction_summary.get("empty_pages", []) or []
    image_only_pages = extraction_summary.get("image_only_pages", []) or []
    if not isinstance(empty_pages, list):
        empty_pages = []
    if not isinstance(image_only_pages, list):
        image_only_pages = []
    likely_scanned = bool(extraction_summary.get("likely_scanned", False))

    if likely_scanned:
        _doc_issue(
            "PDF appears to be scanned/image-only. No text was extracted. "
            "OCR is not implemented.",
            SEVERITY_WARN,
        )

    if empty_pages:
        _doc_issue(
            str(len(empty_pages))
            + " page(s) appear completely empty (no text, tables or images): "
            + ", ".join(str(p) for p in empty_pages)
            + ".",
            SEVERITY_INFO,
        )

    if image_only_pages:
        _doc_issue(
            str(len(image_only_pages))
            + " page(s) contain only images with no extractable text: "
            + ", ".join(str(p) for p in image_only_pages)
            + ".",
            SEVERITY_INFO,
        )

    for w in extraction_warnings:
        _doc_issue("Extractor warning: " + str(w), SEVERITY_INFO)

    # ---- Per-table assessment -----------------------------------------------
    table_results: list[dict] = []
    total_dup_rows = 0
    total_potential_dups = 0
    total_dtype_issues = 0
    total_cells_all = 0
    missing_cells_all = 0
    structural_ok_all = True

    for t_meta in extraction_tables:
        if not isinstance(t_meta, dict):
            continue
        csv_path = t_meta.get("csv_path", "")
        # csv_path in metadata is absolute; fall back to relative resolution
        if not csv_path:
            csv_rel = t_meta.get("csv_file", "")
            if csv_rel:
                csv_path = str(extraction_dir / csv_rel)

        rows, row_err = _load_table_rows(csv_path)
        fallback_used = False
        if row_err:
            fallback = t_meta.get("raw_rows_fallback")
            if (
                isinstance(fallback, list)
                and fallback
                and all(isinstance(row, (list, tuple)) for row in fallback)
            ):
                rows = [list(row) for row in fallback]
                fallback_used = True

        if row_err and not fallback_used:
            # Build a minimal table result flagging the load failure.
            tresult = _table_result(
                t_meta,
                issues=[{
                    "doc_id": document_id,
                    "filename": filename,
                    "dataset": dataset,
                    "page_number": t_meta.get("page_number", ""),
                    "table_number": t_meta.get("table_number", ""),
                    "global_table_number": t_meta.get("global_table_number", ""),
                    "csv_file": t_meta.get("csv_file", ""),
                    "column": "",
                    "row_reference": "",
                    "description": "Could not load table CSV: " + row_err,
                    "severity": SEVERITY_WARN,
                }],
                completeness_pct=None,
                structural_ok=True,
                dup_row_count=0,
                dtype_issue_count=0,
            )
        else:
            tresult = _assess_table(
                rows, t_meta, document_id, filename, dataset
            )
            if fallback_used:
                tresult["issues"].append({
                    "doc_id": document_id,
                    "filename": filename,
                    "dataset": dataset,
                    "page_number": t_meta.get("page_number", ""),
                    "table_number": t_meta.get("table_number", ""),
                    "global_table_number": t_meta.get("global_table_number", ""),
                    "csv_file": t_meta.get("csv_file", ""),
                    "column": "",
                    "row_reference": "",
                    "description": (
                        "Table CSV could not be loaded; assessed raw rows "
                        "preserved in the extraction metadata instead: "
                        + row_err
                    ),
                    "severity": SEVERITY_WARN,
                })
                tresult["issue_count"] = len(tresult["issues"])
                tresult["overall_status"] = _derive_overall_status(
                    has_tables=True,
                    extraction_failed=False,
                    completeness_pct=tresult["completeness_pct"],
                    dup_row_count=tresult["duplicate_row_count"],
                    dtype_issue_count=tresult["dtype_issue_count"],
                    structural_ok=tresult["structural_ok"],
                    has_issues=True,
                )

        table_results.append(tresult)
        total_dup_rows += tresult["duplicate_row_count"]
        total_potential_dups += tresult.get("potential_duplicate_count", 0)
        total_dtype_issues += tresult["dtype_issue_count"]
        total_cells_all += tresult.get("total_cells", 0)
        missing_cells_all += tresult.get("missing_cells", 0)
        if not tresult["structural_ok"]:
            structural_ok_all = False

    # ---- Document-level aggregation -----------------------------------------
    # Completeness is a direct cell count across all assessed tables, not an
    # average of per-table percentages (which would over-weight tiny tables).
    doc_completeness: float | None = None
    if total_cells_all > 0:
        doc_completeness = round(
            100.0 * (total_cells_all - missing_cells_all) / total_cells_all,
            1,
        )

    doc_has_issues = bool(doc_issues) or any(
        t["issue_count"] > 0 for t in table_results
    )

    overall_status = _derive_overall_status(
        has_tables=bool(table_results),
        extraction_failed=extraction_failed,
        completeness_pct=doc_completeness,
        dup_row_count=total_dup_rows,
        dtype_issue_count=total_dtype_issues,
        structural_ok=structural_ok_all,
        has_issues=doc_has_issues,
    )

    # Flatten all issues for the report
    all_issues: list[dict] = list(doc_issues)
    for t in table_results:
        all_issues.extend(t["issues"])

    finished_at = datetime.now(timezone.utc).isoformat()

    report = {
        "schema_version": "1.0",
        "doc_id": document_id,
        "filename": filename,
        "dataset": dataset,
        "assessed_at": started_at,
        "finished_at": finished_at,
        "extraction_status": extraction_status,
        "summary": {
            "pages_processed": extraction_summary.get("pages_processed", 0),
            "pages_with_text": extraction_summary.get("pages_with_text", 0),
            "empty_pages": empty_pages,
            "image_only_pages": image_only_pages,
            "likely_scanned": likely_scanned,
            "table_count": len(extraction_tables),
            "tables_with_data": extraction_summary.get("tables_with_data", 0),
            "total_text_chars": extraction_summary.get("total_text_chars", 0),
        },
        "quality_indicators": {
            "completeness_pct": doc_completeness,
            "completeness_method": (
                "Total non-missing cells / total cells across all assessed "
                "tables."
            ),
            "total_cells": total_cells_all,
            "missing_cells": missing_cells_all,
            "structural_ok": structural_ok_all,
            "duplicate_row_count": total_dup_rows,
            "potential_duplicate_count": total_potential_dups,
            "dtype_issue_count": total_dtype_issues,
            "total_issue_count": len(all_issues),
            "doc_level_issue_count": len(doc_issues),
            "table_level_issue_count": len(all_issues) - len(doc_issues),
        },
        "overall_status": overall_status,
        "overall_status_formula": (
            "Not Assessable: extraction failed or no output. "
            "Poor: completeness < 60% or structural check failed. "
            "Needs Review: any issue, including duplicate/potential-duplicate "
            "rows, data-type or date/year concerns, or extractor warnings. "
            "Good: no issues and 100% complete."
        ),
        "table_results": table_results,
        "doc_issues": doc_issues,
        "extraction_warnings": extraction_warnings,
        "extraction_errors": extraction_errors,
        "outputs": {},
    }

    # ---- Write output files -------------------------------------------------
    try:
        quality_dir.mkdir(parents=True, exist_ok=True)

        # quality_report.json
        json_path = quality_dir / "quality_report.json"
        _atomic_write_text(json_path, json.dumps(report, indent=2, ensure_ascii=False))
        report["outputs"]["quality_report_json"] = str(json_path)

        # table_quality.csv
        csv_path_out = quality_dir / "table_quality.csv"
        _write_table_quality_csv(csv_path_out, table_results)
        report["outputs"]["table_quality_csv"] = str(csv_path_out)

        # quality_summary.txt
        txt_path = quality_dir / "quality_summary.txt"
        summary_text = _build_summary_text(report)
        _atomic_write_text(txt_path, summary_text)
        report["outputs"]["quality_summary_txt"] = str(txt_path)

        # Re-write JSON now that output paths are populated
        _atomic_write_text(json_path, json.dumps(report, indent=2, ensure_ascii=False))

    except OSError as exc:
        # Non-fatal: return the in-memory report and note the write failure
        report["write_error"] = "Could not write quality output files: " + str(exc)

    return report


def _write_table_quality_csv(path: pathlib.Path, table_results: list[dict]) -> None:
    """Write table_quality.csv — one row per table."""
    rows = []
    for t in table_results:
        rows.append({
            "global_table_number": t.get("global_table_number", ""),
            "page_number": t.get("page_number", ""),
            "table_number": t.get("table_number", ""),
            "csv_file": t.get("csv_file", ""),
            "row_count": t.get("row_count", ""),
            "data_row_count": t.get("data_row_count", ""),
            "column_count": t.get("column_count", ""),
            "completeness_pct": t.get("completeness_pct", ""),
            "total_cells": t.get("total_cells", ""),
            "missing_cells": t.get("missing_cells", ""),
            "structural_ok": t.get("structural_ok", ""),
            "duplicate_row_count": t.get("duplicate_row_count", ""),
            "potential_duplicate_count": t.get("potential_duplicate_count", ""),
            "dtype_issue_count": t.get("dtype_issue_count", ""),
            "issue_count": t.get("issue_count", ""),
            "overall_status": t.get("overall_status", ""),
        })

    fieldnames = [
        "global_table_number", "page_number", "table_number", "csv_file",
        "row_count", "data_row_count", "column_count", "completeness_pct",
        "total_cells", "missing_cells",
        "structural_ok", "duplicate_row_count", "potential_duplicate_count",
        "dtype_issue_count", "issue_count", "overall_status",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    _atomic_write_text(path, buf.getvalue())


def _build_summary_text(report: dict) -> str:
    """Build the human-readable quality_summary.txt."""
    lines = [
        "ESS Data Quality Assessment Report",
        "=" * 60,
        "Document ID : " + str(report.get("doc_id", "")),
        "Filename    : " + str(report.get("filename", "")),
        "Dataset     : " + str(report.get("dataset", "")),
        "Assessed at : " + str(report.get("assessed_at", "")),
        "Extraction  : " + str(report.get("extraction_status", "")),
        "",
        "OVERALL STATUS: " + str(report.get("overall_status", "")),
        "",
        "Status formula",
        "-" * 40,
        str(report.get("overall_status_formula", "")),
        "",
        "Quality indicators",
        "-" * 40,
    ]
    qi = report.get("quality_indicators", {})
    lines += [
        "  Completeness (all assessed cells) : "
        + (str(qi.get("completeness_pct")) + " %" if qi.get("completeness_pct") is not None else "N/A"),
        "  Completeness method               : "
        + str(qi.get("completeness_method", "")),
        "  Non-missing / total cells         : "
        + str(qi.get("total_cells", 0) - qi.get("missing_cells", 0))
        + " / "
        + str(qi.get("total_cells", 0)),
        "  Structural consistency            : "
        + ("OK" if qi.get("structural_ok") else "Issues found"),
        "  Duplicate data rows               : " + str(qi.get("duplicate_row_count", 0)),
        "  Potential duplicate records       : " + str(qi.get("potential_duplicate_count", 0)),
        "  Data-type issue count             : " + str(qi.get("dtype_issue_count", 0)),
        "  Total issues                      : " + str(qi.get("total_issue_count", 0)),
        "  Document-level issues             : " + str(qi.get("doc_level_issue_count", 0)),
        "  Table-level issues                : " + str(qi.get("table_level_issue_count", 0)),
    ]

    summ = report.get("summary", {})
    lines += [
        "",
        "Extraction summary",
        "-" * 40,
        "  Pages processed  : " + str(summ.get("pages_processed", 0)),
        "  Pages with text  : " + str(summ.get("pages_with_text", 0)),
        "  Empty pages      : "
        + (", ".join(str(p) for p in summ.get("empty_pages", [])) or "none"),
        "  Image-only pages : "
        + (", ".join(str(p) for p in summ.get("image_only_pages", [])) or "none"),
        "  Likely scanned   : " + str(summ.get("likely_scanned", False)),
        "  Tables extracted : " + str(summ.get("table_count", 0)),
        "  Tables with data : " + str(summ.get("tables_with_data", 0)),
    ]

    tbl_results = report.get("table_results", [])
    if tbl_results:
        lines += ["", "Per-table quality", "-" * 40]
        for t in tbl_results:
            lines.append(
                "  Table "
                + str(t.get("global_table_number", "?"))
                + " (page "
                + str(t.get("page_number", "?"))
                + ", table "
                + str(t.get("table_number", "?"))
                + ") - "
                + str(t.get("overall_status", ""))
                + "  |  completeness: "
                + (str(t.get("completeness_pct")) + "%" if t.get("completeness_pct") is not None else "N/A")
                + "  |  duplicate rows: "
                + str(t.get("duplicate_row_count", 0))
                + "  |  potential duplicates: "
                + str(t.get("potential_duplicate_count", 0))
                + "  |  issues: "
                + str(t.get("issue_count", 0))
            )

    doc_issues = report.get("doc_issues", [])
    if doc_issues:
        lines += ["", "Document-level issues", "-" * 40]
        for iss in doc_issues:
            lines.append(
                "  [" + str(iss.get("severity", "")).upper() + "]  "
                + str(iss.get("description", ""))
            )

    ext_warn = report.get("extraction_warnings", [])
    if ext_warn:
        lines += ["", "Extraction warnings (" + str(len(ext_warn)) + ")", "-" * 40]
        for w in ext_warn[:20]:
            lines.append("  " + str(w))
        if len(ext_warn) > 20:
            lines.append("  ... and " + str(len(ext_warn) - 20) + " more (see quality_report.json).")

    ext_err = report.get("extraction_errors", [])
    if ext_err:
        lines += ["", "Extraction errors (" + str(len(ext_err)) + ")", "-" * 40]
        for e in ext_err:
            lines.append("  " + str(e))

    lines += [
        "",
        "Output files",
        "-" * 40,
    ]
    for key, val in report.get("outputs", {}).items():
        lines.append("  " + key + " : " + str(val))

    lines += [
        "",
        "NOTE: This report does not modify extraction outputs.",
        "NOTE: Issues are observations, not automatic corrections.",
        "NOTE: AgSS and CPI schemas are assessed separately.",
    ]
    return "\n".join(lines) + "\n"


def _failed_report(
    document_id: str,
    document_meta: dict,
    error_message: str,
    quality_dir: pathlib.Path | None = None,
) -> dict:
    """Return a minimal report when assessment cannot proceed."""
    document_meta = document_meta or {}
    now = datetime.now(timezone.utc).isoformat()
    report = {
        "schema_version": "1.0",
        "doc_id": document_id,
        "filename": document_meta.get("filename") or document_meta.get("name", ""),
        "dataset": document_meta.get("dataset", ""),
        "assessed_at": now,
        "finished_at": now,
        "extraction_status": "unknown",
        "summary": {},
        "quality_indicators": {
            "completeness_pct": None,
            "completeness_method": (
                "Total non-missing cells / total cells across all assessed "
                "tables."
            ),
            "total_cells": 0,
            "missing_cells": 0,
            "structural_ok": False,
            "duplicate_row_count": 0,
            "potential_duplicate_count": 0,
            "dtype_issue_count": 0,
            "total_issue_count": 1,
            "doc_level_issue_count": 1,
            "table_level_issue_count": 0,
        },
        "overall_status": STATUS_NOT_ASSESSABLE,
        "overall_status_formula": (
            "Not Assessable: extraction output is missing or unreadable."
        ),
        "table_results": [],
        "doc_issues": [{
            "doc_id": document_id,
            "filename": document_meta.get("filename") or document_meta.get("name", ""),
            "dataset": document_meta.get("dataset", ""),
            "page_number": "",
            "table_number": "",
            "global_table_number": "",
            "csv_file": "",
            "column": "",
            "row_reference": "",
            "description": error_message,
            "severity": SEVERITY_ERROR,
        }],
        "extraction_warnings": [],
        "extraction_errors": [],
        "outputs": {},
        "error": error_message,
    }
    if quality_dir is not None:
        try:
            quality_dir.mkdir(parents=True, exist_ok=True)
            json_path = quality_dir / "quality_report.json"
            _atomic_write_text(json_path, json.dumps(report, indent=2, ensure_ascii=False))
            report["outputs"]["quality_report_json"] = str(json_path)

            csv_path = quality_dir / "table_quality.csv"
            _write_table_quality_csv(csv_path, [])
            report["outputs"]["table_quality_csv"] = str(csv_path)

            txt_path = quality_dir / "quality_summary.txt"
            _atomic_write_text(txt_path, _build_summary_text(report))
            report["outputs"]["quality_summary_txt"] = str(txt_path)

            _atomic_write_text(json_path, json.dumps(report, indent=2, ensure_ascii=False))
        except OSError:
            pass
    return report


# ---------------------------------------------------------------------------
# Load a saved quality report
# ---------------------------------------------------------------------------

def load_quality_report(
    document_id: str,
    output_root=None,
) -> tuple[dict | None, str | None]:
    """Return ``(report_dict, error)`` for a saved quality report.

    ``(None, None)`` means no quality report has been run for that document.
    ``(None, error_str)`` means a report file exists but could not be read.
    ``(report_dict, None)`` means successful load.
    """
    root = _processed_root(output_root)
    try:
        dir_name = _safe_document_dir(document_id)
    except ValueError as exc:
        return None, str(exc)

    json_path = root / dir_name / "quality" / "quality_report.json"
    if not json_path.is_file():
        return None, None
    try:
        with open(str(json_path), "r", encoding="utf-8") as fh:
            report = json.load(fh)
        return report, None
    except (OSError, ValueError) as exc:
        return None, "Could not read quality report: " + str(exc)


# ---------------------------------------------------------------------------
# Lightweight registration-time PDF classification (replaces assess_pdf stub)
# ---------------------------------------------------------------------------

def assess_pdf_quality(pdf_bytes: bytes) -> str:
    """Classify a PDF at registration time without running full extraction.

    Delegates to :func:`extractor.classify_pdf_bytes`.  The extractor module
    owns PDF classification so registration and full extraction cannot drift
    into two different definitions.

    Returns "Digital", "Likely Scanned", or "Unknown".  Full table-level
    quality assessment requires completed extraction (see assess_document()).
    """
    return extractor.classify_pdf_bytes(pdf_bytes)

