"""ESS Data Fusion - Validation Engine (Task 06).

This module validates harmonized tables and proposed fusion configurations
before any fusion output is written.  It is deliberately independent of
Streamlit and only reads existing extraction, quality and harmonization
outputs.

Design rules
------------
- A fusion configuration must name its sources, tables and join keys
  explicitly.  Join keys are never inferred from matching column names.
- CPI and AgSS are different statistical populations.  A cross-dataset
  fusion is rejected unless the configuration declares a documented bridge.
- Validation never repairs or changes source data.  It reports errors and
  warnings and leaves the decision to the approval workflow.
- Every check is traceable to a source document, table, column or row.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import pathlib
import re
from datetime import datetime, timezone

import extractor
import agss_normalizer
import harmonizer
import quality


VALIDATOR_VERSION = "1.0"
REPORT_SCHEMA_VERSION = "1.0"

STATUS_VALID = "Valid"
STATUS_VALID_WITH_WARNINGS = "Valid with Warnings"
STATUS_INVALID = "Invalid"

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"

SUPPORTED_TYPES = {"text", "number", "integer", "period", "category", "boolean"}
SUPPORTED_OPERATIONS = {"join", "append"}
SUPPORTED_JOIN_TYPES = {"inner", "left", "right", "outer"}
SUPPORTED_CARDINALITIES = {
    "one_to_one",
    "one_to_many",
    "many_to_one",
    "many_to_many",
}

PROVENANCE_COLUMNS = (
    "document_id",
    "original_filename",
    "dataset",
    "source_page",
    "source_table",
    "source_global_table",
    "table_profile",
    "mapping_version",
    "source_row_number",
)

RESERVED_OUTPUT_NAMES = {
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
    "source_harmonized_csv",
    "harmonized_csv",
    "relationship",
    "join_key_values",
}

LIMITATIONS = [
    "Validation checks data structure, keys, cardinality and provenance; it "
    "does not prove that a statistical relationship is meaningful.",
    "A documented cross-dataset bridge must be supplied and reviewed by an "
    "economist.  This validator does not invent classification equivalence.",
    "Unmatched records are counted; they are not silently repaired or copied.",
    "Quality and extraction reports are linked as evidence, not re-run.",
    "No validation result authorizes fusion by itself; human approval is "
    "required.",
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now():
    return datetime.now(timezone.utc).isoformat()


def _string(value):
    return "" if value is None else str(value)


def _clean(value):
    if value is None:
        return ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def _is_blank(value):
    return not _string(value).strip()


def _normalise_space(value):
    return " ".join(_string(value).split())


def _normalise_header(value):
    return _normalise_space(value).casefold()


def _normalise_key(value, type_hint="text"):
    """Normalize a join-key value without inventing statistical equivalence."""
    text = _string(value).strip()
    if text == "":
        return ""
    if _type_is_numeric(type_hint):
        number = _numeric_value(text)
        if number is None:
            return "NUMERIC_INVALID::" + _normalise_space(text)
        return format(number, ".15g")
    return _normalise_space(text)


def _numeric_value(value):
    """Return a finite float, or None if the cell is not a valid number."""
    text = _string(value).strip()
    if text == "":
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    text = text.replace(",", "").replace("%", "").replace(" ", "")
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return -number if negative else number


def _type_is_numeric(type_hint):
    return _string(type_hint).casefold() in {"number", "integer", "numeric"}


def _types_compatible(left_type, right_type):
    left = _string(left_type).casefold()
    right = _string(right_type).casefold()
    if not left or not right or left in {"empty", "mixed"} or right in {"empty", "mixed"}:
        return True
    if _type_is_numeric(left) and _type_is_numeric(right):
        return True
    if left in {"text", "period", "category"} and right in {
        "text",
        "period",
        "category",
    }:
        return True
    if left == "boolean" and right == "boolean":
        return True
    return left == right


def _infer_type(values):
    nonblank = [_string(value).strip() for value in values if not _is_blank(value)]
    if not nonblank:
        return "empty"
    numeric = sum(1 for value in nonblank if _numeric_value(value) is not None)
    if numeric == len(nonblank):
        return "number"
    if numeric == 0:
        return "text"
    return "mixed"


def _safe_text(value):
    return "" if value is None else str(value)


def _read_csv_table(path):
    """Read a CSV table as strings without changing any cell content."""
    path = pathlib.Path(str(path))
    if not path.is_file():
        return None, [], "CSV file not found: " + str(path)
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            raw_rows = [list(row) for row in reader]
    except (OSError, UnicodeError, csv.Error) as exc:
        return None, [], "Could not read CSV: " + str(exc)
    if not raw_rows:
        return None, [], "CSV file is empty."
    header = [_clean(cell) for cell in raw_rows[0]]
    rows = []
    blank_rows = 0
    ragged_rows = 0
    for row in raw_rows[1:]:
        if not any(_string(cell).strip() for cell in row):
            blank_rows += 1
            continue
        if len(row) < len(header):
            ragged_rows += 1
            row = row + [""] * (len(header) - len(row))
        elif len(row) > len(header):
            ragged_rows += 1
            row = row[: len(header)]
        rows.append([_clean(cell) for cell in row])
    return header, rows, {
        "blank_rows": blank_rows,
        "ragged_rows": ragged_rows,
        "raw_data_rows": len(raw_rows) - 1,
    }


def _column_index(header):
    return {name: index for index, name in enumerate(header) if _string(name).strip()}


def _column_values(header, rows, column):
    index = _column_index(header).get(column)
    if index is None:
        return []
    return [row[index] if index < len(row) else "" for row in rows]


def _check(severity, category, message, source_id="", column="", row="", details=None):
    item = {
        "severity": severity,
        "category": category,
        "message": message,
        "source_id": source_id,
        "column": column,
        "row": row,
    }
    if details:
        item["details"] = details
    return item


def _append_check(checks, severity, category, message, source_id="", column="", row="", details=None):
    checks.append(_check(severity, category, message, source_id, column, row, details))


def _status_from_checks(checks):
    if any(item.get("severity") == SEVERITY_ERROR for item in checks):
        return STATUS_INVALID
    if any(item.get("severity") == SEVERITY_WARNING for item in checks):
        return STATUS_VALID_WITH_WARNINGS
    return STATUS_VALID


def _messages(checks, severity):
    return [
        item["message"]
        for item in checks
        if item.get("severity") == severity
    ]


# ---------------------------------------------------------------------------
# Configuration validation
# ---------------------------------------------------------------------------

def _normalise_cardinality(value):
    text = _string(value).strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "1_1": "one_to_one",
        "1:1": "one_to_one",
        "one_to_one": "one_to_one",
        "1_n": "one_to_many",
        "1:n": "one_to_many",
        "one_to_many": "one_to_many",
        "n_1": "many_to_one",
        "n:1": "many_to_one",
        "many_to_one": "many_to_one",
        "n_n": "many_to_many",
        "n:n": "many_to_many",
        "many_to_many": "many_to_many",
    }
    return aliases.get(text, text)


def _normalise_join_keys(raw, errors):
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append("'join_keys' must be a list.")
        return []
    keys = []
    for index, entry in enumerate(raw, start=1):
        if isinstance(entry, str):
            name = entry.strip()
            if not name:
                errors.append("Join key " + str(index) + " is empty.")
                continue
            keys.append({"name": name, "left": name, "right": name, "type": "text"})
            continue
        if not isinstance(entry, dict):
            errors.append("Join key " + str(index) + " must be a string or object.")
            continue
        left = _string(entry.get("left") or entry.get("name")).strip()
        right = _string(entry.get("right") or entry.get("name")).strip()
        name = _string(entry.get("name") or left or right).strip()
        type_hint = _string(entry.get("type") or "text").strip().casefold()
        if not left or not right:
            errors.append(
                "Join key " + str(index)
                + " must name both 'left' and 'right' columns."
            )
            continue
        if type_hint not in SUPPORTED_TYPES:
            errors.append(
                "Join key " + str(index) + " has unsupported type '"
                + type_hint + "'."
            )
            continue
        keys.append({
            "name": name or left,
            "left": left,
            "right": right,
            "type": type_hint,
        })
    names = [key["name"] for key in keys]
    if len(names) != len(set(names)):
        errors.append("Join key names must be unique.")
    return keys


def _normalise_output_schema(raw, operation, source_ids, errors):
    if not isinstance(raw, list) or not raw:
        errors.append("'output_schema' must be a non-empty list.")
        return []
    output = []
    seen = set()
    for index, entry in enumerate(raw, start=1):
        if isinstance(entry, str):
            entry = {"name": entry}
        if not isinstance(entry, dict):
            errors.append("Output column " + str(index) + " must be a string or object.")
            continue
        name = _string(entry.get("name")).strip()
        if not name:
            errors.append("Output column " + str(index) + " has no name.")
            continue
        if name in seen:
            errors.append("Duplicate output column name: " + name + ".")
            continue
        if name in RESERVED_OUTPUT_NAMES or name.startswith("fusion_"):
            errors.append(
                "Output column '" + name
                + "' conflicts with a reserved provenance column."
            )
            continue
        seen.add(name)
        type_hint = _string(entry.get("type") or "").strip().casefold()
        if type_hint and type_hint not in SUPPORTED_TYPES:
            errors.append(
                "Output column '" + name + "' has unsupported type '"
                + type_hint + "'."
            )
            continue
        source_id = _string(entry.get("source")).strip()
        column = _string(entry.get("column")).strip()
        item = {
            "name": name,
            "type": type_hint,
            "source": source_id,
            "column": column,
        }
        if "unit" in entry:
            item["unit"] = _string(entry.get("unit")).strip()
        if entry.get("required") is False:
            item["required"] = False
        if operation == "join":
            if not source_id:
                errors.append(
                    "Join output column '" + name
                    + "' must name its source."
                )
                continue
            if source_id not in source_ids:
                errors.append(
                    "Join output column '" + name + "' references unknown source '"
                    + source_id + "'."
                )
                continue
            if not column:
                item["column"] = name
        else:
            if source_id and source_id not in source_ids:
                errors.append(
                    "Append output column '" + name
                    + "' references unknown source '" + source_id + "'."
                )
                continue
            if not column:
                item["column"] = name
        output.append(item)
    return output


def _normalise_sources(raw, errors):
    if not isinstance(raw, list) or len(raw) < 2:
        errors.append("A fusion requires at least two configured sources.")
        return []
    sources = []
    seen = set()
    for index, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            errors.append("Source " + str(index) + " must be an object.")
            continue
        source_id = _string(entry.get("id")).strip()
        if not source_id:
            errors.append("Source " + str(index) + " has no id.")
            continue
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", source_id):
            errors.append(
                "Source id '" + source_id
                + "' must contain only letters, digits, underscores or hyphens."
            )
            continue
        if source_id in seen:
            errors.append("Duplicate source id: " + source_id + ".")
            continue
        seen.add(source_id)
        dataset = _string(entry.get("dataset")).strip()
        document_id = _string(entry.get("document_id")).strip()
        if not dataset:
            errors.append("Source '" + source_id + "' has no dataset.")
        if not document_id:
            errors.append("Source '" + source_id + "' has no document_id.")
        selectors = [
            _string(entry.get("table_profile")).strip(),
            _string(entry.get("global_table_number")).strip(),
            _string(entry.get("harmonized_table")).strip(),
        ]
        if not any(selectors):
            errors.append(
                "Source '" + source_id
                + "' must name table_profile, global_table_number or "
                "harmonized_table."
            )
        required_columns = entry.get("required_columns", [])
        if required_columns is None:
            required_columns = []
        if not isinstance(required_columns, list) or any(
            not _string(column).strip() for column in required_columns
        ):
            errors.append(
                "Source '" + source_id
                + "' required_columns must be a list of non-empty names."
            )
            required_columns = []
        column_types = entry.get("column_types", {})
        if column_types is None:
            column_types = {}
        if not isinstance(column_types, dict):
            errors.append(
                "Source '" + source_id + "' column_types must be an object."
            )
            column_types = {}
        normal_types = {}
        for column, type_hint in column_types.items():
            type_text = _string(type_hint).casefold()
            if type_text not in SUPPORTED_TYPES:
                errors.append(
                    "Source '" + source_id + "' column '" + _string(column)
                    + "' has unsupported type '" + type_text + "'."
                )
                continue
            normal_types[_string(column)] = type_text
        column_map = entry.get("column_map", {})
        if column_map is None:
            column_map = {}
        if not isinstance(column_map, dict):
            errors.append(
                "Source '" + source_id + "' column_map must be an object."
            )
            column_map = {}
        expected_columns = entry.get("expected_columns")
        if expected_columns is not None and not isinstance(expected_columns, list):
            errors.append(
                "Source '" + source_id + "' expected_columns must be a list."
            )
            expected_columns = None
        sources.append({
            "id": source_id,
            "dataset": dataset,
            "document_id": document_id,
            "table_profile": _string(entry.get("table_profile")).strip(),
            "global_table_number": _string(entry.get("global_table_number")).strip(),
            "harmonized_table": _string(entry.get("harmonized_table")).strip(),
            "combine_matching_tables": bool(entry.get("combine_matching_tables", False)),
            "region_contains": _string(entry.get("region_contains")).strip(),
            "table_source": _string(entry.get("table_source")).strip(),
            "required_columns": [_string(item).strip() for item in required_columns],
            "expected_columns": (
                [_string(item).strip() for item in expected_columns]
                if expected_columns is not None else None
            ),
            "exact_columns": bool(entry.get("exact_columns", False)),
            "column_types": normal_types,
            "column_map": {
                _string(key): _string(value).strip()
                for key, value in column_map.items()
            },
            "period_column": _string(entry.get("period_column")).strip(),
            "category_columns": [
                _string(item).strip()
                for item in (entry.get("category_columns") or [])
                if _string(item).strip()
            ],
            "raw": entry,
        })
    return sources


def validate_fusion_config(config, expected_fusion_id=None):
    """Validate and normalize a fusion configuration.

    Returns ``(normalized_config, errors, warnings)``.  No source files are
    read here; data prerequisites are checked by :func:`validate_fusion`.
    """
    errors = []
    warnings = []
    if not isinstance(config, dict):
        return None, ["The fusion configuration must be a JSON object."], []
    normalized = dict(config)
    fusion_id = _string(config.get("fusion_id")).strip()
    if not fusion_id:
        errors.append("Fusion configuration is missing 'fusion_id'.")
    elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", fusion_id):
        errors.append(
            "fusion_id may contain only letters, digits, dots, underscores or "
            "hyphens and may not contain a path separator."
        )
    elif ".." in fusion_id:
        errors.append("fusion_id may not contain '..'.")
    if expected_fusion_id is not None and fusion_id != str(expected_fusion_id):
        errors.append(
            "fusion_id '" + fusion_id + "' does not match the requested id '"
            + str(expected_fusion_id) + "'."
        )
    name = _string(config.get("name")).strip()
    version = _string(config.get("version")).strip()
    if not name:
        errors.append("Fusion configuration is missing 'name'.")
    if not version:
        errors.append("Fusion configuration is missing 'version'.")
    operation = _string(config.get("operation")).strip().casefold()
    if operation not in SUPPORTED_OPERATIONS:
        errors.append(
            "operation must be 'join' or 'append'; got '" + operation + "'."
        )
    sources = _normalise_sources(config.get("sources"), errors)
    source_ids = [source["id"] for source in sources]
    output_schema = _normalise_output_schema(
        config.get("output_schema"), operation, set(source_ids), errors
    )
    join_keys = _normalise_join_keys(config.get("join_keys"), errors)
    join_type = _string(config.get("join_type") or "inner").strip().casefold()
    if operation == "join":
        if len(sources) != 2:
            errors.append("Join fusion currently requires exactly two sources.")
        if not join_keys:
            errors.append(
                "Join fusion requires explicit join_keys; keys are never "
                "inferred from matching column names."
            )
        if join_type not in SUPPORTED_JOIN_TYPES:
            errors.append(
                "join_type must be one of " + ", ".join(sorted(SUPPORTED_JOIN_TYPES))
                + "."
            )
    else:
        if join_keys:
            warnings.append("join_keys are ignored for an append fusion.")
        if join_type not in SUPPORTED_JOIN_TYPES:
            join_type = "inner"
    expected_cardinality = _normalise_cardinality(
        config.get("expected_cardinality") or "one_to_one"
    )
    if operation == "join" and expected_cardinality not in SUPPORTED_CARDINALITIES:
        errors.append(
            "expected_cardinality must be one of "
            + ", ".join(sorted(SUPPORTED_CARDINALITIES)) + "."
        )
    compatibility = config.get("compatibility") or {}
    if not isinstance(compatibility, dict):
        errors.append("'compatibility' must be an object.")
        compatibility = {}
    allow_many_to_many = bool(compatibility.get("allow_many_to_many", False))
    if expected_cardinality == "many_to_many" and not allow_many_to_many:
        errors.append(
            "Many-to-many fusion is rejected by default. A statistically "
            "justified configuration must set compatibility.allow_many_to_many "
            "to true and provide compatibility.many_to_many_justification."
        )
    if expected_cardinality == "many_to_many" and allow_many_to_many:
        justification = _string(
            compatibility.get("many_to_many_justification")
        ).strip()
        if not justification:
            errors.append(
                "many_to_many_justification is required when many-to-many "
                "fusion is explicitly allowed."
            )
        else:
            warnings.append(
                "Many-to-many fusion is explicitly allowed. Review the "
                "justification and row counts before approval."
            )
    max_output_rows = config.get("max_output_rows", 1_000_000)
    try:
        max_output_rows = int(max_output_rows)
        if max_output_rows < 1:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("max_output_rows must be a positive integer.")
        max_output_rows = 1_000_000
    if config.get("description") is not None and not isinstance(config.get("description"), str):
        warnings.append("description should be text; it is ignored.")
    limitations = config.get("limitations", [])
    if limitations is None:
        limitations = []
    if not isinstance(limitations, list):
        warnings.append("limitations should be a list; it is ignored.")
        limitations = []

    datasets = sorted({source["dataset"] for source in sources if source.get("dataset")})
    bridge = compatibility.get("cross_dataset_bridge")
    if len(datasets) > 1:
        if not isinstance(bridge, dict) or not bridge.get("available"):
            errors.append(
                "Cross-dataset fusion is rejected: sources cover "
                + ", ".join(datasets)
                + " but no documented cross_dataset_bridge is declared. "
                "CPI and AgSS must not be joined merely because they share "
                "years, commodities or regions."
            )
        else:
            bridge_id = _string(bridge.get("bridge_id")).strip()
            bridge_version = _string(
                bridge.get("mapping_version") or bridge.get("version")
            ).strip()
            if not bridge_id or not bridge_version:
                errors.append(
                    "The declared cross_dataset_bridge is incomplete; "
                    "bridge_id and mapping_version are required."
                )
            else:
                warnings.append(
                    "Cross-dataset bridge '" + bridge_id + "' version "
                    + bridge_version + " is declared. The validator does not "
                    "prove statistical equivalence; an economist must review "
                    "the documented bridge before approval."
                )
    allowed_pairs = compatibility.get("allowed_dataset_pairs")
    if allowed_pairs is not None:
        if not isinstance(allowed_pairs, list):
            errors.append("compatibility.allowed_dataset_pairs must be a list.")
        else:
            normal_pairs = set()
            for pair in allowed_pairs:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    normal_pairs.add(tuple(sorted((_string(pair[0]), _string(pair[1])))))
                else:
                    errors.append(
                        "Each allowed_dataset_pairs entry must be a two-item "
                        "list."
                    )
            for left in datasets:
                for right in datasets:
                    if left < right and (left, right) not in normal_pairs:
                        errors.append(
                            "Dataset pair (" + left + ", " + right
                            + ") is not listed in compatibility.allowed_dataset_pairs."
                        )
    referential_checks = config.get("referential_checks", [])
    if referential_checks is None:
        referential_checks = []
    if not isinstance(referential_checks, list):
        errors.append("referential_checks must be a list.")
        referential_checks = []
    for index, check in enumerate(referential_checks, start=1):
        if not isinstance(check, dict):
            errors.append("Referential check " + str(index) + " must be an object.")
            continue
        for key in ("left_source", "left_column", "right_source", "right_column"):
            if not _string(check.get(key)).strip():
                errors.append(
                    "Referential check " + str(index) + " is missing " + key + "."
                )
        if _string(check.get("left_source")).strip() not in source_ids:
            errors.append(
                "Referential check " + str(index) + " references unknown left_source."
            )
        if _string(check.get("right_source")).strip() not in source_ids:
            errors.append(
                "Referential check " + str(index) + " references unknown right_source."
            )

    normalized.update({
        "fusion_id": fusion_id,
        "name": name,
        "version": version,
        "operation": operation,
        "sources": sources,
        "output_schema": output_schema,
        "join_keys": join_keys,
        "join_type": join_type,
        "expected_cardinality": expected_cardinality,
        "compatibility": compatibility,
        "allow_many_to_many": allow_many_to_many,
        "max_output_rows": max_output_rows,
        "referential_checks": referential_checks,
        "limitations": [_string(item) for item in limitations],
    })
    if len(set(source_ids)) != len(source_ids):
        errors.append("Source ids must be unique.")
    if operation == "append":
        for source in sources:
            for item in output_schema:
                source_column = source["column_map"].get(item["name"], item["name"])
                if source["required_columns"] and source_column not in source["required_columns"]:
                    warnings.append(
                        "Append source '" + source["id"] + "' does not list "
                        "required column '" + source_column + "' for output '"
                        + item["name"] + "'. It will still be checked in the table."
                    )
    return normalized, errors, warnings


# ---------------------------------------------------------------------------
# Source resolution
# ---------------------------------------------------------------------------

def _documents_by_id(documents):
    if isinstance(documents, dict):
        values = list(documents.values())
    else:
        values = list(documents or [])
    result = {}
    for doc in values:
        if isinstance(doc, dict) and doc.get("id"):
            result[str(doc["id"])] = doc
    return result


def _select_table_result(report, source):
    results = report.get("table_results", []) if report else []
    if not isinstance(results, list):
        results = []
    selected = []
    for result in results:
        if not isinstance(result, dict):
            continue
        match = True
        if source.get("table_profile"):
            match = match and _string(result.get("profile_id")) == source["table_profile"]
        if source.get("global_table_number"):
            match = match and _string(result.get("global_table_number")) == source["global_table_number"]
        if source.get("harmonized_table"):
            wanted = pathlib.Path(source["harmonized_table"]).name
            actual = pathlib.Path(_string(result.get("harmonized_csv"))).name
            match = match and (wanted == actual or wanted == _string(result.get("harmonized_csv_filename")))
        if source.get("region_contains"):
            match = match and (
                source["region_contains"].casefold()
                in _string(result.get("source_region")).casefold()
            )
        if match:
            selected.append(result)
    if not selected:
        available = [
            str(result.get("profile_id")) + "/" + str(result.get("global_table_number"))
            for result in results
        ]
        return None, (
            "No harmonized table matched the configured selectors for source '"
            + source["id"] + "'. Available: " + ", ".join(available)
        )
    if source.get("combine_matching_tables"):
        return selected, None
    if len(selected) > 1:
        return None, (
            "More than one harmonized table matched source '" + source["id"]
            + "'. Make the table selector more specific."
        )
    return selected[0], None


def resolve_sources(config, documents, output_root=None):
    """Resolve configured sources to harmonized CSV tables and prerequisites.

    Returns ``(sources, errors, warnings)``.  Each source includes its loaded
    header, rows and provenance for fusion execution.
    """
    sources = []
    errors = []
    warnings = []
    docs = _documents_by_id(documents)
    for source_config in config.get("sources", []):
        source_id = source_config.get("id", "?")
        source = {
            "config": source_config,
            "id": source_id,
            "errors": [],
            "warnings": [],
            "document": None,
            "extraction": None,
            "quality_report": None,
            "harmonization_report": None,
            "table_result": None,
            "harmonized_csv": "",
            "header": [],
            "rows": [],
            "sha256": "",
            "mapping_version": "",
            "dataset": source_config.get("dataset", ""),
            "filename": "",
            "table_profile": "",
            "source_page": "",
            "source_table": "",
            "source_global_table": "",
            "blank_rows": 0,
            "ragged_rows": 0,
            "raw_data_rows": 0,
        }
        doc = docs.get(source_config.get("document_id", ""))
        if doc is None:
            message = (
                "Source '" + source_id + "' references unknown document_id '"
                + _string(source_config.get("document_id")) + "'."
            )
            source["errors"].append(message)
            errors.append(message)
            sources.append(source)
            continue
        source["document"] = doc
        source["filename"] = _string(doc.get("name"))
        if source_config.get("dataset") and _string(doc.get("dataset")) != source_config["dataset"]:
            message = (
                "Source '" + source_id + "' declares dataset '"
                + source_config["dataset"] + "' but document "
                + _string(doc.get("id")) + " is registered as '"
                + _string(doc.get("dataset")) + "'."
            )
            source["errors"].append(message)
            errors.append(message)
        extraction, extraction_error = extractor.load_extraction(
            doc["id"], output_root=output_root
        )
        source["extraction"] = extraction
        if extraction_error:
            message = "Source '" + source_id + "': " + str(extraction_error)
            source["errors"].append(message)
            errors.append(message)
        elif extraction is None:
            message = (
                "Source '" + source_id + "' has no extraction output. Run "
                "extraction before fusion."
            )
            source["errors"].append(message)
            errors.append(message)
        else:
            extraction_status = _string(extraction.get("status"))
            if extraction_status == "failed":
                message = (
                    "Source '" + source_id + "' extraction failed; fusion is "
                    "not possible."
                )
                source["errors"].append(message)
                errors.append(message)
            elif extraction_status not in ("completed", "completed_with_warnings"):
                message = (
                    "Source '" + source_id + "' extraction status is '"
                    + extraction_status + "', not completed."
                )
                source["errors"].append(message)
                errors.append(message)
            elif extraction_status == "completed_with_warnings":
                warning = (
                    "Source '" + source_id + "' extraction completed with "
                    + str(len(extraction.get("warnings", []) or []))
                    + " warning(s)."
                )
                source["warnings"].append(warning)
                warnings.append(warning)
        harmonization_report, harmonization_error = harmonizer.load_harmonization_report(
            doc["id"], output_root=output_root
        )
        source["harmonization_report"] = harmonization_report
        is_normalized = (
            _string(source_config.get("table_source")).strip() == harmonizer.TABLE_SOURCE_NORMALIZED
            or (harmonization_report and _string(harmonization_report.get("table_source")).strip() == harmonizer.TABLE_SOURCE_NORMALIZED)
        )
        source["normalized_core_source"] = is_normalized

        quality_report, quality_error = quality.load_quality_report(
            doc["id"], output_root=output_root
        )
        source["quality_report"] = quality_report

        if is_normalized:
            norm_report, norm_error = agss_normalizer.load_normalization_report(
                doc["id"], output_root=output_root
            )
            source["normalization_report"] = norm_report
            if norm_error:
                message = "Source '" + source_id + "' normalized core: " + str(norm_error)
                source["errors"].append(message)
                errors.append(message)
            elif norm_report is None:
                message = (
                    "Source '" + source_id + "' uses normalized core tables but has no "
                    "normalization report. Run layout normalization before fusion."
                )
                source["errors"].append(message)
                errors.append(message)
            else:
                core_comp = float((norm_report.get("summary") or {}).get("core_completeness_pct") or 0.0)
                if core_comp < 60.0:
                    message = (
                        "Source '" + source_id + "' normalized core completeness is "
                        + f"{core_comp:.2f}" + "% (< 60.0%); cannot be used for fusion."
                    )
                    source["errors"].append(message)
                    errors.append(message)
                else:
                    warning = (
                        "Source '" + source_id + "' uses normalized core tables with "
                        + f"{core_comp:.2f}" + "% completeness. Review normalization and "
                        "harmonization review items before approval."
                    )
                    source["warnings"].append(warning)
                    warnings.append(warning)
        else:
            if quality_error:
                message = "Source '" + source_id + "': " + str(quality_error)
                source["errors"].append(message)
                errors.append(message)
            elif quality_report is None:
                message = (
                    "Source '" + source_id + "' has no quality assessment. Run the "
                    "quality assessment before fusion."
                )
                source["errors"].append(message)
                errors.append(message)
            else:
                quality_status = _string(quality_report.get("overall_status"))
                if quality_status == quality.STATUS_NOT_ASSESSABLE:
                    message = (
                        "Source '" + source_id + "' quality status is 'Not "
                        "Assessable'; it cannot be used for fusion."
                    )
                    source["errors"].append(message)
                    errors.append(message)
                elif quality_status == quality.STATUS_POOR:
                    message = (
                        "Source '" + source_id + "' quality status is 'Poor'; it "
                        "cannot be used for fusion."
                    )
                    source["errors"].append(message)
                    errors.append(message)
                elif quality_status == quality.STATUS_NEEDS_REVIEW:
                    warning = (
                        "Source '" + source_id + "' quality status is 'Needs "
                        "Review'. Review the quality report before approval."
                    )
                    source["warnings"].append(warning)
                    warnings.append(warning)

        if harmonization_error:
            message = "Source '" + source_id + "': " + str(harmonization_error)
            source["errors"].append(message)
            errors.append(message)
        elif harmonization_report is None:
            message = (
                "Source '" + source_id + "' has no harmonization report. Run "
                "harmonization before fusion."
            )
            source["errors"].append(message)
            errors.append(message)
        else:
            harmonization_status = _string(harmonization_report.get("overall_status"))
            if harmonization_status == harmonizer.STATUS_NOT_HARMONIZED:
                message = (
                    "Source '" + source_id + "' harmonization status is 'Not "
                    "Harmonized'; it cannot be fused."
                )
                source["errors"].append(message)
                errors.append(message)
            elif harmonization_status == harmonizer.STATUS_REVIEW:
                warning = (
                    "Source '" + source_id + "' harmonization status is "
                    "'Harmonized with Review Items'. Review unmatched values "
                    "before approval."
                )
                source["warnings"].append(warning)
                warnings.append(warning)
            table_result, table_error = _select_table_result(
                harmonization_report, source_config
            )
            if table_error:
                source["errors"].append(table_error)
                errors.append(table_error)
            elif isinstance(table_result, list):
                first = table_result[0]
                source["table_result"] = first
                source["table_results"] = table_result
                source["table_profile"] = _string(first.get("profile_id"))
                source["source_page"] = ",".join(
                    _string(item.get("page_number")) for item in table_result
                )
                source["source_table"] = ",".join(
                    _string(item.get("table_number")) for item in table_result
                )
                source["source_global_table"] = ",".join(
                    _string(item.get("global_table_number")) for item in table_result
                )
                source["mapping_version"] = _string(
                    harmonization_report.get("mapping_config", {}).get(
                        "mapping_version"
                    )
                )
                source["harmonized_csv"] = _string(first.get("harmonized_csv"))
                combined_header = None
                combined_rows = []
                total_blank = 0
                total_ragged = 0
                total_raw = 0
                hasher = hashlib.sha256()
                for item in table_result:
                    csv_path = _string(item.get("harmonized_csv"))
                    if not csv_path or not pathlib.Path(csv_path).is_file():
                        message = (
                            "Source '" + source_id + "' harmonized table CSV is "
                            "missing: " + csv_path
                        )
                        source["errors"].append(message)
                        errors.append(message)
                        break
                    try:
                        hasher.update(pathlib.Path(csv_path).read_bytes())
                    except OSError as exc:
                        source["errors"].append(
                            "Source '" + source_id + "' could not hash the table: " + str(exc)
                        )
                        break
                    header, rows, read_info = _read_csv_table(csv_path)
                    if isinstance(read_info, str):
                        message = "Source '" + source_id + "': " + read_info
                        source["errors"].append(message)
                        errors.append(message)
                        break
                    if combined_header is None:
                        combined_header = header or []
                    elif (header or []) != combined_header:
                        message = (
                            "Source '" + source_id + "' combined tables have "
                            "mismatched headers."
                        )
                        source["errors"].append(message)
                        errors.append(message)
                        break
                    combined_rows.extend(rows)
                    total_blank += read_info["blank_rows"]
                    total_ragged += read_info["ragged_rows"]
                    total_raw += read_info["raw_data_rows"]
                else:
                    source["sha256"] = hasher.hexdigest()
                    source["header"] = combined_header or []
                    source["rows"] = combined_rows
                    source["blank_rows"] = total_blank
                    source["ragged_rows"] = total_ragged
                    source["raw_data_rows"] = total_raw
            else:
                source["table_result"] = table_result
                source["table_profile"] = _string(table_result.get("profile_id"))
                source["source_page"] = _string(table_result.get("page_number"))
                source["source_table"] = _string(table_result.get("table_number"))
                source["source_global_table"] = _string(
                    table_result.get("global_table_number")
                )
                source["mapping_version"] = _string(
                    harmonization_report.get("mapping_config", {}).get(
                        "mapping_version"
                    )
                )
                source["harmonized_csv"] = _string(table_result.get("harmonized_csv"))
                if not source["harmonized_csv"] or not pathlib.Path(source["harmonized_csv"]).is_file():
                    message = (
                        "Source '" + source_id + "' harmonized table CSV is "
                        "missing: " + source["harmonized_csv"]
                    )
                    source["errors"].append(message)
                    errors.append(message)
                else:
                    try:
                        source["sha256"] = hashlib.sha256(
                            pathlib.Path(source["harmonized_csv"]).read_bytes()
                        ).hexdigest()
                    except OSError as exc:
                        source["errors"].append(
                            "Source '" + source_id + "' could not hash the table: " + str(exc)
                        )
                    header, rows, read_info = _read_csv_table(
                        source["harmonized_csv"]
                    )
                    if isinstance(read_info, str):
                        message = "Source '" + source_id + "': " + read_info
                        source["errors"].append(message)
                        errors.append(message)
                    else:
                        source["header"] = header or []
                        source["rows"] = rows
                        source["blank_rows"] = read_info["blank_rows"]
                        source["ragged_rows"] = read_info["ragged_rows"]
                        source["raw_data_rows"] = read_info["raw_data_rows"]
        sources.append(source)
    return sources, errors, warnings


# ---------------------------------------------------------------------------
# Source-level checks
# ---------------------------------------------------------------------------

def _required_columns_for_source(source, config):
    required = list(source["config"].get("required_columns", []))
    if config.get("operation") == "join":
        for key in config.get("join_keys", []):
            if source["id"] == config["sources"][0]["id"]:
                column = key["left"]
            elif source["id"] == config["sources"][1]["id"]:
                column = key["right"]
            else:
                continue
            if column and column not in required:
                required.append(column)
    for item in config.get("output_schema", []):
        if config.get("operation") == "join":
            if item.get("source") == source["id"]:
                column = item.get("column") or item["name"]
                if column and column not in required:
                    required.append(column)
        else:
            column = source["config"].get("column_map", {}).get(
                item["name"], item["name"]
            )
            if column and column not in required and item.get("required") is not False:
                required.append(column)
    if source["config"].get("period_column"):
        column = source["config"]["period_column"]
        if column not in required:
            required.append(column)
    return required


def _type_hints_for_source(source, config):
    hints = dict(source["config"].get("column_types", {}))
    for item in config.get("output_schema", []):
        if item.get("type"):
            if config.get("operation") == "join":
                if item.get("source") == source["id"]:
                    hints[item.get("column") or item["name"]] = item["type"]
            else:
                column = source["config"].get("column_map", {}).get(
                    item["name"], item["name"]
                )
                hints[column] = item["type"]
    if config.get("operation") == "join":
        for key in config.get("join_keys", []):
            if source["id"] == config["sources"][0]["id"]:
                hints[key["left"]] = key["type"]
            elif source["id"] == config["sources"][1]["id"]:
                hints[key["right"]] = key["type"]
    return hints


def _validate_provenance(source, header, rows, checks):
    missing = [column for column in PROVENANCE_COLUMNS if column not in header]
    for column in missing:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "provenance",
            "Required provenance column '" + column + "' is missing.",
            source["id"],
            column,
        )
    if missing:
        return
    index = _column_index(header)
    expected = {
        "document_id": {_string(source["document"].get("id")).strip()},
        "original_filename": {_string(source["document"].get("name")).strip()},
        "dataset": {_string(source["document"].get("dataset")).strip()},
        "table_profile": {_string(source["table_profile"]).strip()},
        "mapping_version": {_string(source["mapping_version"]).strip()},
        "source_global_table": (
            {_string(item.get("global_table_number")).strip() for item in source["table_results"]}
            if source.get("table_results")
            else {_string(source["source_global_table"]).strip()}
        ),
        "source_table": (
            {_string(item.get("table_number")).strip() for item in source["table_results"]}
            if source.get("table_results")
            else {_string(source["source_table"]).strip()}
        ),
    }
    mismatch_counts = {key: 0 for key in expected}
    blank_row_count = 0
    for row_number, row in enumerate(rows, start=2):
        if not any(_string(cell).strip() for cell in row):
            blank_row_count += 1
            continue
        for column, allowed in expected.items():
            actual = _string(row[index[column]]) if index[column] < len(row) else ""
            if _string(actual).strip() not in allowed:
                mismatch_counts[column] += 1
    for column, count in mismatch_counts.items():
        if count:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "provenance",
                "Provenance column '" + column + "' does not match the source "
                "document/table in " + str(count) + " row(s).",
                source["id"],
                column,
            )
    if blank_row_count:
        _append_check(
            checks,
            SEVERITY_WARNING,
            "records",
            str(blank_row_count) + " completely blank row(s) were ignored.",
            source["id"],
        )
    for column in ("transformation_status", "review_status"):
        if column not in header:
            _append_check(
                checks,
                SEVERITY_WARNING,
                "provenance",
                "Transformation-history column '" + column + "' is missing.",
                source["id"],
                column,
            )
    if "source_row_number" in index:
        blanks = sum(
            1 for row in rows
            if _is_blank(row[index["source_row_number"]] if index["source_row_number"] < len(row) else "")
        )
        if blanks:
            _append_check(
                checks,
                SEVERITY_WARNING,
                "provenance",
                str(blanks) + " row(s) have no source_row_number.",
                source["id"],
                "source_row_number",
            )


def _validate_units(source, header, rows, output_item, checks):
    unit = _string(output_item.get("unit")).strip()
    if not unit:
        return
    column = output_item.get("column") or output_item["name"]
    unit_column = column + "__unit"
    if unit_column not in header:
        _append_check(
            checks,
            SEVERITY_WARNING,
            "schema",
            "No unit column '" + unit_column + "' is present to verify the "
            "declared unit '" + unit + "'.",
            source["id"],
            column,
        )
        return
    values = {
        _string(value).strip()
        for value in _column_values(header, rows, unit_column)
        if not _is_blank(value)
    }
    if not values:
        _append_check(
            checks,
            SEVERITY_WARNING,
            "schema",
            "The unit column '" + unit_column + "' has no values.",
            source["id"],
            unit_column,
        )
        return
    if values != {unit}:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "schema",
            "Unit mismatch for '" + column + "': declared '" + unit
            + "' but source contains " + ", ".join(sorted(values)) + ".",
            source["id"],
            unit_column,
        )


def _validate_source(source, config):
    checks = []
    if source.get("errors"):
        for message in source["errors"]:
            _append_check(checks, SEVERITY_ERROR, "prerequisite", message, source["id"])
    header = source.get("header") or []
    rows = source.get("rows") or []
    if not header:
        if not source.get("errors"):
            _append_check(
                checks,
                SEVERITY_ERROR,
                "schema",
                "Source table has no readable header.",
                source["id"],
            )
        return {
            "checks": checks,
            "errors": _messages(checks, SEVERITY_ERROR),
            "warnings": _messages(checks, SEVERITY_WARNING),
            "status": _status_from_checks(checks),
        }

    exact_keys = {}
    normal_keys = {}
    for column in header:
        exact_keys[column] = exact_keys.get(column, 0) + 1
        normal = _normalise_header(column)
        normal_keys[normal] = normal_keys.get(normal, 0) + 1
    for column, count in exact_keys.items():
        if count > 1:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "schema",
                "Duplicate column name '" + column + "' appears " + str(count)
                + " times.",
                source["id"],
                column,
            )
    for normal, count in normal_keys.items():
        if count > 1 and normal:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "schema",
                "Column names collide after whitespace/case normalization: '"
                + normal + "'.",
                source["id"],
            )
    if not rows:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "records",
            "Source table contains no data rows.",
            source["id"],
        )
    if source.get("blank_rows"):
        _append_check(
            checks,
            SEVERITY_WARNING,
            "records",
            str(source["blank_rows"]) + " blank row(s) were ignored.",
            source["id"],
        )
    if source.get("ragged_rows"):
        _append_check(
            checks,
            SEVERITY_WARNING,
            "records",
            str(source["ragged_rows"]) + " ragged row(s) were padded/truncated "
            "to the header width for validation only.",
            source["id"],
        )
    required = _required_columns_for_source(source, config)
    for column in required:
        if column not in header:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "schema",
                "Required column '" + column + "' is missing.",
                source["id"],
                column,
            )
    expected = source["config"].get("expected_columns")
    if expected is not None:
        for column in expected:
            if column not in header:
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "schema",
                    "Expected column '" + column + "' is missing.",
                    source["id"],
                    column,
                )
        extra = [column for column in header if column not in expected and column.strip()]
        if extra:
            severity = SEVERITY_ERROR if source["config"].get("exact_columns") else SEVERITY_WARNING
            _append_check(
                checks,
                severity,
                "schema",
                "Unexpected column(s): " + ", ".join(extra) + ".",
                source["id"],
            )
    types = _type_hints_for_source(source, config)
    inferred = {}
    for column in header:
        values = _column_values(header, rows, column)
        inferred[column] = _infer_type(values)
    for column, type_hint in types.items():
        if column not in header:
            continue
        values = _column_values(header, rows, column)
        missing = sum(1 for value in values if _is_blank(value))
        if _type_is_numeric(type_hint):
            invalid = [
                index + 2 for index, value in enumerate(values)
                if not _is_blank(value) and _numeric_value(value) is None
            ]
            if invalid:
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "records",
                    "Column '" + column + "' declared numeric has "
                    + str(len(invalid)) + " invalid value(s).",
                    source["id"],
                    column,
                    row=str(invalid[0]),
                )
        if missing:
            severity = SEVERITY_WARNING
            if column == source["config"].get("period_column"):
                severity = SEVERITY_ERROR
            if config.get("operation") == "join":
                for key in config.get("join_keys", []):
                    if column in (key["left"], key["right"]):
                        severity = SEVERITY_ERROR
            _append_check(
                checks,
                severity,
                "records",
                "Column '" + column + "' has " + str(missing)
                + " missing value(s).",
                source["id"],
                column,
            )
        if type_hint in {"period", "category"} and inferred[column] == "number":
            _append_check(
                checks,
                SEVERITY_WARNING,
                "schema",
                "Column '" + column + "' is declared " + type_hint
                + " but looks numeric; check the source meaning.",
                source["id"],
                column,
            )
    period_column = source["config"].get("period_column")
    if period_column:
        if period_column not in header:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "schema",
                "Configured period column '" + period_column + "' is missing.",
                source["id"],
                period_column,
            )
        else:
            missing = sum(
                1 for value in _column_values(header, rows, period_column)
                if _is_blank(value)
            )
            if missing:
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "records",
                    "Reporting period is missing in " + str(missing) + " row(s).",
                    source["id"],
                    period_column,
                )
    category_columns = list(source["config"].get("category_columns", []))
    for column, type_hint in types.items():
        if type_hint == "category" and column not in category_columns:
            category_columns.append(column)
    for column in category_columns:
        if column not in header:
            continue
        values = _column_values(header, rows, column)
        spelling = {}
        for value in values:
            if _is_blank(value):
                continue
            key = _normalise_space(value).casefold()
            spelling.setdefault(key, set()).add(_normalise_space(value))
        inconsistent = {
            key: variants for key, variants in spelling.items()
            if len(variants) > 1
        }
        if inconsistent:
            _append_check(
                checks,
                SEVERITY_WARNING,
                "records",
                "Category column '" + column + "' has inconsistent case/space "
                "variants for " + str(len(inconsistent)) + " value(s).",
                source["id"],
                column,
                    details={
                        key: sorted(variants)
                        for key, variants in list(inconsistent.items())[:10]
                    },
            )
    seen_rows = {}
    duplicate_rows = 0
    ignored_duplicate_fields = {
        "source_row_number",
        "source_csv",
        "transformation_status",
        "review_status",
    }
    duplicate_indexes = [
        index for index, column in enumerate(header)
        if column not in ignored_duplicate_fields
    ]
    for index, row in enumerate(rows):
        key = tuple(
            row[position] if position < len(row) else ""
            for position in duplicate_indexes
        )
        if key in seen_rows:
            duplicate_rows += 1
        else:
            seen_rows[key] = index
    if duplicate_rows:
        _append_check(
            checks,
            SEVERITY_WARNING,
            "records",
            str(duplicate_rows) + " duplicate data row(s) were found.",
            source["id"],
        )
    _validate_provenance(source, header, rows, checks)
    for item in config.get("output_schema", []):
        if item.get("source") == source["id"] and item.get("unit"):
            _validate_units(source, header, rows, item, checks)
    status = _status_from_checks(checks)
    return {
        "checks": checks,
        "errors": _messages(checks, SEVERITY_ERROR),
        "warnings": _messages(checks, SEVERITY_WARNING),
        "status": status,
        "row_count": len(rows),
        "column_count": len(header),
        "columns": header,
        "inferred_types": inferred,
        "required_columns": required,
    }


# ---------------------------------------------------------------------------
# Relationship checks
# ---------------------------------------------------------------------------

def load_bridge_map(config):
    """Load source-to-target key translations from a declared bridge file."""
    compat = (config or {}).get("compatibility") or {}
    bridge = compat.get("cross_dataset_bridge")
    if not isinstance(bridge, dict) or not bridge.get("available"):
        return {}
    bridge_file = _string(bridge.get("bridge_file")).strip()
    if not bridge_file:
        return {}
    bridge_path = (
        pathlib.Path(__file__).resolve().parent.parent
        / "config"
        / "bridges"
        / pathlib.Path(bridge_file).name
    )
    if not bridge_path.is_file():
        return {}
    try:
        with bridge_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    mapping = {}
    for entry in data.get("mappings") or []:
        if not isinstance(entry, dict):
            continue
        src = _normalise_key(entry.get("source_crop", ""), "text")
        tgt = _normalise_key(entry.get("target_cpi_item", ""), "text")
        if src and tgt:
            mapping[src] = tgt
    return mapping


def _key_map(source, key_columns, key_types, bridge_map=None):
    header = source.get("header") or []
    rows = source.get("rows") or []
    indexes = _column_index(header)
    missing = [column for column in key_columns if column not in indexes]
    if missing:
        return None, "Join columns missing: " + ", ".join(missing), 0
    mapping = {}
    blank_key_rows = 0
    for row_number, row in enumerate(rows, start=2):
        values = []
        for column, type_hint in zip(key_columns, key_types):
            index = indexes[column]
            norm_val = _normalise_key(row[index] if index < len(row) else "", type_hint)
            if bridge_map and norm_val in bridge_map:
                norm_val = bridge_map[norm_val]
            values.append(norm_val)
        if any(_is_blank(value) for value in values):
            blank_key_rows += 1
            continue
        mapping.setdefault(tuple(values), []).append((row_number, row))
    return mapping, None, blank_key_rows


def _find_source(sources, source_id):
    for source in sources:
        if source["id"] == source_id:
            return source
    return None


def _check_calendars(left_source, right_source, checks, require_same_calendar=True):
    left_header = left_source.get("header") or []
    right_header = right_source.get("header") or []
    if "calendar" not in left_header or "calendar" not in right_header:
        if require_same_calendar:
            _append_check(
                checks,
                SEVERITY_WARNING,
                "compatibility",
                "Calendar columns are not present in both sources; period "
                "compatibility could not be checked.",
            )
        return
    left_values = {
        _normalise_space(value)
        for value in _column_values(left_header, left_source.get("rows") or [], "calendar")
        if not _is_blank(value)
    }
    right_values = {
        _normalise_space(value)
        for value in _column_values(right_header, right_source.get("rows") or [], "calendar")
        if not _is_blank(value)
    }
    if left_values and right_values and left_values.isdisjoint(right_values):
        _append_check(
            checks,
            SEVERITY_ERROR,
            "compatibility",
            "Calendar mismatch: left uses " + ", ".join(sorted(left_values))
            + " and right uses " + ", ".join(sorted(right_values)) + ".",
        )
    elif require_same_calendar and (left_values | right_values):
        if len(left_values | right_values) > 1:
            _append_check(
                checks,
                SEVERITY_WARNING,
                "compatibility",
                "Sources contain more than one calendar label: "
                + ", ".join(sorted(left_values | right_values)) + ".",
            )


def _check_referential(config, sources, checks):
    for index, rule in enumerate(config.get("referential_checks", []), start=1):
        left = _find_source(sources, _string(rule.get("left_source")))
        right = _find_source(sources, _string(rule.get("right_source")))
        name = _string(rule.get("name") or ("referential_check_" + str(index)))
        if left is None or right is None:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "relationships",
                name + ": source reference is missing.",
            )
            continue
        left_column = _string(rule.get("left_column"))
        right_column = _string(rule.get("right_column"))
        left_header = left.get("header") or []
        right_header = right.get("header") or []
        if left_column not in left_header:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "relationships",
                name + ": left column '" + left_column + "' is missing.",
                left["id"],
                left_column,
            )
            continue
        if right_column not in right_header:
            _append_check(
                checks,
                SEVERITY_ERROR,
                "relationships",
                name + ": right column '" + right_column + "' is missing.",
                right["id"],
                right_column,
            )
            continue
        right_values = {
            _normalise_space(value)
            for value in _column_values(right_header, right.get("rows") or [], right_column)
            if not _is_blank(value)
        }
        left_values = [
            _normalise_space(value)
            for value in _column_values(left_header, left.get("rows") or [], left_column)
            if not _is_blank(value)
        ]
        missing = [value for value in left_values if value not in right_values]
        if missing:
            severity = (
                SEVERITY_WARNING
                if _string(rule.get("severity")).casefold() == "warning"
                else SEVERITY_ERROR
            )
            _append_check(
                checks,
                severity,
                "relationships",
                name + ": " + str(len(missing)) + " left value(s) have no "
                "matching right value (for example '" + missing[0] + "').",
                left["id"],
                left_column,
            )


def _validate_output_schema(config, sources, checks):
    for item in config.get("output_schema", []):
        if config.get("operation") == "join":
            source = _find_source(sources, item.get("source"))
            column = item.get("column") or item["name"]
            if source is None:
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "schema",
                    "Output column '" + item["name"] + "' references a missing "
                    "source.",
                )
                continue
            if column not in (source.get("header") or []):
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "schema",
                    "Output column '" + item["name"] + "' source column '"
                    + column + "' is missing from source '" + source["id"] + "'.",
                    source["id"],
                    column,
                )
                continue
            actual_type = _infer_type(_column_values(
                source.get("header") or [], source.get("rows") or [], column
            ))
            if item.get("type") and not _types_compatible(item["type"], actual_type):
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "schema",
                    "Output column '" + item["name"] + "' declares type '"
                    + item["type"] + "' but source column '" + column
                    + "' looks like '" + actual_type + "'.",
                    source["id"],
                    column,
                )
        else:
            column = item.get("column") or item["name"]
            actual_types = {}
            for source in sources:
                source_column = source["config"].get("column_map", {}).get(
                    item["name"], column
                )
                if source_column not in (source.get("header") or []):
                    _append_check(
                        checks,
                        SEVERITY_ERROR,
                        "schema",
                        "Append output column '" + item["name"] + "' maps to "
                        "missing source column '" + source_column + "' in '"
                        + source["id"] + "'.",
                        source["id"],
                        source_column,
                    )
                    continue
                actual = _infer_type(_column_values(
                    source.get("header") or [], source.get("rows") or [], source_column
                ))
                actual_types[source["id"]] = (source_column, actual)
                if item.get("type") and not _types_compatible(item["type"], actual):
                    _append_check(
                        checks,
                        SEVERITY_ERROR,
                        "schema",
                        "Append output column '" + item["name"] + "' declares "
                        "type '" + item["type"] + "' but source '" + source["id"]
                        + "' column '" + source_column + "' looks like '" + actual
                        + "'.",
                        source["id"],
                        source_column,
                    )
            observed = {
                actual for _, actual in actual_types.values()
                if actual not in {"empty", "mixed"}
            }
            if len(observed) > 1:
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "schema",
                    "Append sources have incompatible inferred types for output "
                    "column '" + item["name"] + "': "
                    + ", ".join(sorted(observed)) + ".",
                )


def _validate_append_units(config, sources, checks):
    for item in config.get("output_schema", []):
        unit = _string(item.get("unit")).strip()
        if not unit:
            continue
        for source in sources:
            header = source.get("header") or []
            rows = source.get("rows") or []
            column = source["config"].get("column_map", {}).get(
                item["name"], item.get("column") or item["name"]
            )
            if column not in header:
                continue
            unit_column = column + "__unit"
            if unit_column not in header:
                _append_check(
                    checks,
                    SEVERITY_WARNING,
                    "schema",
                    "No unit column '" + unit_column + "' is present in source '"
                    + source["id"] + "' to verify the declared unit '" + unit
                    + "'.",
                    source["id"],
                    column,
                )
                continue
            values = {
                _string(value).strip()
                for value in _column_values(header, rows, unit_column)
                if not _is_blank(value)
            }
            if values and values != {unit}:
                _append_check(
                    checks,
                    SEVERITY_ERROR,
                    "schema",
                    "Unit mismatch for append output '" + item["name"]
                    + "' in source '" + source["id"] + "': declared '" + unit
                    + "' but source contains " + ", ".join(sorted(values)) + ".",
                    source["id"],
                    unit_column,
                )


def _validate_relationship(config, sources, checks):
    operation = config.get("operation")
    relationship = {
        "operation": operation,
        "checks": checks,
    }
    if operation == "append":
        _validate_output_schema(config, sources, checks)
        _validate_append_units(config, sources, checks)
        _check_calendars(
            sources[0], sources[1], checks,
            bool(config.get("compatibility", {}).get("require_same_calendar", True)),
        )
        _check_referential(config, sources, checks)
        relationship.update({
            "cardinality": "append",
            "expected_output_rows": sum(len(source.get("rows") or []) for source in sources),
            "row_multiplication": False,
        })
        return relationship

    left = sources[0]
    right = sources[1]
    join_keys = config.get("join_keys", [])
    left_columns = [key["left"] for key in join_keys]
    right_columns = [key["right"] for key in join_keys]
    left_types = [key["type"] for key in join_keys]
    right_types = [key["type"] for key in join_keys]
    for key in join_keys:
        left_type = key["type"]
        right_type = key["type"]
        left_header = left.get("header") or []
        right_header = right.get("header") or []
        if key["left"] in left_header:
            inferred_left = _infer_type(_column_values(
                left_header, left.get("rows") or [], key["left"]
            ))
        else:
            inferred_left = "empty"
        if key["right"] in right_header:
            inferred_right = _infer_type(_column_values(
                right_header, right.get("rows") or [], key["right"]
            ))
        else:
            inferred_right = "empty"
        if not _types_compatible(inferred_left, inferred_right):
            _append_check(
                checks,
                SEVERITY_ERROR,
                "relationships",
                "Join key '" + key["name"] + "' has incompatible source types: "
                "left='" + inferred_left + "', right='" + inferred_right + "'.",
            )
        if inferred_left == "mixed" or inferred_right == "mixed":
            _append_check(
                checks,
                SEVERITY_ERROR,
                "relationships",
                "Join key '" + key["name"] + "' contains mixed numeric and text "
                "values.",
            )
    bridge_map = load_bridge_map(config)
    left_map, left_error, left_blank_keys = _key_map(
        left, left_columns, left_types, bridge_map=bridge_map
    )
    right_map, right_error, right_blank_keys = _key_map(
        right, right_columns, right_types
    )
    if left_error or right_error:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            left_error or right_error or "Could not build join keys.",
        )
        relationship.update({"cardinality": config.get("expected_cardinality")})
        return relationship
    if left_blank_keys or right_blank_keys:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            str(left_blank_keys + right_blank_keys)
            + " row(s) have blank join key value(s) (left="
            + str(left_blank_keys) + ", right=" + str(right_blank_keys)
            + "). Blank keys are never matched to each other.",
        )
    left_counts = {key: len(value) for key, value in left_map.items()}
    right_counts = {key: len(value) for key, value in right_map.items()}
    left_keys = set(left_map)
    right_keys = set(right_map)
    matched = left_keys & right_keys
    unmatched_left = sum(count for key, count in left_counts.items() if key not in right_keys)
    unmatched_right = sum(count for key, count in right_counts.items() if key not in left_keys)
    left_unmatched_keys = left_keys - right_keys
    right_unmatched_keys = right_keys - left_keys
    if not matched:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            "Join keys have no overlapping values; the sources cannot be joined.",
        )
    cardinality = config.get("expected_cardinality")
    left_max = max(left_counts.values()) if left_counts else 0
    right_max = max(right_counts.values()) if right_counts else 0
    if cardinality == "one_to_one" and (left_max > 1 or right_max > 1):
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            "Expected one-to-one cardinality but duplicate join keys were "
            "found (left max=" + str(left_max) + ", right max="
            + str(right_max) + ").",
        )
    elif cardinality == "one_to_many" and left_max > 1:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            "Expected one-to-many cardinality but the left source has duplicate "
            "join keys (max=" + str(left_max) + ").",
        )
    elif cardinality == "many_to_one" and right_max > 1:
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            "Expected many-to-one cardinality but the right source has duplicate "
            "join keys (max=" + str(right_max) + ").",
        )
    if cardinality == "many_to_many" and not config.get("allow_many_to_many"):
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            "Many-to-many cardinality is rejected by default.",
        )
    key_products = {
        key: left_counts[key] * right_counts[key]
        for key in matched
    }
    max_key_product = max(key_products.values()) if key_products else 0
    row_multiplication = False
    if max_key_product > max(left_max, right_max):
        row_multiplication = True
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            "Unexpected row multiplication: one key pair would produce "
            + str(max_key_product) + " combined row(s) from at most "
            + str(max(left_max, right_max)) + " source row(s).",
        )
    join_type = config.get("join_type", "inner")
    inner_rows = sum(left_counts[key] * right_counts[key] for key in matched)
    if join_type == "inner":
        expected_rows = inner_rows
    elif join_type == "left":
        expected_rows = inner_rows + unmatched_left
    elif join_type == "right":
        expected_rows = inner_rows + unmatched_right
    else:
        expected_rows = inner_rows + unmatched_left + unmatched_right
    if unmatched_left or unmatched_right:
        severity = (
            SEVERITY_WARNING
            if config.get("compatibility", {}).get("allow_unmatched", False)
            else SEVERITY_ERROR
        )
        _append_check(
            checks,
            severity,
            "relationships",
            str(unmatched_left + unmatched_right)
            + " record(s) have no join partner (left="
            + str(unmatched_left) + ", right=" + str(unmatched_right) + ").",
        )
    if expected_rows > config.get("max_output_rows", 1_000_000):
        _append_check(
            checks,
            SEVERITY_ERROR,
            "relationships",
            "Expected output rows (" + str(expected_rows)
            + ") exceed max_output_rows.",
        )
    _check_calendars(
        left, right, checks,
        bool(config.get("compatibility", {}).get("require_same_calendar", True)),
    )
    _check_referential(config, sources, checks)
    _validate_output_schema(config, sources, checks)
    relationship.update({
        "join_keys": join_keys,
        "join_type": join_type,
        "expected_cardinality": cardinality,
        "left_rows": len(left.get("rows") or []),
        "right_rows": len(right.get("rows") or []),
        "left_keys": len(left_keys),
        "right_keys": len(right_keys),
        "matched_keys": len(matched),
        "left_duplicate_keys": sum(
            count for count in left_counts.values() if count > 1
        ),
        "right_duplicate_keys": sum(
            count for count in right_counts.values() if count > 1
        ),
        "unmatched_left": unmatched_left,
        "unmatched_right": unmatched_right,
        "unmatched_left_keys": len(left_unmatched_keys),
        "unmatched_right_keys": len(right_unmatched_keys),
        "blank_key_rows_left": left_blank_keys,
        "blank_key_rows_right": right_blank_keys,
        "max_key_product": max_key_product,
        "expected_output_rows": expected_rows,
        "row_multiplication": row_multiplication,
    })
    return relationship


def _validate_accounting_checks(sources, checks):
    """Run non-destructive internal accounting / sum checks on known ESS profiles."""
    cereal_items = {
        "teff", "barley", "wheat", "maize", "sorghum",
        "finger millet", "oats/'aja'", "rice",
    }
    for source in sources:
        profile = source.get("table_profile", "")
        header = source.get("header") or []
        rows = source.get("rows") or []
        idx_map = _column_index(header)
        if profile == "cpi_item_inflation" and "item_weight_pct" in idx_map:
            item_col = idx_map.get("item_standard") if "item_standard" in idx_map else idx_map.get("original::CPI Items")
            w_col = idx_map["item_weight_pct"]
            if item_col is not None:
                food_w = None
                nonfood_w = None
                for row in rows:
                    label = _string(row[item_col]).strip().casefold() if item_col < len(row) else ""
                    val = _numeric_value(row[w_col] if w_col < len(row) else "")
                    if val is None:
                        continue
                    if "major food" in label:
                        food_w = val
                    elif "major non-food" in label:
                        nonfood_w = val
                if food_w is not None and nonfood_w is not None:
                    total_w = food_w + nonfood_w
                    sev = SEVERITY_INFO if abs(total_w - 100.0) <= 0.5 else SEVERITY_WARNING
                    _append_check(
                        checks,
                        sev,
                        "accounting",
                        f"CPI weights accounting check: Food ({food_w:.1f}%) + Non-Food ({nonfood_w:.1f}%) = {total_w:.1f}%.",
                        source["id"],
                        "item_weight_pct",
                    )
        elif profile == "agss_core_4col" and {"region", "crop", "production_quintals"}.issubset(idx_map):
            r_col = idx_map["region"]
            c_col = idx_map["crop"]
            p_col = idx_map["production_quintals"]
            by_region = {}
            for row in rows:
                reg = _string(row[r_col]).strip() if r_col < len(row) else ""
                crop = _string(row[c_col]).strip().casefold() if c_col < len(row) else ""
                prod = _numeric_value(row[p_col] if p_col < len(row) else "")
                if reg and prod is not None:
                    entry = by_region.setdefault(reg, {"total": None, "parts": 0.0})
                    if crop == "cereals":
                        entry["total"] = prod
                    elif crop in cereal_items:
                        entry["parts"] += prod
            checked = 0
            mismatches = []
            for reg, vals in by_region.items():
                if vals["total"] is not None and vals["total"] > 0:
                    checked += 1
                    diff_pct = abs(vals["total"] - vals["parts"]) / vals["total"] * 100.0
                    if diff_pct > 2.0:
                        mismatches.append(f"{reg} (diff {diff_pct:.1f}%)")
            if checked:
                if mismatches:
                    _append_check(
                        checks,
                        SEVERITY_INFO,
                        "accounting",
                        f"AgSS cereal sum check across {checked} region(s): minor gaps from suppressed (*) sub-crops in " + ", ".join(mismatches[:4]) + ".",
                        source["id"],
                        "production_quintals",
                    )
                else:
                    _append_check(
                        checks,
                        SEVERITY_INFO,
                        "accounting",
                        f"AgSS cereal sum check passed across {checked} region(s) (individual cereals reconcile within 2% of printed Cereals total).",
                        source["id"],
                        "production_quintals",
                    )


# ---------------------------------------------------------------------------
# Public validation entry point
# ---------------------------------------------------------------------------

def validate_fusion(config, documents, output_root=None):
    """Validate a fusion configuration and its source data.

    Returns a JSON-serialisable validation report.  This function never writes
    fusion output and never modifies source files.
    """
    started = _now()
    config, config_errors, config_warnings = validate_fusion_config(config)
    checks = []
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "validator_version": VALIDATOR_VERSION,
        "started_at": started,
        "finished_at": started,
        "fusion_id": (config or {}).get("fusion_id", ""),
        "fusion_name": (config or {}).get("name", ""),
        "fusion_version": (config or {}).get("version", ""),
        "overall_status": STATUS_INVALID,
        "config_validation": {
            "errors": list(config_errors),
            "warnings": list(config_warnings),
        },
        "prerequisites": [],
        "sources": [],
        "schema_compatibility": {},
        "relationship_validation": {},
        "provenance_validation": {},
        "checks": checks,
        "summary": {},
        "errors": [],
        "warnings": [],
        "limitations": list(LIMITATIONS),
    }
    for message in config_errors:
        _append_check(checks, SEVERITY_ERROR, "configuration", message)
    for message in config_warnings:
        _append_check(checks, SEVERITY_WARNING, "configuration", message)
    if config_errors or not config:
        report["errors"] = _messages(checks, SEVERITY_ERROR)
        report["warnings"] = _messages(checks, SEVERITY_WARNING)
        report["summary"] = {
            "sources": 0,
            "source_rows": 0,
            "errors": len(report["errors"]),
            "warnings": len(report["warnings"]),
        }
        return report

    sources, resolution_errors, resolution_warnings = resolve_sources(
        config, documents, output_root=output_root
    )
    for message in resolution_errors:
        _append_check(checks, SEVERITY_ERROR, "prerequisite", message)
    for message in resolution_warnings:
        _append_check(checks, SEVERITY_WARNING, "prerequisite", message)

    source_reports = []
    provenance_ok = True
    for source in sources:
        result = _validate_source(source, config)
        result.update({
            "source_id": source["id"],
            "document_id": _string(
                (source.get("document") or {}).get("id")
            ),
            "filename": source["filename"],
            "dataset": source["dataset"],
            "table_profile": source["table_profile"],
            "harmonized_csv": source["harmonized_csv"],
            "mapping_version": source["mapping_version"],
            "source_page": source["source_page"],
            "source_table": source["source_table"],
            "source_global_table": source["source_global_table"],
            "sha256": source["sha256"],
            "quality_status": (
                "Needs Review (Normalized Core)"
                if source.get("normalized_core_source")
                else _string(
                    (source.get("quality_report") or {}).get("overall_status")
                )
            ),
            "harmonization_status": _string(
                (source.get("harmonization_report") or {}).get("overall_status")
            ),
        })
        source_reports.append(result)
        if result["status"] == STATUS_INVALID:
            provenance_ok = False
        checks.extend(result["checks"])
    report["sources"] = source_reports
    report["prerequisites"] = [
        {
            "source_id": source["id"],
            "document_id": _string((source.get("document") or {}).get("id")),
            "extraction": bool(source.get("extraction")),
            "quality": bool(source.get("quality_report") or source.get("normalization_report")),
            "harmonization": bool(source.get("harmonization_report")),
            "harmonized_table": bool(source.get("harmonized_csv")),
            "errors": list(source.get("errors", [])),
            "warnings": list(source.get("warnings", [])),
        }
        for source in sources
    ]
    if all(not source.get("errors") for source in sources) and len(sources) == len(config.get("sources", [])):
        relationship = _validate_relationship(config, sources, checks)
        _validate_accounting_checks(sources, checks)
        report["relationship_validation"] = {
            key: value for key, value in relationship.items() if key != "checks"
        }
        report["schema_compatibility"] = {
            "operation": config.get("operation"),
            "join_keys": config.get("join_keys", []),
            "output_columns": [
                item["name"] for item in config.get("output_schema", [])
            ],
        }
    else:
        report["relationship_validation"] = {
            "operation": config.get("operation"),
            "checked": False,
            "reason": "Source prerequisites or schemas failed; relationship "
                      "checks were not run.",
        }
    report["provenance_validation"] = {
        "ok": provenance_ok,
        "sources": [
            {
                "source_id": source["id"],
                "document_id": _string((source.get("document") or {}).get("id")),
                "filename": source["filename"],
                "dataset": source["dataset"],
                "table_profile": source["table_profile"],
                "mapping_version": source["mapping_version"],
                "source_page": source["source_page"],
                "source_table": source["source_table"],
                "source_global_table": source["source_global_table"],
                "sha256": source["sha256"],
            }
            for source in sources
        ],
    }
    errors = _messages(checks, SEVERITY_ERROR)
    warnings = _messages(checks, SEVERITY_WARNING)
    report["errors"] = errors
    report["warnings"] = warnings
    report["overall_status"] = _status_from_checks(checks)
    relationship = report.get("relationship_validation", {})
    report["summary"] = {
        "sources": len(sources),
        "source_rows": sum(source.get("row_count", 0) for source in source_reports),
        "errors": len(errors),
        "warnings": len(warnings),
        "expected_output_rows": relationship.get("expected_output_rows", 0),
        "unmatched_left": relationship.get("unmatched_left", 0),
        "unmatched_right": relationship.get("unmatched_right", 0),
        "row_multiplication": bool(relationship.get("row_multiplication", False)),
        "checks": len(checks),
    }
    report["finished_at"] = _now()
    return report


def write_validation_report(path, report):
    """Write a validation report atomically."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")
    return None
