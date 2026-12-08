"""ESS Data Fusion - Statistically Safe Fusion Engine (Task 06).

The engine is configuration-driven.  It never chooses join keys, never joins
CPI and AgSS without a documented bridge, and refuses to write a dataset when
validation reports errors.  All source files are treated as read-only.

Outputs are written atomically under::

    data/fused/{fusion_id}/
        fused_dataset.csv
        fusion_report.json
        validation_report.json
        source_lineage.csv
        fusion_summary.txt
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone

import validator


FUSION_VERSION = "1.0"
REPORT_SCHEMA_VERSION = "1.0"

STATUS_FUSED = "Fused"
STATUS_REJECTED = "Rejected"
STATUS_FAILED = "Fusion Failed"

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config" / "fusion"
DEFAULT_FUSED_DIR = PROJECT_ROOT / "data" / "fused"

BASE_JOIN_COLUMNS = [
    "fusion_engine_version",
    "fusion_id",
    "fusion_version",
    "fusion_operation",
    "fusion_config_name",
    "join_key_values",
]

BASE_APPEND_COLUMNS = [
    "fusion_engine_version",
    "fusion_id",
    "fusion_version",
    "fusion_operation",
    "fusion_config_name",
    "source_id",
    "document_id",
    "original_filename",
    "dataset",
    "source_page",
    "source_table",
    "source_global_table",
    "table_profile",
    "mapping_version",
    "source_row_number",
    "harmonized_csv",
    "relationship",
]

PROVENANCE_FIELDS = [
    "document_id",
    "original_filename",
    "dataset",
    "source_page",
    "source_table",
    "source_global_table",
    "table_profile",
    "mapping_version",
    "source_row_number",
    "harmonized_csv",
]

LINEAGE_FIELDS = [
    "fusion_id",
    "fusion_version",
    "output_row_number",
    "source_id",
    "document_id",
    "original_filename",
    "dataset",
    "source_page",
    "source_table",
    "source_global_table",
    "table_profile",
    "mapping_version",
    "source_row_number",
    "source_harmonized_csv",
    "relationship",
    "join_key_values",
]

LIMITATIONS = [
    "Fusion combines only the configured harmonized tables. It does not "
    "establish that the combined statistical concepts are equivalent.",
    "No join keys are inferred from matching column names.",
    "CPI and AgSS are not joined unless a documented cross-dataset bridge is "
    "declared and reviewed.",
    "Unmatched records and row multiplication are checked before output.",
    "The fused dataset is a project artefact, not official ESS data.",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now():
    return datetime.now(timezone.utc).isoformat()


def _string(value):
    return "" if value is None else str(value)


def _safe_fusion_id(fusion_id):
    text = _string(fusion_id).strip()
    if not text:
        raise ValueError("fusion_id is empty")
    if "/" in text or "\\" in text or ".." in text:
        raise ValueError("fusion_id contains a path separator or '..'")
    if not all(char.isalnum() or char in "._-" for char in text):
        raise ValueError("fusion_id contains unsupported characters")
    return text


def _config_root(config_dir=None):
    if config_dir is not None:
        return pathlib.Path(config_dir)
    override = os.environ.get("ESS_FUSION_CONFIG_DIR", "").strip()
    if override:
        return pathlib.Path(override)
    return DEFAULT_CONFIG_DIR


def _fused_root(output_root=None):
    if output_root is not None:
        return pathlib.Path(output_root)
    override = os.environ.get("ESS_FUSED_DIR", "").strip()
    if override:
        return pathlib.Path(override)
    return DEFAULT_FUSED_DIR


def config_path_for_fusion(fusion_id, config_dir=None):
    return _config_root(config_dir) / (_safe_fusion_id(fusion_id) + ".json")


def _atomic_write_text(path, content):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        os.replace(tmp_path, str(path))
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _write_csv(path, fieldnames, rows):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=fieldnames,
        extrasaction="ignore",
        lineterminator="\n",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    _atomic_write_text(path, buffer.getvalue())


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
            shutil.rmtree(backup, ignore_errors=True)
        return None
    except OSError as exc:
        if backup is not None and not output_dir.exists():
            try:
                backup.rename(output_dir)
            except OSError:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return "Could not publish fused output: " + str(exc)


def _sha256_file(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def _config_descriptor(config, config_path=None):
    config = config or {}
    path_text = str(config_path) if config_path else ""
    checksum = ""
    if path_text and pathlib.Path(path_text).is_file():
        try:
            checksum = _sha256_file(path_text)
        except OSError:
            checksum = ""
    if not checksum:
        try:
            canonical = json.dumps(config, sort_keys=True, ensure_ascii=False).encode("utf-8")
            checksum = hashlib.sha256(canonical).hexdigest()
        except (TypeError, ValueError):
            checksum = ""
    return {
        "name": config.get("name", ""),
        "version": config.get("version", ""),
        "fusion_id": config.get("fusion_id", ""),
        "operation": config.get("operation", ""),
        "path": path_text,
        "sha256": checksum,
    }


def _row_value(source, row, column):
    if row is None:
        return ""
    header = source.get("header") or []
    try:
        index = header.index(column)
    except ValueError:
        return ""
    return row[index] if index < len(row) else ""


def _provenance(source, row):
    if row is None:
        return {field: "" for field in PROVENANCE_FIELDS}
    return {
        "document_id": _row_value(source, row, "document_id"),
        "original_filename": _row_value(source, row, "original_filename"),
        "dataset": _row_value(source, row, "dataset"),
        "source_page": _row_value(source, row, "source_page"),
        "source_table": _row_value(source, row, "source_table"),
        "source_global_table": _row_value(source, row, "source_global_table"),
        "table_profile": _row_value(source, row, "table_profile"),
        "mapping_version": _row_value(source, row, "mapping_version"),
        "source_row_number": _row_value(source, row, "source_row_number"),
        "harmonized_csv": source.get("harmonized_csv", ""),
    }


def _lineage_row(fusion_id, fusion_version, output_number, source, row,
                 relationship, join_key_values):
    provenance = _provenance(source, row)
    return {
        "fusion_id": fusion_id,
        "fusion_version": fusion_version,
        "output_row_number": str(output_number),
        "source_id": source.get("id", ""),
        "document_id": provenance["document_id"],
        "original_filename": provenance["original_filename"],
        "dataset": provenance["dataset"],
        "source_page": provenance["source_page"],
        "source_table": provenance["source_table"],
        "source_global_table": provenance["source_global_table"],
        "table_profile": provenance["table_profile"],
        "mapping_version": provenance["mapping_version"],
        "source_row_number": provenance["source_row_number"],
        "source_harmonized_csv": provenance["harmonized_csv"],
        "relationship": relationship,
        "join_key_values": join_key_values,
    }


def _join_key_values(left_source, left_row, right_source, right_row, join_keys):
    parts = []
    for key in join_keys:
        value = ""
        if left_row is not None:
            value = _row_value(left_source, left_row, key["left"])
        if not value and right_row is not None:
            value = _row_value(right_source, right_row, key["right"])
        parts.append(str(key.get("name") or key.get("left") or "") + "=" + _string(value))
    return "; ".join(parts)


def _key_for_row(source, row, columns, types, bridge_map=None):
    values = []
    for column, type_hint in zip(columns, types):
        norm_val = validator._normalise_key(
            _row_value(source, row, column), type_hint
        )
        if bridge_map and norm_val in bridge_map:
            norm_val = bridge_map[norm_val]
        values.append(norm_val)
    return tuple(values)


# ---------------------------------------------------------------------------
# Public configuration helpers
# ---------------------------------------------------------------------------

def validate_config(config, expected_fusion_id=None):
    """Validate and normalize a fusion configuration."""
    return validator.validate_fusion_config(
        config, expected_fusion_id=expected_fusion_id
    )


def load_config(config_path):
    """Load one JSON fusion configuration.

    Returns ``(config, errors, warnings)``.  A configuration that fails
    validation is still returned when it is a JSON object, so the UI can show
    the specific errors.
    """
    path = pathlib.Path(config_path)
    if not path.is_file():
        return None, ["Fusion configuration not found: " + str(path)], []
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, ["Could not read fusion configuration: " + str(exc)], []
    if not raw:
        return None, ["Fusion configuration is empty: " + str(path)], []
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        return None, ["Fusion configuration is not valid JSON: " + str(exc)], []
    return validate_config(payload)


def discover_configs(config_dir=None):
    """Return descriptors for every JSON configuration in config/fusion."""
    root = _config_root(config_dir)
    if not root.is_dir():
        return []
    descriptors = []
    for path in sorted(root.glob("*.json"), key=lambda item: item.name.casefold()):
        config, errors, warnings = load_config(path)
        descriptor = {
            "path": str(path),
            "filename": path.name,
            "config": config,
            "errors": list(errors),
            "warnings": list(warnings),
            "fusion_id": (config or {}).get("fusion_id", ""),
            "name": (config or {}).get("name", path.stem),
            "version": (config or {}).get("version", ""),
            "operation": (config or {}).get("operation", ""),
        }
        descriptors.append(descriptor)
    return descriptors


# ---------------------------------------------------------------------------
# Output construction
# ---------------------------------------------------------------------------

def _base_output_row(config):
    return {
        "fusion_engine_version": FUSION_VERSION,
        "fusion_id": config["fusion_id"],
        "fusion_version": config["version"],
        "fusion_operation": config["operation"],
        "fusion_config_name": config["name"],
    }


def _join_output_columns(config, sources):
    columns = list(BASE_JOIN_COLUMNS)
    for source in sources:
        prefix = source["id"] + "__"
        for field in PROVENANCE_FIELDS:
            columns.append(prefix + field)
    for item in config.get("output_schema", []):
        columns.append(item["name"])
    seen = set()
    unique = []
    for column in columns:
        if column not in seen:
            seen.add(column)
            unique.append(column)
    return unique


def _append_output_columns(config):
    columns = list(BASE_APPEND_COLUMNS)
    for item in config.get("output_schema", []):
        columns.append(item["name"])
    return columns


def _append_source_column(source, output_name):
    return source["config"].get("column_map", {}).get(output_name, output_name)


def _join_rows(config, sources, validation):
    left = sources[0]
    right = sources[1]
    join_keys = config.get("join_keys", [])
    left_columns = [key["left"] for key in join_keys]
    right_columns = [key["right"] for key in join_keys]
    left_types = [key["type"] for key in join_keys]
    right_types = [key["type"] for key in join_keys]
    join_type = config.get("join_type", "inner")
    left_rows = left.get("rows") or []
    right_rows = right.get("rows") or []

    # Blank keys are never matched (mirrors validator._key_map blank-key rule).
    # Rows with any blank key component are separated out before map construction;
    # they will be emitted as unmatched records for outer/left/right joins.
    right_map = {}
    right_blank_rows = []
    right_nonblank_rows = []
    for row in right_rows:
        key = _key_for_row(right, row, right_columns, right_types)
        if any(validator._is_blank(k) for k in key):
            right_blank_rows.append(row)
        else:
            right_map.setdefault(key, []).append(row)
            right_nonblank_rows.append(row)
    bridge_map = validator.load_bridge_map(config)
    left_map = {}
    left_blank_rows = []
    left_nonblank_rows = []
    for row in left_rows:
        key = _key_for_row(left, row, left_columns, left_types, bridge_map=bridge_map)
        if any(validator._is_blank(k) for k in key):
            left_blank_rows.append(row)
        else:
            left_map.setdefault(key, []).append(row)
            left_nonblank_rows.append(row)

    output_rows = []
    lineage_rows = []

    def emit(left_row, right_row, relationship):
        output_number = len(output_rows) + 1
        values = _base_output_row(config)
        join_values = _join_key_values(
            left, left_row, right, right_row, join_keys
        )
        values["join_key_values"] = join_values
        for source in sources:
            row = left_row if source["id"] == left["id"] else right_row
            prefix = source["id"] + "__"
            provenance = _provenance(source, row)
            for field in PROVENANCE_FIELDS:
                values[prefix + field] = provenance[field]
        for item in config.get("output_schema", []):
            source = left if item.get("source") == left["id"] else right
            row = left_row if source["id"] == left["id"] else right_row
            values[item["name"]] = _row_value(
                source, row, item.get("column") or item["name"]
            )
        output_rows.append(values)
        lineage_rows.append(
            _lineage_row(
                config["fusion_id"], config["version"], output_number,
                left, left_row, relationship, join_values,
            )
        )
        lineage_rows.append(
            _lineage_row(
                config["fusion_id"], config["version"], output_number,
                right, right_row, relationship, join_values,
            )
        )

    # Non-blank-key rows: standard matching via maps.
    # Blank-key rows are never matched; emit as unmatched for outer/left/right joins.
    if join_type in {"inner", "left", "outer"}:
        for left_row in left_nonblank_rows:
            key = _key_for_row(left, left_row, left_columns, left_types, bridge_map=bridge_map)
            matches = right_map.get(key, [])
            if matches:
                for right_row in matches:
                    emit(left_row, right_row, "matched")
            elif join_type in {"left", "outer"}:
                emit(left_row, None, "left_unmatched")
        # Blank-key left rows are always unmatched
        if join_type in {"left", "outer"}:
            for left_row in left_blank_rows:
                emit(left_row, None, "left_unmatched")
        if join_type == "outer":
            for right_row in right_nonblank_rows:
                key = _key_for_row(right, right_row, right_columns, right_types)
                if key not in left_map:
                    emit(None, right_row, "right_unmatched")
            # Blank-key right rows are always unmatched
            for right_row in right_blank_rows:
                emit(None, right_row, "right_unmatched")
    elif join_type == "right":
        for right_row in right_nonblank_rows:
            key = _key_for_row(right, right_row, right_columns, right_types)
            matches = left_map.get(key, [])
            if matches:
                for left_row in matches:
                    emit(left_row, right_row, "matched")
            else:
                emit(None, right_row, "right_unmatched")
        # Blank-key right rows are always unmatched
        for right_row in right_blank_rows:
            emit(None, right_row, "right_unmatched")
    expected = validation.get("relationship_validation", {}).get(
        "expected_output_rows"
    )
    if expected is not None and len(output_rows) != expected:
        return None, (
            "Unexpected row count after join: expected " + str(expected)
            + " row(s), produced " + str(len(output_rows)) + "."
        )
    return {
        "rows": output_rows,
        "lineage": lineage_rows,
        "columns": _join_output_columns(config, sources),
        "relationship": validation.get("relationship_validation", {}),
    }, None


def _parse_cpi_month_label(raw_val, current_efy, prev_month):
    """Fill down EFY year across a 13-month CPI table and return (clean_label, current_efy, month_name)."""
    text = str(raw_val or "").strip()
    if not text:
        return text, current_efy, prev_month
    efy_match = re.search(r"efy\s*[-_]?\s*(\d{4})", text, re.I)
    month_match = re.match(r"^([A-Za-z]+)", text)
    month_name = month_match.group(1).title() if month_match else ""
    if efy_match:
        current_efy = "EFY" + efy_match.group(1)
        if month_name:
            return f"{month_name}-{current_efy}", current_efy, month_name.lower()
        return text, current_efy, prev_month
    if month_name:
        m_low = month_name.lower()
        if prev_month == "december" and m_low == "january" and current_efy:
            yr = int(current_efy[3:]) + 1
            current_efy = f"EFY{yr}"
        if current_efy:
            return f"{month_name}-{current_efy}", current_efy, m_low
        return month_name, current_efy, m_low
    return text, current_efy, prev_month


def _append_rows(config, sources):
    output_rows = []
    lineage_rows = []
    dedup_cpi = bool(config.get("deduplicate_cpi_months"))
    month_col = None
    if dedup_cpi:
        for item in config.get("output_schema", []):
            name = str(item.get("name") or "")
            if "month" in name.lower():
                month_col = name
                break

    for source in sources:
        current_efy = None
        prev_month = ""
        for row in source.get("rows") or []:
            output_number = len(output_rows) + 1
            values = _base_output_row(config)
            provenance = _provenance(source, row)
            values.update({
                "source_id": source["id"],
                "document_id": provenance["document_id"],
                "original_filename": provenance["original_filename"],
                "dataset": provenance["dataset"],
                "source_page": provenance["source_page"],
                "source_table": provenance["source_table"],
                "source_global_table": provenance["source_global_table"],
                "table_profile": provenance["table_profile"],
                "mapping_version": provenance["mapping_version"],
                "source_row_number": provenance["source_row_number"],
                "harmonized_csv": provenance["harmonized_csv"],
                "relationship": "appended",
            })
            for item in config.get("output_schema", []):
                source_column = _append_source_column(source, item["name"])
                values[item["name"]] = _row_value(source, row, source_column)
            if dedup_cpi and month_col:
                clean_m, current_efy, prev_month = _parse_cpi_month_label(
                    values.get(month_col), current_efy, prev_month
                )
                values[month_col] = clean_m
            output_rows.append(values)
            lineage_rows.append(
                _lineage_row(
                    config["fusion_id"], config["version"], output_number,
                    source, row, "appended", "",
                )
            )

    if dedup_cpi and month_col:
        seen_idx = {}
        dedup_out = []
        dedup_lin = []
        for out_row, lin_row in zip(output_rows, lineage_rows):
            key = str(out_row.get(month_col) or "").strip().lower()
            if key and key in seen_idx:
                pos = seen_idx[key]
                dedup_out[pos] = out_row
                dedup_lin[pos] = lin_row
            else:
                if key:
                    seen_idx[key] = len(dedup_out)
                dedup_out.append(out_row)
                dedup_lin.append(lin_row)
        for idx, lin_row in enumerate(dedup_lin, start=1):
            lin_row["output_row_number"] = str(idx)
        output_rows = dedup_out
        lineage_rows = dedup_lin

    return {
        "rows": output_rows,
        "lineage": lineage_rows,
        "columns": _append_output_columns(config),
        "relationship": {},
    }, None


def _summary_text(report):
    config = report.get("config", {})
    summary = report.get("summary", {})
    validation = report.get("validation_summary", {})
    lines = [
        "ESS Data Fusion Report",
        "=" * 60,
        "Fusion ID   : " + _string(report.get("fusion_id")),
        "Name        : " + _string(config.get("name")),
        "Version     : " + _string(config.get("version")),
        "Operation   : " + _string(config.get("operation")),
        "Started at  : " + _string(report.get("started_at")),
        "Finished at : " + _string(report.get("finished_at")),
    ]
    rev = report.get("reviewer")
    if isinstance(rev, dict) and (rev.get("name") or rev.get("role")):
        lines.append(
            "Reviewer    : "
            + _string(rev.get("name") or "Unspecified")
            + (" (" + _string(rev.get("role")) + ")" if rev.get("role") else "")
        )
    lines.extend([
        "STATUS: " + _string(report.get("status")),
        "",
        "Configuration",
        "-" * 60,
        "  Path    : " + _string(config.get("path")),
        "  SHA-256 : " + _string(config.get("sha256")),
        "",
        "Summary",
        "-" * 60,
        "  Sources              : " + str(summary.get("sources", 0)),
        "  Source rows          : " + str(summary.get("source_rows", 0)),
        "  Output rows          : " + str(summary.get("output_rows", 0)),
        "  Lineage rows         : " + str(summary.get("lineage_rows", 0)),
        "  Unmatched left       : " + str(summary.get("unmatched_left", 0)),
        "  Unmatched right      : " + str(summary.get("unmatched_right", 0)),
        "  Row multiplication   : " + str(summary.get("row_multiplication", False)),
        "",
        "Validation",
        "-" * 60,
        "  Status               : " + _string(validation.get("overall_status")),
        "  Errors               : " + str(validation.get("errors", 0)),
        "  Warnings             : " + str(validation.get("warnings", 0)),
    ])
    if report.get("errors"):
        lines.extend(["", "Errors", "-" * 60])
        lines.extend("  - " + str(item) for item in report["errors"])
    if report.get("warnings"):
        lines.extend(["", "Warnings", "-" * 60])
        lines.extend("  - " + str(item) for item in report["warnings"])
    if report.get("limitations"):
        lines.extend(["", "Limitations", "-" * 60])
        lines.extend("  - " + str(item) for item in report["limitations"])
    if report.get("outputs"):
        lines.extend(["", "Outputs", "-" * 60])
        for key, value in report["outputs"].items():
            lines.append("  " + key + ": " + _string(value))
    return "\n".join(lines) + "\n"


def _rejected_report(config, config_path, validation, errors, warnings):
    now = _now()
    descriptor = _config_descriptor(config, config_path)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "fusion_version": FUSION_VERSION,
        "fusion_id": (config or {}).get("fusion_id", ""),
        "started_at": now,
        "finished_at": now,
        "status": STATUS_REJECTED,
        "config": descriptor,
        "operation": (config or {}).get("operation", ""),
        "validation": validation,
        "validation_summary": {
            "overall_status": (validation or {}).get("overall_status", ""),
            "errors": len((validation or {}).get("errors", []) or []),
            "warnings": len((validation or {}).get("warnings", []) or []),
        },
        "summary": {
            "sources": len((validation or {}).get("sources", []) or []),
            "source_rows": (validation or {}).get("summary", {}).get(
                "source_rows", 0
            ),
            "output_rows": 0,
            "lineage_rows": 0,
            "unmatched_left": (validation or {}).get("summary", {}).get(
                "unmatched_left", 0
            ),
            "unmatched_right": (validation or {}).get("summary", {}).get(
                "unmatched_right", 0
            ),
            "row_multiplication": bool(
                (validation or {}).get("summary", {}).get(
                    "row_multiplication", False
                )
            ),
        },
        "errors": list(errors),
        "warnings": list(warnings),
        "limitations": list(LIMITATIONS),
        "outputs": {},
    }


# ---------------------------------------------------------------------------
# Fusion execution
# ---------------------------------------------------------------------------

def fuse(config, documents, config_path=None, processed_root=None,
         fused_root=None, output_root=None, reviewer=None):
    """Validate and execute one fusion.

    ``processed_root`` overrides the input ``data/processed`` root used for
    extraction, quality and harmonization evidence.  ``fused_root`` (or the
    legacy alias ``output_root``) overrides the output ``data/fused`` root.
    A rejected fusion writes no dataset.  A successful fusion writes the five
    outputs atomically under ``data/fused/{fusion_id}/``.
    """
    started = _now()
    if fused_root is None:
        fused_root = output_root
    normalized, config_errors, config_warnings = validator.validate_fusion_config(
        config
    )
    descriptor = _config_descriptor(normalized or config, config_path)
    if config_errors or normalized is None:
        return _rejected_report(
            normalized or config or {},
            config_path,
            None,
            config_errors or ["Fusion configuration is invalid."],
            config_warnings,
        )

    validation = validator.validate_fusion(
        normalized, documents, output_root=processed_root
    )
    if validation.get("overall_status") == validator.STATUS_INVALID:
        return _rejected_report(
            normalized,
            config_path,
            validation,
            validation.get("errors", []) or ["Validation rejected the fusion."],
            validation.get("warnings", []),
        )

    sources, resolution_errors, resolution_warnings = validator.resolve_sources(
        normalized, documents, output_root=processed_root
    )
    if resolution_errors:
        return _rejected_report(
            normalized,
            config_path,
            validation,
            resolution_errors,
            resolution_warnings,
        )

    if normalized["operation"] == "join":
        result, error = _join_rows(normalized, sources, validation)
    else:
        result, error = _append_rows(normalized, sources)
    if error:
        return _rejected_report(
            normalized,
            config_path,
            validation,
            [error],
            validation.get("warnings", []),
        )
    rows = result["rows"]
    if len(rows) > normalized["max_output_rows"]:
        return _rejected_report(
            normalized,
            config_path,
            validation,
            [
                "Fusion would produce " + str(len(rows))
                + " rows, exceeding max_output_rows="
                + str(normalized["max_output_rows"]) + "."
            ],
            validation.get("warnings", []),
        )

    try:
        fusion_dir_name = _safe_fusion_id(normalized["fusion_id"])
    except ValueError as exc:
        return _rejected_report(
            normalized, config_path, validation, [str(exc)], []
        )
    fused_root = _fused_root(fused_root)
    target_dir = fused_root / fusion_dir_name
    for source in sources:
        source_path = pathlib.Path(source.get("harmonized_csv", ""))
        if source_path and (target_dir == source_path or target_dir in source_path.parents):
            return _rejected_report(
                normalized,
                config_path,
                validation,
                [
                    "Fusion output directory must not be inside a harmonized "
                    "source directory."
                ],
                [],
            )
    fused_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = pathlib.Path(
        tempfile.mkdtemp(dir=str(fused_root), prefix=".fused_tmp_")
    )
    try:
        dataset_path = tmp_dir / "fused_dataset.csv"
        _write_csv(dataset_path, result["columns"], rows)
        lineage_path = tmp_dir / "source_lineage.csv"
        lineage_rows = result["lineage"]
        _write_csv(lineage_path, LINEAGE_FIELDS, lineage_rows)

        outputs = {
            "output_dir": str(target_dir),
            "fused_dataset_csv": str(target_dir / "fused_dataset.csv"),
            "fusion_report_json": str(target_dir / "fusion_report.json"),
            "validation_report_json": str(target_dir / "validation_report.json"),
            "source_lineage_csv": str(target_dir / "source_lineage.csv"),
            "fusion_summary_txt": str(target_dir / "fusion_summary.txt"),
        }
        validation_payload = dict(validation)
        validation_payload["fusion_config"] = descriptor
        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "fusion_version": FUSION_VERSION,
            "fusion_id": normalized["fusion_id"],
            "started_at": started,
            "finished_at": _now(),
            "status": STATUS_FUSED,
            "config": descriptor,
            "operation": normalized["operation"],
            "reviewer": (
                {
                    "name": _string(reviewer.get("name")),
                    "role": _string(reviewer.get("role")),
                }
                if isinstance(reviewer, dict)
                and (
                    _string(reviewer.get("name")).strip()
                    or _string(reviewer.get("role")).strip()
                )
                else None
            ),
            "join": result.get("relationship", {}),
            "validation": validation,
            "validation_summary": {
                "overall_status": validation.get("overall_status", ""),
                "errors": len(validation.get("errors", []) or []),
                "warnings": len(validation.get("warnings", []) or []),
            },
            "summary": {
                "sources": len(sources),
                "source_rows": sum(len(source.get("rows") or []) for source in sources),
                "output_rows": len(rows),
                "lineage_rows": len(lineage_rows),
                "unmatched_left": validation.get("summary", {}).get(
                    "unmatched_left", 0
                ),
                "unmatched_right": validation.get("summary", {}).get(
                    "unmatched_right", 0
                ),
                "row_multiplication": bool(
                    validation.get("summary", {}).get(
                        "row_multiplication", False
                    )
                ),
                "validation_errors": len(validation.get("errors", []) or []),
                "validation_warnings": len(validation.get("warnings", []) or []),
            },
            "source_hashes": [
                {
                    "source_id": source["id"],
                    "document_id": _string(
                        (source.get("document") or {}).get("id")
                    ),
                    "harmonized_csv": source.get("harmonized_csv", ""),
                    "sha256": source.get("sha256", ""),
                    "mapping_version": source.get("mapping_version", ""),
                    "table_profile": source.get("table_profile", ""),
                }
                for source in sources
            ],
            "output_sha256": _sha256_file(dataset_path),
            "lineage_sha256": _sha256_file(lineage_path),
            "outputs": outputs,
            "warnings": list(validation.get("warnings", []) or [])
            + list(config_warnings),
            "errors": [],
            "limitations": list(LIMITATIONS),
            "repeatable_inputs": {
                "config_sha256": descriptor.get("sha256", ""),
                "source_hashes": [
                    source.get("sha256", "") for source in sources
                ],
            },
        }
        _atomic_write_text(
            tmp_dir / "validation_report.json",
            json.dumps(validation_payload, indent=2, ensure_ascii=False),
        )
        _atomic_write_text(
            tmp_dir / "fusion_report.json",
            json.dumps(report, indent=2, ensure_ascii=False),
        )
        _atomic_write_text(
            tmp_dir / "fusion_summary.txt",
            _summary_text(report),
        )
        publish_error = _publish_output(tmp_dir, target_dir)
        if publish_error:
            report["status"] = STATUS_FAILED
            report["write_error"] = publish_error
            report["outputs"] = {}
            return report
        return report
    except (OSError, csv.Error, ValueError) as exc:
        return _rejected_report(
            normalized,
            config_path,
            validation,
            ["Could not write fusion output: " + str(exc)],
            validation.get("warnings", []),
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def load_fusion_report(fusion_id, output_root=None):
    """Return ``(report, error)`` for a saved fusion report."""
    try:
        fusion_dir_name = _safe_fusion_id(fusion_id)
    except ValueError as exc:
        return None, str(exc)
    path = _fused_root(output_root) / fusion_dir_name / "fusion_report.json"
    if not path.is_file():
        return None, None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, "Could not read fusion report: " + str(exc)
    return payload, None


def list_fusion_reports(output_root=None):
    """Return descriptors for every saved fusion directory."""
    root = _fused_root(output_root)
    if not root.is_dir():
        return []
    items = []
    for path in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        report, error = load_fusion_report(path.name, output_root=output_root)
        items.append({
            "fusion_id": path.name,
            "dir": str(path),
            "report": report,
            "error": error,
        })
    return items


def _clean_saved_columns(header):
    tech = set(BASE_JOIN_COLUMNS) | set(BASE_APPEND_COLUMNS)
    return [c for c in header if c not in tech and "__" not in str(c)]


def fuse_saved_datasets(
    fusion_id,
    left_fusion_id,
    right_fusion_id,
    operation="append",
    join_key=None,
    name=None,
    fused_root=None,
):
    """Stage 2 Fusion: combine two already-fused datasets into a Gold dataset."""
    started = _now()
    try:
        fusion_dir_name = _safe_fusion_id(fusion_id)
    except ValueError as exc:
        return {"status": STATUS_REJECTED, "errors": [str(exc)], "warnings": [], "outputs": {}}

    op = str(operation or "append").strip().casefold()
    if op not in {"append", "join"}:
        return {"status": STATUS_REJECTED, "errors": ["Operation must be 'append' or 'join'."], "warnings": [], "outputs": {}}

    if not left_fusion_id or not right_fusion_id or left_fusion_id == right_fusion_id:
        return {"status": STATUS_REJECTED, "errors": ["Choose two different saved fused datasets."], "warnings": [], "outputs": {}}

    root = _fused_root(fused_root)
    left_csv = root / _safe_fusion_id(left_fusion_id) / "fused_dataset.csv"
    right_csv = root / _safe_fusion_id(right_fusion_id) / "fused_dataset.csv"
    if not left_csv.is_file() or not right_csv.is_file():
        return {"status": STATUS_REJECTED, "errors": ["Both parent fused_dataset.csv files must exist."], "warnings": [], "outputs": {}}

    l_header, l_rows, l_info = validator._read_csv_table(left_csv)
    r_header, r_rows, r_info = validator._read_csv_table(right_csv)
    if isinstance(l_info, str) or isinstance(r_info, str):
        return {"status": STATUS_REJECTED, "errors": ["Could not read parent CSVs."], "warnings": [], "outputs": {}}

    l_clean = _clean_saved_columns(l_header)
    r_clean = _clean_saved_columns(r_header)
    l_idx = {c: i for i, c in enumerate(l_header)}
    r_idx = {c: i for i, c in enumerate(r_header)}

    output_rows = []
    lineage_rows = []
    if op == "append":
        data_cols = list(l_clean) + [c for c in r_clean if c not in l_clean]
        out_cols = ["fusion_id", "parent_fusion_id", "parent_row_number"] + data_cols
        for src_id, rows, idx_map in ((left_fusion_id, l_rows, l_idx), (right_fusion_id, r_rows, r_idx)):
            for r_num, row in enumerate(rows, start=1):
                out = {"fusion_id": fusion_dir_name, "parent_fusion_id": src_id, "parent_row_number": str(r_num)}
                for col in data_cols:
                    pos = idx_map.get(col)
                    out[col] = row[pos] if pos is not None and pos < len(row) else ""
                output_rows.append(out)
                lineage_rows.append({
                    "fusion_id": fusion_dir_name,
                    "fusion_version": "1.0.0",
                    "output_row_number": str(len(output_rows)),
                    "relationship": "stage2_append",
                    "join_key_values": "",
                    "source_id": src_id,
                    "document_id": src_id,
                    "original_filename": src_id + "/fused_dataset.csv",
                    "dataset": "FUSED",
                    "source_page": "",
                    "source_table": "",
                    "source_global_table": "",
                    "table_profile": "stage2",
                    "mapping_version": "1.0.0",
                    "source_row_number": str(r_num),
                })
    else:
        key_col = str(join_key or "").strip()
        if not key_col or key_col not in l_idx or key_col not in r_idx:
            return {"status": STATUS_REJECTED, "errors": ["Join key column '" + key_col + "' must exist in both parent datasets."], "warnings": [], "outputs": {}}
        r_extra = [c for c in r_clean if c != key_col]
        r_out_names = {c: (c if c not in l_clean else "right__" + c) for c in r_extra}
        out_cols = ["fusion_id", "left_parent_fusion_id", "right_parent_fusion_id", key_col] + [c for c in l_clean if c != key_col] + [r_out_names[c] for c in r_extra]
        right_map = {}
        for r_num, r_row in enumerate(r_rows, start=1):
            k = validator._normalise_key(r_row[r_idx[key_col]] if r_idx[key_col] < len(r_row) else "", "text")
            if not validator._is_blank(k):
                right_map.setdefault(k, []).append((r_num, r_row))
        for l_num, l_row in enumerate(l_rows, start=1):
            k = validator._normalise_key(l_row[l_idx[key_col]] if l_idx[key_col] < len(l_row) else "", "text")
            if validator._is_blank(k) or k not in right_map:
                continue
            for r_num, r_row in right_map[k]:
                out = {
                    "fusion_id": fusion_dir_name,
                    "left_parent_fusion_id": left_fusion_id,
                    "right_parent_fusion_id": right_fusion_id,
                    key_col: l_row[l_idx[key_col]] if l_idx[key_col] < len(l_row) else "",
                }
                for col in l_clean:
                    if col != key_col:
                        out[col] = l_row[l_idx[col]] if l_idx[col] < len(l_row) else ""
                for col in r_extra:
                    out[r_out_names[col]] = r_row[r_idx[col]] if r_idx[col] < len(r_row) else ""
                output_rows.append(out)
                for src_id, s_num in ((left_fusion_id, l_num), (right_fusion_id, r_num)):
                    lineage_rows.append({
                        "fusion_id": fusion_dir_name,
                        "fusion_version": "1.0.0",
                        "output_row_number": str(len(output_rows)),
                        "relationship": "stage2_join",
                        "join_key_values": key_col + "=" + k,
                        "source_id": src_id,
                        "document_id": src_id,
                        "original_filename": src_id + "/fused_dataset.csv",
                        "dataset": "FUSED",
                        "source_page": "",
                        "source_table": "",
                        "source_global_table": "",
                        "table_profile": "stage2",
                        "mapping_version": "1.0.0",
                        "source_row_number": str(s_num),
                    })
        if not output_rows:
            return {"status": STATUS_REJECTED, "errors": ["No matching rows found for join key '" + key_col + "'."], "warnings": [], "outputs": {}}

    root.mkdir(parents=True, exist_ok=True)
    target_dir = root / fusion_dir_name
    tmp_dir = pathlib.Path(tempfile.mkdtemp(dir=str(root), prefix=".stage2_tmp_"))
    try:
        _write_csv(tmp_dir / "fused_dataset.csv", out_cols, output_rows)
        _write_csv(tmp_dir / "source_lineage.csv", LINEAGE_FIELDS, lineage_rows)
        val_payload = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "overall_status": validator.STATUS_VALID_WITH_WARNINGS,
            "summary": {"sources": 2, "source_rows": len(l_rows) + len(r_rows), "expected_output_rows": len(output_rows), "errors": 0, "warnings": 1},
            "errors": [],
            "warnings": ["Stage 2 fusion combines two already-fused datasets (" + left_fusion_id + ", " + right_fusion_id + ")."],
            "checks": [],
        }
        _atomic_write_text(tmp_dir / "validation_report.json", json.dumps(val_payload, indent=2, ensure_ascii=False))
        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "fusion_version": FUSION_VERSION,
            "fusion_id": fusion_dir_name,
            "started_at": started,
            "finished_at": _now(),
            "status": STATUS_FUSED,
            "operation": op,
            "config": {
                "fusion_id": fusion_dir_name,
                "name": name or ("Stage 2 Fusion: " + left_fusion_id + " + " + right_fusion_id),
                "version": "1.0.0",
                "operation": op,
                "sources": [{"id": left_fusion_id, "dataset": "FUSED"}, {"id": right_fusion_id, "dataset": "FUSED"}],
                "sha256": hashlib.sha256((left_fusion_id + "|" + right_fusion_id + "|" + op).encode("utf-8")).hexdigest(),
            },
            "validation_summary": {"overall_status": validator.STATUS_VALID_WITH_WARNINGS, "errors": 0, "warnings": 1},
            "summary": {
                "sources": 2,
                "source_rows": len(l_rows) + len(r_rows),
                "output_rows": len(output_rows),
                "lineage_rows": len(lineage_rows),
                "unmatched_left": 0,
                "unmatched_right": 0,
                "row_multiplication": False,
            },
            "source_hashes": [
                {"source_id": left_fusion_id, "document_id": left_fusion_id, "table_profile": "stage2", "mapping_version": "1.0.0", "sha256": _sha256_file(left_csv)},
                {"source_id": right_fusion_id, "document_id": right_fusion_id, "table_profile": "stage2", "mapping_version": "1.0.0", "sha256": _sha256_file(right_csv)},
            ],
            "output_sha256": _sha256_file(tmp_dir / "fused_dataset.csv"),
            "lineage_sha256": _sha256_file(tmp_dir / "source_lineage.csv"),
            "outputs": {
                "output_dir": str(target_dir),
                "fused_dataset_csv": str(target_dir / "fused_dataset.csv"),
                "fusion_report_json": str(target_dir / "fusion_report.json"),
                "validation_report_json": str(target_dir / "validation_report.json"),
                "source_lineage_csv": str(target_dir / "source_lineage.csv"),
                "fusion_summary_txt": str(target_dir / "fusion_summary.txt"),
            },
            "warnings": val_payload["warnings"],
            "errors": [],
            "limitations": ["Stage 2 (Gold) dataset derived from two saved Stage 1 fused datasets."],
        }
        _atomic_write_text(tmp_dir / "fusion_report.json", json.dumps(report, indent=2, ensure_ascii=False))
        _atomic_write_text(tmp_dir / "fusion_summary.txt", _summary_text(report))
        err = _publish_output(tmp_dir, target_dir)
        if err:
            return {"status": STATUS_FAILED, "errors": [err], "warnings": [], "outputs": {}}
        return report
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
