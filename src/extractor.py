"""
src/extractor.py
----------------
Real PDF text and table extraction for registered ESS publications.

The extractor deliberately preserves what pdfplumber found.  It does not
repair, rename, infer, or merge headers and values.  The original PDF is
never modified.

Output layout
-------------
All artefacts for one document are stored under::

    data/processed/{document_id}/
        extraction_metadata.json
        text.json
        tables_index.csv
        summary.txt
        tables/
            page_0002_table_001.csv
            ...

Each table CSV contains the extracted header row first, followed by the
extracted data rows.  Missing cells stay empty; they are never filled with
invented values.

Public API
----------
``extract_document(doc)``
    Extract one registry document and return its metadata dictionary.

``load_extraction(document_id)``
    Read a previously saved extraction metadata file.

``load_text_pages(document_id)``
    Read the saved page-by-page text.

``read_table_rows(csv_path, max_rows=None)``
    Read a saved table CSV for preview without changing its values.

``classify_pdf_bytes(pdf_bytes)``
    Lightweight registration-time PDF classification without full extraction.

The processed root can be redirected for tests with ``ESS_PROCESSED_DIR``.
"""

import csv
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import time
import uuid
from datetime import datetime

import pandas as pd
import pdfplumber

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
_DEFAULT_PROCESSED_ROOT = _PROJECT_ROOT / "data" / "processed"
_PROCESSED_ROOT = pathlib.Path(
    os.environ.get("ESS_PROCESSED_DIR", str(_DEFAULT_PROCESSED_ROOT))
).expanduser()

EXTRACTOR_VERSION = "1.0"

# Explicit default: use the PDF's drawn lines.  We do not invent borderless
# tables with the "text" strategy, because that can turn prose into false
# tables.  Anything pdfplumber returns is preserved and labelled.
TABLE_SETTINGS = {
    "vertical_strategy": "lines",
    "horizontal_strategy": "lines",
}

TABLE_INDEX_COLUMNS = [
    "global_table_number",
    "page_number",
    "table_number",
    "csv_file",
    "row_count",
    "data_row_count",
    "column_count",
    "header_original",
    "potential_continuation",
    "warnings",
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def processed_root():
    """Return the configured persistent extraction output root."""
    return _PROCESSED_ROOT


def classify_pdf_bytes(pdf_bytes):
    """Classify raw PDF bytes without running full text/table extraction.

    Returns one of ``"Digital"``, ``"Likely Scanned"``, or ``"Unknown"``.
    This is deliberately a lightweight registration-time signal.  The full
    extraction pass remains the authoritative source of page and table data.

    The first five pages are sampled so registration stays fast for large
    reports.  A PDF with text on a later page only may therefore be reported
    as ``"Likely Scanned"`` or ``"Unknown"`` until extraction is run.
    """
    if not isinstance(pdf_bytes, (bytes, bytearray)) or not pdf_bytes:
        return "Unknown"
    try:
        with pdfplumber.open(io.BytesIO(bytes(pdf_bytes))) as pdf:
            if not pdf.pages:
                return "Unknown"
            has_images = False
            for page in pdf.pages[:5]:
                try:
                    if (page.extract_text() or "").strip():
                        return "Digital"
                except Exception:
                    pass
                try:
                    if page.images:
                        has_images = True
                except Exception:
                    pass
            return "Likely Scanned" if has_images else "Unknown"
    except Exception:
        return "Unknown"


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_document_dir(document_id):
    """Return a filesystem-safe directory name while keeping the real ID."""
    raw = str(document_id or "").strip()
    if not raw:
        raise ValueError("Document ID is empty; extraction output cannot be named.")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._")
    if not safe:
        safe = "document"
    if safe != raw:
        # Avoid collisions when two different IDs sanitize to the same name.
        safe = safe + "-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    return safe


def _document_snapshot(doc):
    """Extract only the registry fields needed for traceability."""
    doc = doc or {}
    return {
        "id": str(doc.get("id") or ""),
        "filename": str(doc.get("name") or ""),
        "dataset": str(doc.get("dataset") or ""),
        "year": doc.get("year"),
        "period": doc.get("sub"),
        "checksum": str(doc.get("checksum") or ""),
        "disk_path": str(doc.get("disk_path") or ""),
        "size": doc.get("size"),
        "source": str(doc.get("method") or ""),
        "source_url": str(doc.get("source_url") or ""),
        "retrieved_at": str(doc.get("retrieved_at") or ""),
        "status": str(doc.get("status") or ""),
    }


def _output_paths(output_dir):
    output_dir = pathlib.Path(output_dir)
    return {
        "output_dir": str(output_dir),
        "metadata_json": str(output_dir / "extraction_metadata.json"),
        "text_json": str(output_dir / "text.json"),
        "tables_dir": str(output_dir / "tables"),
        "table_index_csv": str(output_dir / "tables_index.csv"),
        "summary_txt": str(output_dir / "summary.txt"),
    }


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def _clean_cell(value):
    if value is None:
        return ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def _normalise_table(table):
    """Return a list of rows while preserving cells and empty values."""
    rows = []
    if table is None:
        return rows
    for row in table:
        if row is None:
            rows.append([])
        elif isinstance(row, (list, tuple)):
            rows.append([_clean_cell(cell) if cell is not None else None for cell in row])
        else:
            rows.append([_clean_cell(row)])
    return rows


def _padded_row(row, width):
    values = list(row[:width])
    if len(values) < width:
        values.extend([""] * (width - len(values)))
    return ["" if value is None else value for value in values]


def _write_table_csv(path, rows, width):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        for row in rows:
            writer.writerow(_padded_row(row, width))


def _header_signature(header_row):
    cells = [str(cell).strip() for cell in (header_row or []) if cell is not None]
    cells = [cell for cell in cells if cell]
    return " | ".join(cells)


def _remove_path(path):
    path = pathlib.Path(path)
    if not path.exists():
        return
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink()
        except OSError:
            pass


def _publish_output(tmp_dir, output_dir):
    """Replace *output_dir* with the completed temporary directory."""
    backup = None
    try:
        if output_dir.exists():
            backup = output_dir.with_name(
                output_dir.name + ".old-" + uuid.uuid4().hex[:8]
            )
            output_dir.rename(backup)
        tmp_dir.rename(output_dir)
        if backup is not None:
            _remove_path(backup)
        return None
    except OSError as exc:
        # Best effort: restore the previous completed output.
        if backup is not None and not output_dir.exists():
            try:
                backup.rename(output_dir)
            except OSError:
                pass
        _remove_path(tmp_dir)
        return "Could not publish extraction output: " + str(exc)


# ---------------------------------------------------------------------------
# Summary / metadata builders
# ---------------------------------------------------------------------------

def _summary_text(metadata):
    summary = metadata.get("summary", {})
    document = metadata.get("document", {})
    lines = [
        "ESS PDF EXTRACTION SUMMARY",
        "=" * 60,
        "Document ID: " + str(document.get("id", "")),
        "Original filename: " + str(document.get("filename", "")),
        "Dataset: " + str(document.get("dataset", "")),
        "Reporting period: "
        + str(document.get("year", ""))
        + " "
        + str(document.get("period") or ""),
        "Extraction status: " + str(metadata.get("status", "")),
        "Extractor version: " + str(metadata.get("extractor_version", "")),
        "Started: " + str(metadata.get("started_at", "")),
        "Finished: " + str(metadata.get("finished_at", "")),
        "Duration (seconds): " + str(metadata.get("duration_seconds", "")),
        "",
        "PDF",
        "-" * 60,
        "Path: " + str(metadata.get("pdf", {}).get("path", "")),
        "File exists: " + str(metadata.get("pdf", {}).get("file_exists", "")),
        "Opened successfully: " + str(metadata.get("pdf", {}).get("opened", "")),
        "Pages: " + str(summary.get("pages_processed", 0)),
        "Pages with text: " + str(summary.get("pages_with_text", 0)),
        "Empty pages: " + (
            ", ".join(str(n) for n in summary.get("empty_pages", [])) or "none"
        ),
        "Image-only pages: " + (
            ", ".join(str(n) for n in summary.get("image_only_pages", [])) or "none"
        ),
        "Tables detected: " + str(summary.get("table_count", 0)),
        "Tables with data rows: " + str(summary.get("tables_with_data", 0)),
        "Total text characters: " + str(summary.get("total_text_chars", 0)),
        "Has extractable text: " + str(summary.get("has_extractable_text", False)),
        "Likely scanned/image-only: " + str(summary.get("likely_scanned", False)),
        "",
    ]

    warnings = metadata.get("warnings", [])
    lines.append("WARNINGS (" + str(len(warnings)) + ")")
    lines.append("-" * 60)
    if warnings:
        lines.extend("- " + item for item in warnings)
    else:
        lines.append("- None")

    errors = metadata.get("errors", [])
    lines.append("")
    lines.append("ERRORS (" + str(len(errors)) + ")")
    lines.append("-" * 60)
    if errors:
        lines.extend("- " + item for item in errors)
    else:
        lines.append("- None")

    lines.append("")
    lines.append("TABLES")
    lines.append("-" * 60)
    tables = metadata.get("tables", [])
    if not tables:
        lines.append("- No tables were detected in this PDF.")
    else:
        for table in tables:
            csv_name = table.get("csv_file") or "(no CSV; see metadata)"
            lines.append(
                "- page "
                + str(table.get("page_number"))
                + ", table "
                + str(table.get("table_number"))
                + ": "
                + str(table.get("row_count"))
                + " row(s) x "
                + str(table.get("column_count"))
                + " column(s) -> "
                + str(csv_name)
            )

    outputs = metadata.get("outputs", {})
    lines.extend(
        [
            "",
            "OUTPUT FILES",
            "-" * 60,
            "Metadata: " + str(outputs.get("metadata_json", "")),
            "Text JSON: " + str(outputs.get("text_json", "")),
            "Table index: " + str(outputs.get("table_index_csv", "")),
            "Tables directory: " + str(outputs.get("tables_dir", "")),
            "",
            "OCR was not performed. Missing values and headers were not invented.",
        ]
    )
    return "\n".join(lines) + "\n"


def _build_metadata(
    document,
    status,
    started_at,
    started_clock,
    pdf_info,
    pages,
    tables,
    table_index_rows,
    warnings,
    errors,
    output_dir,
):
    has_text = any(page.get("has_text") for page in pages)
    empty_pages = [page["page_number"] for page in pages if page.get("is_empty")]
    image_only_pages = [
        page["page_number"] for page in pages if page.get("likely_image_only")
    ]
    table_count = len(tables)
    tables_with_data = sum(1 for table in tables if table.get("data_row_count", 0) > 0)
    total_images = sum(page.get("image_count", 0) for page in pages)
    total_text_chars = sum(page.get("char_count", 0) for page in pages)
    likely_scanned = bool(not has_text and total_images > 0)

    finished_at = _now()
    duration = round(max(0.0, time.time() - started_clock), 3)
    metadata = {
        "extractor_version": EXTRACTOR_VERSION,
        "document": document,
        "status": status,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_seconds": duration,
        "pdf": pdf_info,
        "summary": {
            "pages_processed": len(pages),
            "pages_with_text": sum(1 for page in pages if page.get("has_text")),
            "empty_pages": empty_pages,
            "image_only_pages": image_only_pages,
            "table_count": table_count,
            "tables_with_data": tables_with_data,
            "total_text_chars": total_text_chars,
            "has_extractable_text": has_text,
            "likely_scanned": likely_scanned,
        },
        "tables": tables,
        "warnings": warnings,
        "errors": errors,
        "outputs": _output_paths(output_dir),
    }
    return metadata


def _write_outputs(tmp_dir, metadata, pages, table_index_rows):
    _write_json(tmp_dir / "text.json", {
        "document": metadata.get("document", {}),
        "extractor_version": EXTRACTOR_VERSION,
        "pages": pages,
    })
    _write_json(tmp_dir / "extraction_metadata.json", metadata)

    # pandas is used for the machine-readable table index.  The per-table
    # CSVs are written with the csv module so the original cell values are not
    # reformatted by pandas.
    if table_index_rows:
        frame = pd.DataFrame(table_index_rows)
        for column in TABLE_INDEX_COLUMNS:
            if column not in frame.columns:
                frame[column] = ""
        frame = frame[TABLE_INDEX_COLUMNS]
    else:
        frame = pd.DataFrame(columns=TABLE_INDEX_COLUMNS)
    frame.to_csv(tmp_dir / "tables_index.csv", index=False, encoding="utf-8-sig")

    (tmp_dir / "summary.txt").write_text(
        _summary_text(metadata), encoding="utf-8"
    )


def _failure_result(document, message, output_dir=None, output_root=None):
    """Return a failure dictionary even when no PDF output was produced."""
    now = _now()
    result = {
        "extractor_version": EXTRACTOR_VERSION,
        "document": document,
        "status": "failed",
        "started_at": now,
        "finished_at": now,
        "duration_seconds": 0.0,
        "pdf": {
            "path": document.get("disk_path", ""),
            "file_exists": False,
            "opened": False,
            "page_count": 0,
            "file_size_bytes": 0,
        },
        "summary": {
            "pages_processed": 0,
            "pages_with_text": 0,
            "empty_pages": [],
            "image_only_pages": [],
            "table_count": 0,
            "tables_with_data": 0,
            "total_text_chars": 0,
            "has_extractable_text": False,
            "likely_scanned": False,
        },
        "tables": [],
        "warnings": [],
        "errors": [message],
        "outputs": _output_paths(output_dir) if output_dir else {},
    }
    if output_dir:
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            _write_json(output_dir / "text.json", {
                "document": document,
                "extractor_version": EXTRACTOR_VERSION,
                "pages": [],
            })
            _write_json(output_dir / "extraction_metadata.json", result)
            pd.DataFrame(columns=TABLE_INDEX_COLUMNS).to_csv(
                output_dir / "tables_index.csv",
                index=False,
                encoding="utf-8-sig",
            )
            (output_dir / "summary.txt").write_text(
                _summary_text(result), encoding="utf-8"
            )
        except OSError as exc:
            result["errors"].append("Could not write failure output: " + str(exc))
    return result


# ---------------------------------------------------------------------------
# Public extraction API
# ---------------------------------------------------------------------------

def extract_document(doc, output_root=None):
    """Extract text and tables from one registered document.

    Returns a metadata dictionary in all normal cases.  A failed extraction is
    represented by ``status == "failed"`` and an explanatory entry in
    ``errors``; no exception is raised into the Streamlit UI.
    """
    started_clock = time.time()
    started_at = _now()
    document = _document_snapshot(doc)
    root = pathlib.Path(output_root) if output_root is not None else _PROCESSED_ROOT

    try:
        directory_name = _safe_document_dir(document["id"])
    except ValueError as exc:
        return _failure_result(document, str(exc))

    output_dir = root / directory_name
    tmp_dir = root / ("." + directory_name + ".tmp-" + uuid.uuid4().hex[:8])
    try:
        root.mkdir(parents=True, exist_ok=True)
        tmp_dir.mkdir(parents=True, exist_ok=False)
        (tmp_dir / "tables").mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _failure_result(
            document,
            "Could not create extraction output directory: " + str(exc),
            output_root=root,
        )

    pages = []
    tables = []
    table_index_rows = []
    warnings = []
    errors = []

    pdf_info = {
        "path": document.get("disk_path", ""),
        "file_exists": False,
        "opened": False,
        "page_count": 0,
        "file_size_bytes": 0,
    }

    pdf_path = None
    path_value = document.get("disk_path", "").strip()
    if not path_value:
        errors.append("PDF path is missing from the document registry.")
    else:
        pdf_path = pathlib.Path(path_value).expanduser()
        if not pdf_path.is_absolute():
            pdf_path = (_PROJECT_ROOT / pdf_path).resolve()
        pdf_info["path"] = str(pdf_path)
        if not pdf_path.exists():
            errors.append("PDF file does not exist: " + str(pdf_path))
        elif not pdf_path.is_file():
            errors.append("PDF path is not a regular file: " + str(pdf_path))
        else:
            pdf_info["file_exists"] = True
            try:
                pdf_info["file_size_bytes"] = pdf_path.stat().st_size
            except OSError as exc:
                warnings.append("Could not read PDF file size: " + str(exc))

    if not errors:
        try:
            with pdfplumber.open(str(pdf_path)) as pdf:
                pdf_info["opened"] = True
                pdf_info["page_count"] = len(pdf.pages)
                previous_header = ""
                previous_table_page = None
                global_table_number = 0

                for page_number, page in enumerate(pdf.pages, start=1):
                    page_text = ""
                    text_error = None
                    try:
                        page_text = page.extract_text() or ""
                    except Exception as exc:
                        text_error = "Page " + str(page_number) + " text extraction failed: " + str(exc)
                        errors.append(text_error)

                    image_count = 0
                    try:
                        image_count = len(page.images)
                    except Exception as exc:
                        warnings.append(
                            "Page "
                            + str(page_number)
                            + " image inspection failed: "
                            + str(exc)
                        )

                    page_tables = []
                    table_error = None
                    try:
                        page_tables = page.extract_tables(table_settings=TABLE_SETTINGS) or []
                    except Exception as exc:
                        table_error = (
                            "Page "
                            + str(page_number)
                            + " table extraction failed: "
                            + str(exc)
                        )
                        errors.append(table_error)

                    page_table_count = 0
                    for table in page_tables:
                        page_table_count += 1
                        global_table_number += 1
                        raw_rows = _normalise_table(table)
                        column_count = max(
                            (len(row) for row in raw_rows), default=0
                        )
                        header_original = raw_rows[0] if raw_rows else []
                        data_row_count = max(0, len(raw_rows) - 1)
                        header_is_empty = not any(
                            str(cell).strip()
                            for cell in header_original
                            if cell is not None
                        )
                        ragged_rows = any(
                            len(row) != column_count for row in raw_rows
                        )
                        table_warnings = []

                        if not raw_rows:
                            table_warnings.append(
                                "pdfplumber returned an empty table structure; "
                                "no rows were available to save."
                            )
                        if raw_rows and len(raw_rows) == 1:
                            table_warnings.append(
                                "Only one row was detected; it is preserved as "
                                "the header row."
                            )
                        if raw_rows and header_is_empty:
                            table_warnings.append(
                                "The detected header row is empty; no header "
                                "labels were invented."
                            )
                        if raw_rows and not header_is_empty and any(
                            cell is None or not str(cell).strip()
                            for cell in header_original
                        ):
                            table_warnings.append(
                                "Header row contains empty cells; original "
                                "blanks were preserved."
                            )
                        if raw_rows and column_count <= 1:
                            table_warnings.append(
                                "Single-column table may be a text block rather "
                                "than a statistical table."
                            )
                        if ragged_rows:
                            table_warnings.append(
                                "Rows have different lengths; short CSV rows are "
                                "padded with empty cells. Original row lengths "
                                "are recorded in this metadata."
                            )

                        header_signature = _header_signature(header_original)
                        potential_continuation = bool(
                            header_signature
                            and column_count > 1
                            and previous_table_page is not None
                            and page_number == previous_table_page + 1
                            and header_signature == previous_header
                        )
                        if potential_continuation:
                            table_warnings.append(
                                "Header matches the previous page's table; this "
                                "may be a continuation. Rows are preserved "
                                "separately and were not merged."
                            )
                        if header_signature and column_count > 1:
                            previous_header = header_signature
                            previous_table_page = page_number

                        csv_rel = (
                            pathlib.Path("tables")
                            / ("page_" + str(page_number).zfill(4)
                               + "_table_" + str(page_table_count).zfill(3) + ".csv")
                        )
                        csv_path = tmp_dir / csv_rel
                        csv_file = ""
                        csv_path_str = ""
                        if raw_rows:
                            try:
                                _write_table_csv(csv_path, raw_rows, column_count)
                                csv_file = csv_rel.as_posix()
                                csv_path_str = str(output_dir / csv_rel)
                            except OSError as exc:
                                errors.append(
                                    "Page "
                                    + str(page_number)
                                    + " table "
                                    + str(page_table_count)
                                    + " CSV write failed: "
                                    + str(exc)
                                )
                                table_warnings.append(
                                    "Raw rows are kept in this metadata because "
                                    "the table CSV could not be written."
                                )

                        table_meta = {
                            "global_table_number": global_table_number,
                            "page_number": page_number,
                            "table_number": page_table_count,
                            "csv_file": csv_file,
                            "csv_path": csv_path_str,
                            "row_count": len(raw_rows),
                            "data_row_count": data_row_count,
                            "column_count": column_count,
                            "header_original": header_original,
                            "header_is_empty": header_is_empty,
                            "ragged_rows": ragged_rows,
                            "row_lengths": [len(row) for row in raw_rows],
                            "potential_continuation": potential_continuation,
                            "warnings": table_warnings,
                        }
                        if raw_rows and not csv_file:
                            table_meta["raw_rows_fallback"] = raw_rows
                        tables.append(table_meta)
                        for table_warning in table_warnings:
                            warnings.append(
                                "Page "
                                + str(page_number)
                                + " table "
                                + str(page_table_count)
                                + ": "
                                + table_warning
                            )
                        table_index_rows.append({
                            "global_table_number": global_table_number,
                            "page_number": page_number,
                            "table_number": page_table_count,
                            "csv_file": csv_file,
                            "row_count": len(raw_rows),
                            "data_row_count": data_row_count,
                            "column_count": column_count,
                            "header_original": json.dumps(
                                header_original, ensure_ascii=False
                            ),
                            "potential_continuation": potential_continuation,
                            "warnings": " | ".join(table_warnings),
                        })

                    page_has_text = bool(page_text.strip())
                    is_empty = (
                        not page_has_text
                        and page_table_count == 0
                        and image_count == 0
                    )
                    likely_image_only = (
                        not page_has_text
                        and page_table_count == 0
                        and image_count > 0
                    )
                    pages.append({
                        "page_number": page_number,
                        "text": page_text,
                        "char_count": len(page_text),
                        "word_count": len(page_text.split()),
                        "line_count": len(page_text.splitlines()),
                        "has_text": page_has_text,
                        "table_count": page_table_count,
                        "image_count": image_count,
                        "is_empty": is_empty,
                        "likely_image_only": likely_image_only,
                        "text_error": text_error,
                        "table_error": table_error,
                    })
        except Exception as exc:
            errors.append("PDF could not be opened or read: " + str(exc))
            pdf_info["opened"] = False

    summary = {
        "pages_processed": len(pages),
        "pages_with_text": sum(1 for page in pages if page["has_text"]),
        "table_count": len(tables),
        "tables_with_data": sum(
            1 for table in tables if table["data_row_count"] > 0
        ),
        "total_text_chars": sum(page["char_count"] for page in pages),
        "empty_pages": [
            page["page_number"] for page in pages if page["is_empty"]
        ],
        "image_only_pages": [
            page["page_number"] for page in pages if page["likely_image_only"]
        ],
    }
    has_text = summary["pages_with_text"] > 0
    total_images = sum(page["image_count"] for page in pages)
    likely_scanned = bool(not has_text and total_images > 0)

    if summary["empty_pages"]:
        for number in summary["empty_pages"]:
            warnings.append(
                "Page " + str(number) + " appears empty (no text, tables, or "
                "images)."
            )
    if summary["image_only_pages"]:
        for number in summary["image_only_pages"]:
            warnings.append(
                "Page "
                + str(number)
                + " has no extractable text but contains image data; it may be "
                "scanned/image-only. OCR is not implemented."
            )
    if not has_text:
        if likely_scanned:
            warnings.append(
                "PDF contains no extractable text and contains image data; it "
                "is likely scanned/image-only. OCR is not implemented."
            )
        else:
            warnings.append(
                "PDF contains no extractable text. It may be blank, image-only, "
                "or use an unsupported text encoding."
            )
    if pdf_info["opened"] and pdf_info["page_count"] == 0:
        warnings.append("PDF opened successfully but contains no pages.")

    if not pdf_info["file_exists"] or not pdf_info["opened"]:
        status = "failed"
    elif errors and not has_text and not tables:
        status = "failed"
    elif warnings or errors:
        status = "completed_with_warnings"
    else:
        status = "completed"

    metadata = _build_metadata(
        document=document,
        status=status,
        started_at=started_at,
        started_clock=started_clock,
        pdf_info=pdf_info,
        pages=pages,
        tables=tables,
        table_index_rows=table_index_rows,
        warnings=warnings,
        errors=errors,
        output_dir=output_dir,
    )

    try:
        _write_outputs(tmp_dir, metadata, pages, table_index_rows)
    except OSError as exc:
        _remove_path(tmp_dir)
        result = _failure_result(
            document,
            "Could not write extraction output files: " + str(exc),
            output_dir=output_dir,
        )
        return result

    publish_error = _publish_output(tmp_dir, output_dir)
    if publish_error:
        result = _failure_result(
            document,
            publish_error,
            output_dir=output_dir,
        )
        return result

    return metadata


def load_extraction(document_id, output_root=None):
    """Return ``(metadata, error)`` for a saved extraction.

    ``(None, None)`` means extraction has not been run for that document.
    """
    root = pathlib.Path(output_root) if output_root is not None else _PROCESSED_ROOT
    try:
        directory_name = _safe_document_dir(document_id)
    except ValueError as exc:
        return None, str(exc)

    metadata_path = root / directory_name / "extraction_metadata.json"
    if not metadata_path.is_file():
        return None, None
    try:
        with open(metadata_path, "r", encoding="utf-8") as handle:
            metadata = json.load(handle)
        return metadata, None
    except (OSError, ValueError) as exc:
        return None, "Could not read extraction metadata: " + str(exc)


def load_text_pages(document_id, output_root=None):
    """Return ``(pages, error)`` from the saved text.json."""
    metadata, error = load_extraction(document_id, output_root=output_root)
    if error:
        return [], error
    if metadata is None:
        return [], None
    text_path = metadata.get("outputs", {}).get("text_json", "")
    if not text_path:
        return [], "Extraction metadata does not contain a text output path."
    try:
        with open(text_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        pages = payload.get("pages", [])
        if not isinstance(pages, list):
            return [], "Extraction text output has an unexpected structure."
        return pages, None
    except (OSError, ValueError) as exc:
        return [], "Could not read extraction text: " + str(exc)


def read_table_rows(csv_path, max_rows=None):
    """Read a saved table CSV, returning ``(rows, error)``.

    The first row is the original extracted header row.  Values are returned
    as strings exactly as they appear in the CSV; pandas is not used here so
    missing cells and leading zeros are not reformatted.
    """
    if not csv_path:
        return [], "No table CSV path was provided."
    path = pathlib.Path(csv_path)
    if not path.is_file():
        return [], "Table CSV does not exist: " + str(path)
    rows = []
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            for index, row in enumerate(reader):
                rows.append(row)
                if max_rows is not None and len(rows) >= max_rows:
                    break
        return rows, None
    except (OSError, csv.Error) as exc:
        return [], "Could not read table CSV: " + str(exc)
