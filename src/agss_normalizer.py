"""
src/agss_normalizer.py
----------------------
Layout-aware normalization for AgSS crop tables.

Why this module exists
----------------------
The generic extractor in ``src/extractor.py`` preserves exactly what
pdfplumber finds.  That is the right default for auditing, but the AgSS
crop tables use merged header cells and dot-leader labels.  The generic
line-based table reader often turns one printed row into several sparse
grid columns, which makes the raw completeness score misleadingly low.

This module adds a **separate** AgSS-specific reading path:

* raw extraction remains exactly as it is;
* normalized tables are written under ``normalized/``;
* appendices, forms and summary tables are not forced into a crop schema;
* no values are invented and no crop names are renamed;
* the official ``quality/quality_report.json`` is not replaced.

The output is intended as a clean AgSS source for a future harmonization
mapping.  It does not create a fusion, and it does not modify the fusion
engine or any CPI data.

Output layout
-------------
For one document::

    data/processed/{document_id}/
        normalized/
            normalization_report.json
            normalization_summary.txt
            normalized_tables_index.csv
            tables/
                page_0024_core_4col.csv
                ...

Each normalized table has a ``Region`` and ``Crop`` column followed by the
printed measurement columns.  Missing cells stay empty.  The markers
``-``, ``*`` and similar printed markers are preserved and counted as
present, because they mean "zero/not applicable" in the source, not
"extraction failed".

Public API
----------
``normalize_document(doc, output_root=None)``
    Normalize one AgSS PDF and return the normalization report.

``load_normalization_report(document_id, output_root=None)``
    Read a previously generated normalization report.

``read_normalized_table(csv_path, max_rows=None)``
    Read one normalized CSV as a list of dictionaries.

``classify_page_text(text)``
    Classify a page before attempting a layout-specific parse.
"""

from __future__ import annotations

import csv
import json
import os
import pathlib
import re
import shutil
import uuid
from datetime import datetime, timezone

import pdfplumber

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
_DEFAULT_PROCESSED_ROOT = _PROJECT_ROOT / "data" / "processed"
_PROCESSED_ROOT = pathlib.Path(
    os.environ.get("ESS_PROCESSED_DIR", str(_DEFAULT_PROCESSED_ROOT))
).expanduser()

NORMALIZER_VERSION = "1.0.0"

KIND_CORE_4COL = "core_crop_4col"
KIND_CORE_6COL = "core_crop_6col"
KIND_SUMMARY = "summary_table"
KIND_APPENDIX = "appendix_or_form"
KIND_OTHER = "other"

KIND_LABELS = {
    KIND_CORE_4COL: "Core crop table (4 value columns)",
    KIND_CORE_6COL: "Core crop table (6 value columns)",
    KIND_SUMMARY: "Summary table (not normalized)",
    KIND_APPENDIX: "Appendix/form (not normalized)",
    KIND_OTHER: "Other page (not normalized)",
}

CORE_4_COLUMNS = [
    "Region",
    "Crop",
    "Number of Holders",
    "Area in Hectares",
    "Production in Quintals",
    "Yield (Qt/Hac)",
]

CORE_6_COLUMNS = [
    "Region",
    "Crop",
    "Area",
    "Area Standard Error",
    "Area CV (%)",
    "Production",
    "Production Standard Error",
    "Production CV (%)",
]

# Printed numeric cells and printed "no value" markers.  A marker is a real
# source value, so it is preserved and counted as present.
_VALUE_RE = re.compile(
    r"^(?:"
    r"[-–—*]+"
    r"|"
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r")$"
)

# Two or more dots, optionally separated by spaces: "Cereals........"
# and "Grain Crops. . . . . .. �." both collapse to the crop name.
_DOT_LEADER_RE = re.compile(r"(?:\s*\.\s*){2,}")
_PAGE_NUMBER_RE = re.compile(r"^\d{1,3}$")

_HEADER_TERMS = (
    "number",
    "holders",
    "area",
    "hectares",
    "production",
    "quintals",
    "yield",
    "standard",
    "error",
    "coefficient",
    "variation",
    "cv",
    "crop",
)

_HEADER_LABELS = {
    "crop",
    "crop category",
    "number of holders",
    "area in hectares",
    "production in quintals",
    "yield (qt/hac)",
    "standard error",
    "cv (%)",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now():
    return datetime.now(timezone.utc).isoformat()


def _processed_root(output_root=None):
    if output_root is not None:
        return pathlib.Path(output_root).expanduser()
    return _PROCESSED_ROOT


def _safe_document_dir(document_id):
    """Validate the document id before using it as a directory name."""
    value = str(document_id or "").strip()
    if not value:
        raise ValueError("Document ID is missing.")
    if value in (".", ".."):
        raise ValueError("Invalid document ID: " + value)
    if any(sep in value for sep in ("/", "\\", ":")):
        raise ValueError("Invalid document ID: " + value)
    if not re.match(r"^[A-Za-z0-9_.-]+$", value):
        raise ValueError("Invalid document ID: " + value)
    return value


def _clean_text(value):
    """Collapse whitespace and remove replacement/private-use characters."""
    text = "" if value is None else str(value)
    text = text.replace("\ufffd", "").replace("�", "")
    # Some ESS PDFs use bullet/leader glyphs from private-use fonts.
    text = re.sub(r"[\ue000-\uf8ff]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _clean_label(value):
    """Clean a printed crop/region label without changing its wording."""
    text = _clean_text(value)
    # The PDF uses a mix of periods, ellipses and bullet glyphs as dot leaders.
    text = text.replace("\u2026", ".")
    text = re.sub(r"[\u2022\u00b7\uf0b7\uf0d9]", "", text)
    text = _DOT_LEADER_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-–—")
    return text


def _clean_value(value):
    """Clean a printed cell value while preserving its original form."""
    return _clean_text(value).strip()


def _is_value_token(value):
    text = _clean_value(value)
    return bool(text) and bool(_VALUE_RE.match(text))


def _line_text(line):
    return " ".join(str(word.get("text", "")) for word in line["words"])


def _line_low(line):
    return _clean_text(_line_text(line)).casefold()


def _group_lines(words, tolerance=2.5):
    """Group pdfplumber words into visual text lines by vertical position."""
    groups = []
    for word in sorted(
        words,
        key=lambda item: (float(item.get("top", 0.0)), float(item.get("x0", 0.0))),
    ):
        top = float(word.get("top", 0.0))
        placed = False
        for group in groups:
            if abs(float(group["top"]) - top) <= tolerance:
                group["words"].append(word)
                group["top"] = min(float(group["top"]), top)
                placed = True
                break
        if not placed:
            groups.append({"top": top, "words": [word]})
    for group in groups:
        group["words"].sort(key=lambda item: float(item.get("x0", 0.0)))
    return sorted(groups, key=lambda item: float(item["top"]))


def _classify_reason(kind):
    if kind == KIND_SUMMARY:
        return (
            "Summary table uses a different layout; raw extraction remains "
            "available and was not coerced into the core crop schema."
        )
    if kind == KIND_APPENDIX:
        return (
            "Appendix or form page; it is not a core crop table, so it was "
            "left unchanged in the raw extraction."
        )
    return (
        "Page is not a core AgSS crop table; raw extraction remains "
        "available and was not changed."
    )


# ---------------------------------------------------------------------------
# Page classification and layout discovery
# ---------------------------------------------------------------------------

def classify_page_text(text):
    """Classify one page from its extracted text.

    The order matters: appendices/forms must be excluded before the
    crop-table checks, because some forms also contain the word "Crop".
    """
    low = _clean_text(text).casefold()
    if not low:
        return KIND_OTHER

    # Front-matter lists mention many table titles and crop names.  They are
    # not statistical tables, even when the words look similar.
    if (
        "list of tables" in low
        or "table of contents" in low
        or "list of figures" in low
    ):
        return KIND_OTHER

    if "form ag.s.s" in low or "form agss" in low:
        return KIND_APPENDIX
    if "questionnaire" in low:
        return KIND_APPENDIX
    if "appendix" in low:
        return KIND_APPENDIX

    lines = [line.strip().casefold() for line in text.splitlines() if line.strip()]

    has_holders = "holders" in low
    has_standard_error = "standard error" in low
    has_cv = "cv" in low or "coefficient of variation" in low
    has_production = "production" in low
    has_six_col_title = any(
        line.startswith("estimate of holders") for line in lines
    )

    # Six-value-column AgSS tables: Area/SE/CV and Production/SE/CV.
    # Requiring the printed title and "holders" avoids matching the appendix
    # pages that explain standard errors and coefficients of variation.
    if (
        has_six_col_title
        and has_holders
        and has_standard_error
        and has_cv
        and has_production
    ):
        return KIND_CORE_6COL

    has_four_col_header = all(
        term in low for term in ("holders", "hectares", "quintals", "yield")
    )
    has_private_holdings = "private peasant holdings" in low
    has_four_col_title = any(
        line.startswith("table") and "area, production and yield" in line
        for line in lines
    )
    has_distribution = (
        "distribution" in low or "% distribution" in low or "percent distribution" in low
    )

    # Core regional crop tables: Number of Holders / Area / Production /
    # Yield, with a table title and "Private Peasant Holdings".  The national
    # Table 4 has a similar title but adds percentage-distribution columns;
    # that is a summary table, not a 4-column core table.
    if (
        has_four_col_header
        and has_private_holdings
        and has_four_col_title
        and not has_distribution
    ):
        return KIND_CORE_4COL

    if (
        "table" in low
        and "area" in low
        and "production" in low
        and (
            has_distribution
            or "change" in low
            or "%" in low
            or "region" in low
        )
    ):
        return KIND_SUMMARY
    return KIND_OTHER


def _find_body_start(lines):
    """Find the first printed crop row (normally 'Grain Crops')."""
    for line in lines:
        low = _line_low(line)
        if "grain crops" in low:
            return float(line["top"])
        if re.search(r"\bcereals\b", low) and _is_value_token(
            _line_text(line).split()[-1] if _line_text(line).split() else ""
        ):
            return float(line["top"])

    # Conservative fallback for a page where the first row is not labelled
    # "Grain Crops".  Require at least two printed values and some label
    # text to the left of the value area.
    for line in lines:
        if float(line["top"]) < 80.0:
            continue
        value_words = [
            word
            for word in line["words"]
            if _is_value_token(word.get("text", ""))
            and float(word.get("x0", 0.0)) > 150.0
        ]
        label_words = [
            word
            for word in line["words"]
            if float(word.get("x1", 0.0)) < 200.0
            and _clean_text(word.get("text", ""))
        ]
        if len(value_words) >= 2 and label_words:
            return float(line["top"])
    return None


def _find_header_start(lines, body_start):
    """Find the top of the header block immediately above the first row."""
    before = [
        line for line in lines if float(line["top"]) < body_start - 0.1
    ]
    window = [
        line
        for line in before
        if body_start - float(line["top"]) <= 35.0
    ]
    if not window:
        return body_start
    window.sort(key=lambda line: float(line["top"]))
    included = [window[-1]]
    for line in reversed(window[:-1]):
        gap = float(included[0]["top"]) - float(line["top"])
        if gap <= 8.0:
            included.insert(0, line)
        else:
            break
    return float(included[0]["top"])


def _find_region(lines, header_start, body_start):
    """Take the last non-title page heading before the header block."""
    candidates = [
        line for line in lines if float(line["top"]) < header_start - 0.1
    ]
    for line in reversed(candidates):
        text = _clean_text(_line_text(line))
        low = text.casefold()
        if not text or _PAGE_NUMBER_RE.match(text):
            continue
        if low.startswith("table") or low.startswith("estimate of holders"):
            continue
        if low.startswith("for crops") or low.startswith("for 2021"):
            continue
        if "meher season" in low or "private peasant holdings" in low:
            continue
        if low in ("for", "and"):
            continue
        return _clean_label(text)
    return ""


def _find_title(lines, header_start, region):
    """Join the table title lines above the region heading."""
    candidates = [
        line for line in lines if float(line["top"]) < header_start - 0.1
    ]
    if not candidates:
        return ""
    region_low = (region or "").casefold()
    by_top = lines
    region_top = None
    if region_low:
        for line in by_top:
            if _clean_text(_line_text(line)).casefold() == region_low:
                region_top = float(line["top"])
                break
    title_lines = []
    started = False
    for line in candidates:
        text = _clean_text(_line_text(line))
        low = text.casefold()
        if region_top is not None and float(line["top"]) >= region_top - 0.1:
            break
        if not started:
            if low.startswith("table") or low.startswith("estimate of holders"):
                started = True
            else:
                continue
        title_lines.append(text)
    return _clean_text(" ".join(title_lines))


def _header_text(lines, header_start, body_start):
    header_lines = [
        _clean_text(_line_text(line))
        for line in lines
        if header_start - 0.1 <= float(line["top"]) < body_start - 0.1
    ]
    return _clean_text(" ".join(header_lines))


def _is_stop_line(text):
    low = _clean_text(text).casefold()
    if not low:
        return False
    if _PAGE_NUMBER_RE.match(_clean_text(text)):
        return True
    if "number of trees harvested" in low:
        return True
    if "production in quintals" in low and "yield" in low:
        return True
    if low.startswith("remark") or "remark:" in low:
        return True
    if low.startswith("source:") or low.startswith("note:"):
        return True
    if low.startswith("appendix"):
        return True
    return False


def _find_body_end(lines, start_index):
    for index in range(start_index + 1, len(lines)):
        if _is_stop_line(_line_text(lines[index])):
            return index
    return len(lines)


def _cluster_value_words(lines, start_index, end_index, expected_count):
    """Cluster printed values into the expected number of right-aligned columns."""
    candidates = []
    for line in lines[start_index:end_index]:
        for word in line["words"]:
            if not _is_value_token(word.get("text", "")):
                continue
            if float(word.get("x0", 0.0)) <= 150.0:
                continue
            candidates.append(word)

    if not candidates:
        return []

    clusters = []
    for word in sorted(candidates, key=lambda item: float(item.get("x1", 0.0))):
        x1 = float(word.get("x1", 0.0))
        if not clusters or abs(x1 - clusters[-1]["last"]) > 8.0:
            clusters.append({"xs": [x1], "words": [word], "last": x1})
        else:
            clusters[-1]["xs"].append(x1)
            clusters[-1]["words"].append(word)
            clusters[-1]["last"] = x1

    max_count = max(len(cluster["words"]) for cluster in clusters)
    min_count = max(4, int(max_count * 0.10))
    clusters = [
        cluster for cluster in clusters if len(cluster["words"]) >= min_count
    ]
    if len(clusters) > expected_count:
        clusters = sorted(
            clusters, key=lambda cluster: len(cluster["words"]), reverse=True
        )[:expected_count]
    clusters = sorted(clusters, key=lambda cluster: sum(cluster["xs"]) / len(cluster["xs"]))

    if len(clusters) != expected_count:
        return []
    return clusters


def _column_bounds(centers):
    bounds = []
    for index, center in enumerate(centers):
        left = (
            (centers[index - 1] + center) / 2.0
            if index > 0
            else center - 60.0
        )
        right = (
            (center + centers[index + 1]) / 2.0
            if index + 1 < len(centers)
            else center + 60.0
        )
        bounds.append((left, right))
    return bounds


def _assign_column(x1, bounds):
    for index, (left, right) in enumerate(bounds):
        if left <= x1 <= right:
            return index
    return None


# ---------------------------------------------------------------------------
# Core table parser
# ---------------------------------------------------------------------------

def _parse_core_page(page, page_number, kind):
    """Parse one core crop page.  Returns ``(table_dict, rows, error)``."""
    expected_count = 6 if kind == KIND_CORE_6COL else 4
    columns = CORE_6_COLUMNS if expected_count == 6 else CORE_4_COLUMNS

    try:
        text = page.extract_text() or ""
        words = page.extract_words() or []
    except Exception as exc:  # keep one bad page from stopping the document
        return None, [], "Could not read page words/text: " + str(exc)

    if not text.strip():
        return None, [], "Page has no extractable text."
    if not words:
        return None, [], "Page has no extractable words."

    lines = _group_lines(words)
    body_start = _find_body_start(lines)
    if body_start is None:
        return None, [], "Could not locate the first printed crop row."

    start_index = next(
        (
            index
            for index, line in enumerate(lines)
            if float(line["top"]) >= body_start - 0.1
        ),
        None,
    )
    if start_index is None:
        return None, [], "Could not align the first crop row with page lines."

    end_index = _find_body_end(lines, start_index)
    clusters = _cluster_value_words(
        lines, start_index, end_index, expected_count
    )
    if len(clusters) != expected_count:
        return (
            None,
            [],
            "Expected "
            + str(expected_count)
            + " value columns but detected "
            + str(len(clusters))
            + ".",
        )

    centers = [sum(cluster["xs"]) / len(cluster["xs"]) for cluster in clusters]
    bounds = _column_bounds(centers)
    first_column_word = clusters[0]["words"][0]
    # Use the left edge of the first printed value, not the cluster centre.
    # In 6-column tables the first value starts further left than the other
    # five, so a centre-based cutoff would put the first value in the label.
    first_value_x0 = min(float(word.get("x0", 0.0)) for word in clusters[0]["words"])
    label_cutoff = first_value_x0 - 5.0

    header_start = _find_header_start(lines, body_start)
    region = _find_region(lines, header_start, body_start)
    title = _find_title(lines, header_start, region)
    header_text = _header_text(lines, header_start, body_start)

    rows = []
    skipped_no_label = 0
    skipped_values = 0

    for line in lines[start_index:end_index]:
        line_text = _clean_text(_line_text(line))
        if not line_text or _is_stop_line(line_text):
            break

        label_words = []
        values = [""] * expected_count
        for word in line["words"]:
            token = _clean_value(word.get("text", ""))
            if not token:
                continue
            x1 = float(word.get("x1", 0.0))
            if x1 <= label_cutoff:
                label_words.append(token)
                continue
            column_index = _assign_column(x1, bounds)
            if column_index is None:
                # A value can sit slightly outside a midpoint boundary.  Attach
                # it to the nearest printed column only when it is clearly close.
                distances = [abs(x1 - center) for center in centers]
                nearest = min(range(len(distances)), key=lambda i: distances[i])
                if distances[nearest] <= 60.0:
                    column_index = nearest
            if column_index is None:
                skipped_values += 1
                continue
            if values[column_index]:
                values[column_index] += " " + token
            else:
                values[column_index] = token

        label = _clean_label(" ".join(label_words))
        if not label:
            skipped_no_label += 1
            continue
        if label.casefold() in _HEADER_LABELS:
            continue
        if not any(values):
            # A label-only line is normally a note or a wrapped heading.  It is
            # not safe to turn it into a data row with four invented blanks.
            skipped_no_label += 1
            continue

        rows.append([region, label] + values)

    if not rows:
        return None, [], "No crop rows could be read from this page."

    value_cells = len(rows) * expected_count
    missing_cells = sum(
        1 for row in rows for value in row[2:] if not str(value).strip()
    )
    completeness = round(
        100.0 * (value_cells - missing_cells) / value_cells, 2
    )

    table = {
        "page_number": page_number,
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "region": region,
        "table_title": title,
        "header_text": header_text,
        "columns": columns,
        "value_column_count": expected_count,
        "row_count": len(rows),
        "column_count": len(columns),
        "value_cells": value_cells,
        "missing_cells": missing_cells,
        "completeness_pct": completeness,
        "normalization_rule": (
            "Word-position columns; first crop row located from the printed "
            "'Grain Crops' label; stop at the Enset sub-table, remark, source "
            "or page footer; printed -, * and similar markers counted as "
            "present."
        ),
    }
    if skipped_no_label or skipped_values:
        table["skipped_line_count"] = skipped_no_label + skipped_values
    return table, rows, None


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False, default=str)
        handle.write("\n")


def _write_csv(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        writer.writerows(rows)


def _write_table_csv(path, columns, rows):
    _write_csv(path, columns, rows)


def _write_index_csv(path, tables):
    columns = [
        "page_number",
        "kind",
        "region",
        "table_title",
        "row_count",
        "column_count",
        "value_cells",
        "missing_cells",
        "completeness_pct",
        "csv_file",
    ]
    rows = []
    for table in tables:
        rows.append([
            table.get("page_number", ""),
            table.get("kind", ""),
            table.get("region", ""),
            table.get("table_title", ""),
            table.get("row_count", 0),
            table.get("column_count", 0),
            table.get("value_cells", 0),
            table.get("missing_cells", 0),
            table.get("completeness_pct", ""),
            table.get("csv_file", ""),
        ])
    _write_csv(path, columns, rows)


def _summary_text(report):
    summary = report.get("summary", {})
    raw = report.get("raw_quality_reference") or {}
    by_kind = summary.get("pages_by_kind", {})
    lines = [
        "AgSS layout-aware normalization",
        "================================",
        "",
        "Generated: " + str(report.get("generated_at", "")),
        "Document: " + str(report.get("document", {}).get("filename", "")),
        "Source PDF: " + str(report.get("source", {}).get("pdf_path", "")),
        "Status: " + str(report.get("status", "")),
        "",
        "Raw extraction: untouched",
        "Official raw quality report: "
        + str(raw.get("overall_status", "not available"))
        + " ("
        + (
            str(raw.get("completeness_pct")) + "%"
            if raw.get("completeness_pct") is not None
            else "N/A"
        )
        + " completeness)",
        "",
        "Normalized core crop tables: "
        + str(summary.get("core_tables_normalized", 0))
        + " of "
        + str(summary.get("core_tables_detected", 0)),
        "Core crop rows: " + str(summary.get("core_rows", 0)),
        "Core value cells: " + str(summary.get("core_value_cells", 0)),
        "Core missing cells: " + str(summary.get("core_missing_cells", 0)),
        "Core completeness: "
        + (
            str(summary.get("core_completeness_pct")) + "%"
            if summary.get("core_completeness_pct") is not None
            else "N/A"
        ),
        "",
        "Pages by classification:",
    ]
    for kind in (
        KIND_CORE_4COL,
        KIND_CORE_6COL,
        KIND_SUMMARY,
        KIND_APPENDIX,
        KIND_OTHER,
    ):
        lines.append(
            "  - " + KIND_LABELS[kind] + ": " + str(by_kind.get(kind, 0))
        )
    lines.extend([
        "",
        "The normalized completeness figure covers only the core crop-table "
        "value cells. It is not the official quality status and does not "
        "replace quality/quality_report.json.",
        "",
        "No values were invented. Crop labels were not renamed. Missing cells "
        "remain empty. The printed markers -, * and similar markers are "
        "preserved and counted as present.",
        "",
    ])
    if report.get("warnings"):
        lines.append("Warnings:")
        for warning in report["warnings"]:
            lines.append("  - " + str(warning))
        lines.append("")
    if report.get("errors"):
        lines.append("Errors:")
        for error in report["errors"]:
            lines.append("  - " + str(error))
        lines.append("")
    return "\n".join(lines)


def _read_json(path):
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload, None
    except (OSError, ValueError) as exc:
        return None, str(exc)


def _publish_normalized(tmp_normalized, target_normalized):
    """Replace only the normalized folder, never the raw extraction folder."""
    target_normalized.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    try:
        if target_normalized.exists():
            backup = target_normalized.parent / (
                ".normalized.backup-" + uuid.uuid4().hex[:8]
            )
            target_normalized.rename(backup)
        tmp_normalized.rename(target_normalized)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
    except OSError:
        if backup is not None and backup.exists() and not target_normalized.exists():
            try:
                backup.rename(target_normalized)
            except OSError:
                pass
        raise


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def normalize_document(doc, output_root=None):
    """Normalize one AgSS PDF into a separate ``normalized/`` folder.

    Parameters
    ----------
    doc:
        Registry-style document dictionary.  Must contain ``id`` (or
        ``doc_id``), ``dataset`` and ``disk_path``.
    output_root:
        Optional override for the processed-output root (used in tests).

    Returns
    -------
    dict
        The normalization report.  The report is also written to
        ``normalized/normalization_report.json``.

    Raises
    ------
    ValueError
        For a non-AgSS document or an invalid document id.
    FileNotFoundError
        When the registered PDF path does not exist.
    """
    doc = doc or {}
    document_id = doc.get("id") or doc.get("doc_id")
    if not document_id:
        raise ValueError("Document ID is missing.")
    safe_document_id = _safe_document_dir(document_id)

    dataset = str(doc.get("dataset", "")).strip()
    if dataset.casefold() != "agss":
        raise ValueError(
            "AgSS normalizer only accepts AgSS documents; got dataset "
            + repr(dataset)
            + "."
        )

    pdf_path_value = str(doc.get("disk_path", "")).strip()
    if not pdf_path_value:
        raise FileNotFoundError("PDF path is missing from the document registry.")
    pdf_path = pathlib.Path(pdf_path_value).expanduser()
    if not pdf_path.is_absolute():
        pdf_path = (_PROJECT_ROOT / pdf_path).resolve()
    if not pdf_path.exists() or not pdf_path.is_file():
        raise FileNotFoundError("PDF file does not exist: " + str(pdf_path))

    root = _processed_root(output_root)
    output_dir = root / safe_document_id
    target_normalized = output_dir / "normalized"
    tmp_dir = root / (
        "." + safe_document_id + ".normalized.tmp-" + uuid.uuid4().hex[:8]
    )
    tmp_normalized = tmp_dir / "normalized"
    tmp_tables = tmp_normalized / "tables"

    report_path = target_normalized / "normalization_report.json"
    summary_path = target_normalized / "normalization_summary.txt"
    index_path = target_normalized / "normalized_tables_index.csv"

    raw_metadata_path = output_dir / "extraction_metadata.json"
    raw_quality_path = output_dir / "quality" / "quality_report.json"

    raw_quality_reference = None
    if raw_quality_path.is_file():
        raw_report, raw_error = _read_json(raw_quality_path)
        if raw_error:
            raw_quality_reference = {
                "available": False,
                "path": str(raw_quality_path),
                "error": raw_error,
            }
        elif isinstance(raw_report, dict):
            indicators = raw_report.get("quality_indicators", {}) or {}
            raw_quality_reference = {
                "available": True,
                "path": str(raw_quality_path),
                "overall_status": raw_report.get("overall_status", ""),
                "completeness_pct": indicators.get("completeness_pct"),
                "total_issue_count": indicators.get("total_issue_count"),
                "assessed_at": raw_report.get("assessed_at", ""),
                "note": (
                    "Official generic-grid quality report. It is not modified "
                    "by this normalizer."
                ),
            }
    else:
        raw_quality_reference = {
            "available": False,
            "path": str(raw_quality_path),
            "note": "No raw quality report exists yet.",
        }

    pages_processed = 0
    pages_with_text = 0
    pages_by_kind = {kind: 0 for kind in KIND_LABELS}
    tables = []
    rows_by_page = {}
    not_normalized_pages = []
    warnings = []
    errors = []
    core_detected = 0
    core_normalized = 0
    core_failed = 0

    try:
        root.mkdir(parents=True, exist_ok=True)
        tmp_tables.mkdir(parents=True, exist_ok=False)

        with pdfplumber.open(str(pdf_path)) as pdf:
            for page_number, page in enumerate(pdf.pages, start=1):
                pages_processed += 1
                try:
                    page_text = page.extract_text() or ""
                except Exception as exc:
                    page_text = ""
                    warnings.append(
                        "Page " + str(page_number) + " text extraction failed: "
                        + str(exc)
                    )
                if page_text.strip():
                    pages_with_text += 1

                kind = classify_page_text(page_text)
                pages_by_kind[kind] = pages_by_kind.get(kind, 0) + 1

                if kind not in (KIND_CORE_4COL, KIND_CORE_6COL):
                    not_normalized_pages.append({
                        "page_number": page_number,
                        "kind": kind,
                        "kind_label": KIND_LABELS.get(kind, kind),
                        "reason": _classify_reason(kind),
                    })
                    continue

                core_detected += 1
                table, rows, error = _parse_core_page(
                    page, page_number, kind
                )
                if error or table is None:
                    core_failed += 1
                    warnings.append(
                        "Page " + str(page_number) + " core table was not "
                        "normalized: " + str(error or "unknown parse error")
                    )
                    not_normalized_pages.append({
                        "page_number": page_number,
                        "kind": kind,
                        "kind_label": KIND_LABELS.get(kind, kind),
                        "reason": "Core page detected but not normalized: "
                        + str(error or "unknown parse error"),
                    })
                    continue

                csv_rel = pathlib.Path("tables") / (
                    "page_"
                    + str(page_number).zfill(4)
                    + "_"
                    + ("6col" if kind == KIND_CORE_6COL else "4col")
                    + ".csv"
                )
                csv_path = target_normalized / csv_rel
                table["csv_file"] = csv_rel.as_posix()
                table["csv_path"] = str(csv_path)
                _write_table_csv(
                    tmp_normalized / csv_rel,
                    table["columns"],
                    rows,
                )
                tables.append(table)
                rows_by_page[page_number] = rows
                core_normalized += 1

        if not tables:
            errors.append(
                "No core AgSS crop tables were normalized. The raw extraction "
                "was left unchanged."
            )

        core_value_cells = sum(table["value_cells"] for table in tables)
        core_missing_cells = sum(table["missing_cells"] for table in tables)
        core_rows = sum(table["row_count"] for table in tables)
        core_completeness = (
            round(
                100.0
                * (core_value_cells - core_missing_cells)
                / core_value_cells,
                2,
            )
            if core_value_cells
            else None
        )

        if errors:
            status = "failed"
        elif not tables:
            status = "no_core_tables"
        elif core_failed:
            status = "completed_with_warnings"
        else:
            status = "completed"

        extraction_meta = None
        if raw_metadata_path.is_file():
            extraction_meta, meta_error = _read_json(raw_metadata_path)
            if meta_error:
                warnings.append(
                    "Could not read raw extraction metadata: " + meta_error
                )
        else:
            warnings.append(
                "Raw extraction metadata was not found next to the normalized "
                "output. The normalizer does not require it, but provenance "
                "will be incomplete."
            )

        report = {
            "normalizer_version": NORMALIZER_VERSION,
            "status": status,
            "generated_at": _now(),
            "document": {
                "id": document_id,
                "dataset": dataset,
                "filename": doc.get("filename") or doc.get("name", ""),
                "name": doc.get("name", ""),
                "year": doc.get("year"),
                "period": doc.get("period"),
                "disk_path": str(pdf_path),
            },
            "source": {
                "pdf_path": str(pdf_path),
                "raw_extraction_metadata": (
                    str(raw_metadata_path)
                    if raw_metadata_path.is_file()
                    else ""
                ),
                "raw_quality_report": (
                    str(raw_quality_path) if raw_quality_path.is_file() else ""
                ),
                "raw_extraction_status": (
                    extraction_meta.get("status", "")
                    if isinstance(extraction_meta, dict)
                    else ""
                ),
            },
            "method": {
                "description": (
                    "Layout-aware reading of AgSS core crop tables using "
                    "pdfplumber word positions. Raw table CSVs and the official "
                    "quality report are not modified."
                ),
                "scope": (
                    "Core 4-column and 6-column crop tables only. Summary "
                    "tables, appendices and forms are classified separately."
                ),
                "missing_policy": (
                    "Only truly absent cells count as missing. Printed markers "
                    "such as -, * and similar are preserved and counted as "
                    "present."
                ),
                "region_policy": (
                    "Page heading is copied to every row as the Region column; "
                    "the printed crop label is preserved."
                ),
                "fusion_policy": (
                    "This normalizer does not create or authorize a fusion. It "
                    "does not modify fusion configuration or the fusion engine."
                ),
            },
            "summary": {
                "pages_processed": pages_processed,
                "pages_with_text": pages_with_text,
                "pages_by_kind": pages_by_kind,
                "core_tables_detected": core_detected,
                "core_tables_normalized": core_normalized,
                "core_tables_failed": core_failed,
                "core_rows": core_rows,
                "core_value_cells": core_value_cells,
                "core_missing_cells": core_missing_cells,
                "core_completeness_pct": core_completeness,
                "not_normalized_page_count": len(not_normalized_pages),
            },
            "tables": tables,
            "not_normalized_pages": not_normalized_pages,
            "raw_quality_reference": raw_quality_reference,
            "warnings": warnings,
            "errors": errors,
            "outputs": {
                "normalized_dir": str(target_normalized),
                "tables_dir": str(target_normalized / "tables"),
                "report_json": str(report_path),
                "tables_index_csv": str(index_path),
                "summary_txt": str(summary_path),
            },
        }

        _write_index_csv(tmp_normalized / "normalized_tables_index.csv", tables)
        _write_json(tmp_normalized / "normalization_report.json", report)
        (tmp_normalized / "normalization_summary.txt").write_text(
            _summary_text(report), encoding="utf-8"
        )

        _publish_normalized(tmp_normalized, target_normalized)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return report


def load_normalization_report(document_id, output_root=None):
    """Load a saved normalization report.

    Returns ``(report, error)``.  ``(None, None)`` means the normalizer has
    not been run for that document.
    """
    root = _processed_root(output_root)
    try:
        dir_name = _safe_document_dir(document_id)
    except ValueError as exc:
        return None, str(exc)
    path = root / dir_name / "normalized" / "normalization_report.json"
    if not path.is_file():
        return None, None
    report, error = _read_json(path)
    if error:
        return None, "Could not read normalization report: " + error
    if not isinstance(report, dict):
        return None, "Normalization report has an unexpected structure."
    return report, None


def read_normalized_table(csv_path, max_rows=None):
    """Read one normalized table CSV as a list of dictionaries."""
    path = pathlib.Path(csv_path)
    if not path.is_file():
        return []
    with open(str(path), "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = []
        for index, row in enumerate(reader):
            if max_rows is not None and index >= max_rows:
                break
            rows.append(dict(row))
    return rows
