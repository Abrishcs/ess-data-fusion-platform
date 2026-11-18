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


def _key_for_row(source, row, columns, types):
    values = []
    for column, type_hint in zip(columns, types):
        values.append(
            validator._normalise_key(
                _row_value(source, row, column), type_hint
            )
        )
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

    right_map = {}
    for row in right_rows:
        key = _key_for_row(right, row, right_columns, right_types)
        right_map.setdefault(key, []).append(row)
    left_map = {}
    for row in left_rows:
        key = _key_for_row(left, row, left_columns, left_types)
        left_map.setdefault(key, []).append(row)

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

    if join_type in {"inner", "left", "outer"}:
        for left_row in left_rows:
            key = _key_for_row(left, left_row, left_columns, left_types)
            matches = right_map.get(key, [])
            if matches:
                for right_row in matches:
                    emit(left_row, right_row, "matched")
            elif join_type in {"left", "outer"}:
                emit(left_row, None, "left_unmatched")
        if join_type == "outer":
            for right_row in right_rows:
                key = _key_for_row(right, right_row, right_columns, right_types)
                if key not in left_map:
                    emit(None, right_row, "right_unmatched")
    elif join_type == "right":
        for right_row in right_rows:
            key = _key_for_row(right, right_row, right_columns, right_types)
            matches = left_map.get(key, [])
            if matches:
                for left_row in matches:
                    emit(left_row, right_row, "matched")
            else:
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


def _append_rows(config, sources):
    output_rows = []
    lineage_rows = []
    for source in sources:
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
            output_rows.append(values)
            lineage_rows.append(
                _lineage_row(
                    config["fusion_id"], config["version"], output_number,
                    source, row, "appended", "",
                )
            )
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
        "",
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
    ]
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
         fused_root=None, output_root=None):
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
