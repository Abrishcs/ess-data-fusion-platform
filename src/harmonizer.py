"""ESS Data Fusion — Configuration-Driven Data Harmonization Engine (Task 05).

Transforms the extracted tables produced by ``src/extractor.py`` into
dataset-specific, documented structures using a JSON mapping configuration.
Outputs are written under::

    data/processed/{document_id}/harmonized/
        harmonized_tables/
            table_001_page_0005_table_002.csv
            ...
        harmonization_report.json
        mapping_log.csv
        harmonization_summary.txt

Design principles
-----------------
* Read-only with respect to extraction artefacts.  The original PDF, extracted
  table CSVs, extraction metadata and quality reports are never modified.
* CPI and AgSS are harmonized separately.  There is no cross-dataset join,
  forced common schema, commodity equivalence, or artificial relationship.
* Every mapped cell keeps its original source column and original value.  The
  standardized value is written beside the original value.
* Every transformation records a mapping rule and the mapping version.
* Periods are normalized only through explicit, documented rules.  Years are
  never guessed and no calendar conversion is performed.
* Unit conversions happen only when a numerical factor is explicitly
  configured.  The source unit, target unit and factor are logged.
* Classification/value mappings are applied only when configured.  Unmatched
  values are left unmatched and flagged for review.

Public API
----------
config_path_for_dataset(dataset) -> pathlib.Path
load_config(dataset, config_path=None) -> (config | None, errors, warnings)
validate_config(config, expected_dataset=None) -> (config | None, errors, warnings)
harmonize_document(document_id, document_meta, config=None, config_path=None,
                   output_root=None) -> dict
load_harmonization_report(document_id, output_root=None) -> (dict | None, str | None)
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import unicodedata
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

# ---------------------------------------------------------------------------
# Path setup — harmonizer.py lives in src/; project root is one level up.
# ---------------------------------------------------------------------------
_SRC_DIR = pathlib.Path(__file__).resolve().parent
_PROJECT_ROOT = _SRC_DIR.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import extractor  # noqa: E402  (shared path naming and read-only CSV reader)

_DEFAULT_PROCESSED_ROOT = _PROJECT_ROOT / "data" / "processed"
_DEFAULT_CONFIG_DIR = _PROJECT_ROOT / "config" / "harmonization"

HARMONIZER_VERSION = "1.0"
REPORT_SCHEMA_VERSION = "1.0"

STATUS_HARMONIZED = "Harmonized"
STATUS_REVIEW = "Harmonized with Review Items"
STATUS_NOT_HARMONIZED = "Not Harmonized"

UNMATCHED_BLANK = "blank"
UNMATCHED_KEEP = "keep_original"
UNMATCHED_BEHAVIORS = (UNMATCHED_BLANK, UNMATCHED_KEEP)

TABLE_SOURCE_RAW = "raw_extraction"
TABLE_SOURCE_NORMALIZED = "normalized_core"
TABLE_SOURCES = (TABLE_SOURCE_RAW, TABLE_SOURCE_NORMALIZED)

TARGET_TYPES = ("text", "number", "period", "category", "identifier", "year")
TRANSFORMS = ("copy", "number", "period", "category", "constant")

RESERVED_OUTPUT_COLUMNS = {
    "document_id",
    "original_filename",
    "dataset",
    "source_page",
    "source_table",
    "source_global_table",
    "source_csv",
    "table_profile",
    "mapping_version",
    "source_row_number",
    "source_csv_row",
    "transformation_status",
    "review_status",
}

MAPPING_LOG_FIELDS = [
    "document_id",
    "original_filename",
    "dataset",
    "source_page",
    "source_table",
    "source_global_table",
    "source_csv",
    "table_profile",
    "row_number",
    "source_csv_row",
    "target_column",
    "source_column",
    "original_value",
    "standardized_value",
    "mapping_rule",
    "mapping_version",
    "transformation_status",
    "review_status",
    "original_unit",
    "standardized_unit",
    "unit_factor",
    "notes",
]

LIMITATIONS = [
    "CPI and AgSS are harmonized separately. No cross-dataset join, forced "
    "common schema, or commodity equivalence is performed.",
    "No CPI–AgSS classification bridge is included or applied. Records remain "
    "unmatched where no documented bridge exists.",
    "No calendar conversion is performed. Period standardization is limited to "
    "explicitly configured labels; years are never inferred.",
    "Unit conversion is limited to numerical factors declared in the mapping "
    "configuration. No unit is assumed.",
    "Harmonization preserves extracted source values but does not modify the "
    "original PDFs, extraction CSVs, extraction metadata or quality reports.",
    "A mapping configuration may explicitly use a separately published "
    "normalized core-table set. This does not replace or alter the official "
    "raw quality report.",
    "Harmonized output is not a fused dataset and does not authorize fusion.",
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now():
    return datetime.now(timezone.utc).isoformat()


def _cell(value):
    """Convert a CSV cell to a string without changing its content."""
    if value is None:
        return ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def _is_blank(value):
    if value is None:
        return True
    return str(value).strip() == ""


def _normalize_space(value):
    """Normalize formatting only: Unicode width, line breaks and whitespace.

    This deliberately does not lowercase, remove punctuation, correct spelling
    or infer meaning.  Matching functions apply case-folding separately.
    """
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")
    text = unicodedata.normalize("NFKC", text)
    return " ".join(text.split())


def _match_key(value):
    """Case-insensitive matching key with whitespace normalized."""
    return _normalize_space(value).casefold()


def _string(value):
    if value is None:
        return ""
    return str(value).strip()


def _bool(value, default=False):
    return bool(value) if isinstance(value, bool) else default


def _processed_root(output_root=None):
    if output_root is not None:
        return pathlib.Path(output_root)
    env = os.environ.get("ESS_PROCESSED_DIR", "")
    if env:
        return pathlib.Path(env)
    return _DEFAULT_PROCESSED_ROOT


def _config_root():
    env = os.environ.get("ESS_HARMONIZATION_CONFIG_DIR", "")
    if env:
        return pathlib.Path(env)
    return _DEFAULT_CONFIG_DIR


def config_path_for_dataset(dataset):
    """Return the configured mapping-file path for a dataset."""
    name = _string(dataset)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name) or "dataset"
    return _config_root() / (safe + ".json")


def _safe_document_dir(document_id):
    """Use the extractor's directory naming so outputs cannot diverge."""
    return extractor._safe_document_dir(document_id)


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
        buffer, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n"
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
        return "Could not publish harmonization output: " + str(exc)


def _normalise_rule_collection(raw, context, errors):
    """Return a list of rule dictionaries from a list or id-keyed object."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        result = []
        for key, value in raw.items():
            if not isinstance(value, dict):
                errors.append(context + ": rule '" + str(key) + "' must be an object.")
                continue
            item = dict(value)
            item.setdefault("id", str(key))
            result.append(item)
        return result
    errors.append(context + " must be a list or an object of rules.")
    return []


# ---------------------------------------------------------------------------
# Configuration validation
# ---------------------------------------------------------------------------

def _collect_mapping_values(raw, context, errors):
    """Normalize a mapping-values object/list into source→target entries."""
    entries = []
    if raw is None:
        return entries
    if isinstance(raw, list):
        iterator = enumerate(raw)
        for index, item in iterator:
            if not isinstance(item, dict):
                errors.append(
                    context + ": value entry " + str(index + 1) + " must be an object."
                )
                continue
            source = item.get("source")
            target = item.get("target")
            if _is_blank(source):
                errors.append(
                    context + ": value entry " + str(index + 1)
                    + " is missing 'source'."
                )
                continue
            if _is_blank(target):
                errors.append(
                    context + ": value entry " + str(index + 1)
                    + " is missing 'target'."
                )
                continue
            entries.append({
                "source": _string(source),
                "target": _string(target),
                "rule": _string(item.get("rule")),
                "notes": _string(item.get("notes")),
            })
        return entries
    if isinstance(raw, dict):
        for source, value in raw.items():
            if isinstance(value, dict):
                target = value.get("target")
                rule = value.get("rule", "")
                notes = value.get("notes", "")
            else:
                target = value
                rule = ""
                notes = ""
            if _is_blank(source):
                errors.append(context + ": a value mapping has an empty source.")
                continue
            if _is_blank(target):
                errors.append(
                    context + ": mapping for '" + str(source)
                    + "' has an empty target."
                )
                continue
            entries.append({
                "source": _string(source),
                "target": _string(target),
                "rule": _string(rule),
                "notes": _string(notes),
            })
        return entries
    errors.append(context + " must be an object or a list of value entries.")
    return entries


def _validate_profile(profile, profile_index, errors, warnings):
    position = "Profile " + str(profile_index + 1)
    if not isinstance(profile, dict):
        errors.append(position + " must be an object.")
        return None

    profile_id = _string(profile.get("id"))
    if not profile_id:
        errors.append(position + " is missing a non-empty 'id'.")
        position = position + " (unnamed)"
    else:
        position = position + " ('" + profile_id + "')"
    description = _string(profile.get("description"))

    # ---- source schema -----------------------------------------------------
    source_raw = profile.get("source_schema")
    if not isinstance(source_raw, dict):
        errors.append(position + ": 'source_schema' must be an object.")
        source_raw = {}
    columns_raw = source_raw.get("columns")
    source_columns = []
    source_keys = set()
    if isinstance(columns_raw, list) and columns_raw:
        for index, value in enumerate(columns_raw):
            name = _string(value)
            if not name:
                errors.append(
                    position + ": source column " + str(index + 1)
                    + " is empty."
                )
                continue
            key = _match_key(name)
            if key in source_keys:
                errors.append(
                    position + ": duplicate source column '" + name
                    + "' (comparison ignores case and whitespace)."
                )
                continue
            source_keys.add(key)
            source_columns.append(name)
    else:
        errors.append(position + ": 'source_schema.columns' must be a non-empty list.")

    match_raw = source_raw.get("match_columns")
    match_columns = []
    if match_raw is not None:
        if not isinstance(match_raw, list) or not match_raw:
            errors.append(position + ": 'source_schema.match_columns' must be a non-empty list.")
        else:
            for value in match_raw:
                name = _string(value)
                if not name:
                    errors.append(position + ": a match column is empty.")
                elif _match_key(name) not in source_keys:
                    errors.append(
                        position + ": match column '" + name
                        + "' is not in source_schema.columns."
                    )
                else:
                    match_columns.append(name)
    if not match_columns:
        match_columns = list(source_columns)

    header_row_index = source_raw.get("header_row_index", 0)
    if (
        not isinstance(header_row_index, int)
        or isinstance(header_row_index, bool)
        or header_row_index < 0
    ):
        errors.append(position + ": 'header_row_index' must be an integer >= 0.")
        header_row_index = 0
    exact_columns = source_raw.get("exact_columns", True)
    if not isinstance(exact_columns, bool):
        errors.append(position + ": 'exact_columns' must be true or false.")
        exact_columns = True

    # ---- target schema -----------------------------------------------------
    target_raw = profile.get("target_schema")
    if not isinstance(target_raw, dict):
        errors.append(position + ": 'target_schema' must be an object.")
        target_raw = {}
    target_columns_raw = target_raw.get("columns")
    target_columns = []
    target_by_key = {}
    if isinstance(target_columns_raw, list) and target_columns_raw:
        for index, value in enumerate(target_columns_raw):
            if not isinstance(value, dict):
                errors.append(
                    position + ": target column " + str(index + 1)
                    + " must be an object."
                )
                continue
            name = _string(value.get("name"))
            if not name:
                errors.append(
                    position + ": target column " + str(index + 1)
                    + " is missing 'name'."
                )
                continue
            if name.casefold() in RESERVED_OUTPUT_COLUMNS:
                errors.append(
                    position + ": target column '" + name
                    + "' is reserved for traceability fields."
                )
                continue
            if name.startswith("original::"):
                errors.append(
                    position + ": target column '" + name
                    + "' uses the reserved 'original::' prefix."
                )
                continue
            key = name.casefold()
            if key in target_by_key:
                errors.append(
                    position + ": duplicate target column '" + name
                    + "' (comparison ignores case)."
                )
                continue
            col_type = _string(value.get("type") or "text").lower()
            if col_type not in TARGET_TYPES:
                errors.append(
                    position + ": target column '" + name
                    + "' has unknown type '" + col_type + "'."
                )
                col_type = "text"
            required = _bool(value.get("required", False))
            value_mapping_required = _bool(
                value.get("value_mapping_required", col_type == "category")
            )
            column = {
                "name": name,
                "type": col_type,
                "description": _string(value.get("description")),
                "required": required,
                "value_mapping_required": value_mapping_required,
                "unit": _string(value.get("unit")),
            }
            target_columns.append(column)
            target_by_key[key] = column
    else:
        errors.append(position + ": 'target_schema.columns' must be a non-empty list.")

    def target_name(value):
        key = str(value or "").strip().casefold()
        return target_by_key[key]["name"] if key in target_by_key else ""

    # ---- period rules ------------------------------------------------------
    period_rules = []
    period_by_id = {}
    period_raw = profile.get("period_rules", [])
    for rule in _normalise_rule_collection(
        period_raw, position + ": period_rules", errors
    ):
        rule_id = _string(rule.get("id"))
        if not rule_id:
            errors.append(position + ": a period rule is missing 'id'.")
            continue
        if rule_id in period_by_id:
            errors.append(position + ": duplicate period rule id '" + rule_id + "'.")
            continue
        calendar = _string(rule.get("calendar"))
        if not calendar:
            errors.append(
                position + ": period rule '" + rule_id
                + "' is missing 'calendar'."
            )
        calendar_target = target_name(rule.get("calendar_target"))
        if _string(rule.get("calendar_target")) and not calendar_target:
            errors.append(
                position + ": period rule '" + rule_id
                + "' names an unknown calendar target column."
            )
        explicit = _collect_mapping_values(
            rule.get("explicit_values"),
            position + ": period rule '" + rule_id + "' explicit_values",
            errors,
        )
        seen_sources = set()
        clean_entries = []
        for entry in explicit:
            key = _match_key(entry["source"])
            if key in seen_sources:
                errors.append(
                    position + ": period rule '" + rule_id
                    + "' maps '" + entry["source"]
                    + "' more than once (ambiguous mapping)."
                )
                continue
            seen_sources.add(key)
            entry["rule"] = entry.get("rule") or _string(rule.get("rule")) or rule_id
            clean_entries.append(entry)
        if not clean_entries:
            warnings.append(
                position + ": period rule '" + rule_id
                + "' has no explicit values; every period will be left unmatched."
            )
        normalized_rule = {
            "id": rule_id,
            "rule": _string(rule.get("rule")) or rule_id,
            "calendar": calendar,
            "calendar_target": calendar_target,
            "description": _string(rule.get("description")),
            "explicit_values": clean_entries,
        }
        period_rules.append(normalized_rule)
        period_by_id[rule_id] = normalized_rule

    # ---- unit rules --------------------------------------------------------
    unit_rules = []
    unit_by_id = {}
    unit_raw = profile.get("unit_rules", [])
    for rule in _normalise_rule_collection(
        unit_raw, position + ": unit_rules", errors
    ):
        rule_id = _string(rule.get("id"))
        if not rule_id:
            errors.append(position + ": a unit rule is missing 'id'.")
            continue
        if rule_id in unit_by_id:
            errors.append(position + ": duplicate unit rule id '" + rule_id + "'.")
            continue
        source_unit = _string(rule.get("source_unit"))
        target_unit = _string(rule.get("target_unit"))
        if not source_unit:
            errors.append(
                position + ": unit rule '" + rule_id + "' is missing 'source_unit'."
            )
        if not target_unit:
            errors.append(
                position + ": unit rule '" + rule_id + "' is missing 'target_unit'."
            )
        factor_text = _string(rule.get("factor"))
        factor = None
        try:
            factor = Decimal(factor_text)
            if not factor.is_finite() or factor <= 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            errors.append(
                position + ": unit rule '" + rule_id
                + "' has an invalid factor; it must be a finite number > 0."
            )
            factor = None
        normalized_rule = {
            "id": rule_id,
            "rule": _string(rule.get("rule")) or rule_id,
            "source_unit": source_unit,
            "target_unit": target_unit,
            "factor": (format(factor, "f") if factor is not None else factor_text),
            "description": _string(rule.get("description")),
        }
        unit_rules.append(normalized_rule)
        unit_by_id[rule_id] = normalized_rule

    # ---- value mappings / classifications ---------------------------------
    value_mappings = []
    value_by_target = {}
    values_raw = profile.get("value_mappings", [])
    if values_raw is None:
        values_raw = []
    if not isinstance(values_raw, list):
        errors.append(position + ": 'value_mappings' must be a list.")
        values_raw = []
    for index, group in enumerate(values_raw):
        context = position + ": value mapping " + str(index + 1)
        if not isinstance(group, dict):
            errors.append(context + " must be an object.")
            continue
        target = target_name(group.get("target"))
        if not target:
            errors.append(context + " names an unknown target column.")
            continue
        target_key = target.casefold()
        if target_key in value_by_target:
            errors.append(
                position + ": target column '" + target
                + "' has more than one value mapping group."
            )
            continue
        group_rule = _string(group.get("rule")) or ("VALUE-" + target)
        classification = _string(group.get("classification"))
        entries = _collect_mapping_values(
            group.get("values"), context + " values", errors
        )
        seen_sources = set()
        clean_entries = []
        for entry in entries:
            key = _match_key(entry["source"])
            if key in seen_sources:
                errors.append(
                    context + ": source value '" + entry["source"]
                    + "' is mapped more than once (ambiguous mapping)."
                )
                continue
            seen_sources.add(key)
            entry["rule"] = entry.get("rule") or group_rule
            clean_entries.append(entry)
        if not clean_entries:
            warnings.append(context + " has no values.")
        normalized_group = {
            "target": target,
            "classification": classification,
            "rule": group_rule,
            "description": _string(group.get("description")),
            "values": clean_entries,
        }
        value_mappings.append(normalized_group)
        value_by_target[target_key] = normalized_group

    # ---- column mappings ---------------------------------------------------
    mappings_raw = profile.get("column_mappings")
    column_mappings = []
    source_mapped = set()
    target_mapped = set()
    if not isinstance(mappings_raw, list) or not mappings_raw:
        errors.append(position + ": 'column_mappings' must be a non-empty list.")
        mappings_raw = []
    for index, mapping in enumerate(mappings_raw):
        context = position + ": column mapping " + str(index + 1)
        if not isinstance(mapping, dict):
            errors.append(context + " must be an object.")
            continue
        target = target_name(mapping.get("target"))
        if not target:
            errors.append(context + " names an unknown target column.")
            continue
        target_key = target.casefold()
        if target_key in target_mapped:
            errors.append(
                position + ": duplicate target column mapping for '" + target + "'."
            )
            continue
        target_mapped.add(target_key)
        target_column = target_by_key[target_key]

        source_raw = mapping.get("source")
        constant_raw = mapping.get("constant")
        # Normalized configurations carry both keys.  An empty string is
        # treated as "not supplied" unless the mapping explicitly declares a
        # constant transform (which may intentionally be an empty string).
        has_source = source_raw is not None and _string(source_raw) != ""
        has_constant = (
            constant_raw is not None
            and (
                _string(constant_raw) != ""
                or _string(mapping.get("transform")).lower() == "constant"
            )
        )
        if has_source and has_constant:
            errors.append(
                context + " cannot have both 'source' and 'constant'."
            )
            continue
        source = _string(source_raw) if has_source else ""
        if has_source:
            source_key = _match_key(source)
            if source_key not in source_keys:
                errors.append(
                    context + ": source column '" + source
                    + "' is not declared in source_schema.columns."
                )
                continue
            if source_key in source_mapped:
                errors.append(
                    position + ": source column '" + source
                    + "' is mapped more than once (ambiguous mapping)."
                )
                continue
            source_mapped.add(source_key)
        elif not has_constant:
            errors.append(context + " must have either 'source' or 'constant'.")
            continue

        transform = _string(mapping.get("transform")).lower()
        if not transform:
            transform = {
                "period": "period",
                "number": "number",
                "category": "category",
            }.get(target_column["type"], "constant" if has_constant else "copy")
        if transform not in TRANSFORMS:
            errors.append(context + ": unknown transform '" + transform + "'.")
            continue
        if transform == "constant" and not has_constant:
            errors.append(context + ": transform 'constant' requires 'constant'.")
            continue
        if has_constant and transform != "constant":
            errors.append(
                context + ": a constant mapping must use transform 'constant'."
            )
            continue
        if target_column["type"] == "period" and transform != "period":
            errors.append(
                context + ": target '" + target + "' is a period but transform is '"
                + transform + "'."
            )
            continue
        if target_column["type"] == "number" and transform != "number":
            errors.append(
                context + ": target '" + target + "' is numeric but transform is '"
                + transform + "'."
            )
            continue
        if target_column["type"] == "category" and transform != "category":
            errors.append(
                context + ": target '" + target + "' is categorical but transform is '"
                + transform + "'."
            )
            continue

        period_rule_id = _string(mapping.get("period_rule"))
        if transform == "period":
            if not period_rule_id:
                errors.append(
                    context + ": period target '" + target
                    + "' must name a 'period_rule'."
                )
            elif period_rule_id not in period_by_id:
                errors.append(
                    context + ": unknown period rule '" + period_rule_id + "'."
                )
        elif period_rule_id:
            errors.append(
                context + ": 'period_rule' is only valid for period transforms."
            )

        unit_rule_id = _string(mapping.get("unit_rule"))
        if unit_rule_id:
            if transform != "number":
                errors.append(
                    context + ": 'unit_rule' is only valid for numeric transforms."
                )
            elif unit_rule_id not in unit_by_id:
                errors.append(
                    context + ": unknown unit rule '" + unit_rule_id + "'."
                )

        column_mappings.append({
            "source": source,
            "constant": _string(constant_raw) if has_constant else "",
            "target": target,
            "transform": transform,
            "period_rule": period_rule_id,
            "unit_rule": unit_rule_id,
            "rule": _string(mapping.get("rule")),
            "notes": _string(mapping.get("notes")),
        })

    for mapping in column_mappings:
        if not mapping["rule"]:
            errors.append(
                position + ": mapping for target '" + mapping["target"]
                + "' is missing 'rule' (needed for traceability)."
            )

    # ---- cross-checks ------------------------------------------------------
    calendar_targets = set()
    for rule in period_rules:
        calendar_target = rule.get("calendar_target")
        if not calendar_target:
            continue
        key = calendar_target.casefold()
        if key in target_mapped:
            errors.append(
                position + ": calendar target '" + calendar_target
                + "' is also a mapped target; it must be populated only by the "
                "period rule."
            )
        calendar_targets.add(key)

    for column in target_columns:
        key = column["name"].casefold()
        if key in target_mapped or key in calendar_targets:
            continue
        if column["required"]:
            errors.append(
                position + ": required target column '" + column["name"]
                + "' has no mapping."
            )
        else:
            warnings.append(
                position + ": optional target column '" + column["name"]
                + "' has no mapping and will be blank."
            )

    for group in value_mappings:
        if group["target"].casefold() not in target_mapped:
            warnings.append(
                position + ": value mapping for '" + group["target"]
                + "' is not used by any column mapping."
            )
    for column in target_columns:
        if column["type"] != "category":
            continue
        if column["name"].casefold() not in value_by_target:
            errors.append(
                position + ": category target '" + column["name"]
                + "' requires a value mapping."
            )

    for column in source_columns:
        if _match_key(column) not in source_mapped:
            warnings.append(
                position + ": source column '" + column
                + "' is preserved as an original column but has no standardized "
                "target mapping."
            )

    return {
        "id": profile_id,
        "description": description,
        "source_schema": {
            "columns": source_columns,
            "match_columns": match_columns,
            "header_row_index": header_row_index,
            "exact_columns": exact_columns,
        },
        "target_schema": {"columns": target_columns},
        "period_rules": period_rules,
        "unit_rules": unit_rules,
        "value_mappings": value_mappings,
        "column_mappings": column_mappings,
    }


def validate_config(config, expected_dataset=None):
    """Validate and normalize a mapping configuration.

    Returns ``(normalized_config, errors, warnings)``.  When ``errors`` is not
    empty, ``normalized_config`` is ``None`` and the configuration must not be
    used.  Errors are plain, human-readable strings with a profile/rule context.
    """
    errors = []
    warnings = []
    if not isinstance(config, dict):
        return None, ["Mapping configuration must be a JSON object."], []

    normalized = copy.deepcopy(config)

    name = _string(config.get("name"))
    if not name:
        errors.append("Mapping configuration is missing a non-empty 'name'.")
    normalized["name"] = name

    version = _string(config.get("version"))
    mapping_version = _string(config.get("mapping_version")) or version
    if not mapping_version:
        errors.append(
            "Mapping configuration is missing 'mapping_version' (or 'version')."
        )
    if not version:
        version = mapping_version
    elif mapping_version and _string(config.get("version")) != mapping_version:
        warnings.append(
            "Top-level 'version' and 'mapping_version' differ; "
            "'mapping_version' is used for traceability."
        )
    normalized["version"] = version
    normalized["mapping_version"] = mapping_version

    dataset = _string(config.get("dataset"))
    if not dataset:
        errors.append("Mapping configuration is missing a non-empty 'dataset'.")
    normalized["dataset"] = dataset
    if expected_dataset and dataset and dataset.casefold() != expected_dataset.casefold():
        errors.append(
            "Mapping configuration dataset '" + dataset
            + "' does not match the selected document dataset '"
            + expected_dataset + "'."
        )

    table_source = _string(config.get("table_source")) or TABLE_SOURCE_RAW
    if table_source not in TABLE_SOURCES:
        errors.append(
            "'table_source' must be one of: "
            + ", ".join(TABLE_SOURCES) + "."
        )
    normalized["table_source"] = table_source

    unmatched = _string(config.get("unmatched_value_behavior") or UNMATCHED_BLANK).lower()
    if unmatched not in UNMATCHED_BEHAVIORS:
        errors.append(
            "'unmatched_value_behavior' must be one of: "
            + ", ".join(UNMATCHED_BEHAVIORS) + "."
        )
        unmatched = UNMATCHED_BLANK
    normalized["unmatched_value_behavior"] = unmatched
    normalized["description"] = _string(config.get("description"))

    bridge = config.get("cross_dataset_bridge")
    if bridge is None:
        bridge = {
            "available": False,
            "note": (
                "No documented CPI–AgSS classification bridge is included. "
                "Records are not joined or treated as equivalent."
            ),
        }
    elif not isinstance(bridge, dict):
        errors.append("'cross_dataset_bridge' must be an object when present.")
        bridge = {"available": False, "note": "Invalid bridge declaration."}
    else:
        bridge = {
            "available": _bool(bridge.get("available", False)),
            "note": _string(bridge.get("note")),
        }
    if bridge.get("available"):
        warnings.append(
            "A cross-dataset bridge is declared, but this engine never joins "
            "CPI and AgSS or applies a bridge automatically."
        )
    normalized["cross_dataset_bridge"] = bridge

    profiles_raw = config.get("profiles")
    profiles = []
    profile_ids = set()
    if not isinstance(profiles_raw, list):
        errors.append("'profiles' must be a list.")
        profiles_raw = []
    for index, profile_raw in enumerate(profiles_raw):
        profile = _validate_profile(profile_raw, index, errors, warnings)
        if profile is None:
            continue
        profile_id = profile.get("id", "")
        key = profile_id.casefold()
        if profile_id and key in profile_ids:
            errors.append("Duplicate profile id '" + profile_id + "'.")
            continue
        if profile_id:
            profile_ids.add(key)
        profiles.append(profile)

    if not profiles:
        warnings.append(
            "No table profiles are configured. Every extracted table will be "
            "reported as unmatched; no value is guessed."
        )
    normalized["profiles"] = profiles

    limitations = config.get("limitations")
    if limitations is None:
        limitations = []
    elif not isinstance(limitations, list):
        errors.append("'limitations' must be a list of text strings.")
        limitations = []
    normalized["limitations"] = [_string(item) for item in limitations if _string(item)]

    if errors:
        return None, errors, warnings
    return normalized, errors, warnings


def load_config(dataset, config_path=None):
    """Load and validate a JSON mapping configuration.

    ``config_path`` defaults to ``config/harmonization/{dataset}.json`` (or the
    directory in ``ESS_HARMONIZATION_CONFIG_DIR``).  Returns
    ``(config, errors, warnings)``.
    """
    path = (
        pathlib.Path(config_path)
        if config_path is not None
        else config_path_for_dataset(dataset)
    )
    if not path.is_file():
        return None, [
            "No mapping configuration found for dataset '" + _string(dataset)
            + "' at " + str(path) + "."
        ], []
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, ["Could not read mapping configuration " + str(path) + ": " + str(exc)], []
    if not raw:
        return None, ["Mapping configuration " + str(path) + " is empty."], []
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        return None, [
            "Mapping configuration " + str(path) + " is not valid JSON: " + str(exc)
        ], []
    config, errors, warnings = validate_config(payload, expected_dataset=dataset)
    return config, errors, warnings


# ---------------------------------------------------------------------------
# Cell transformation helpers
# ---------------------------------------------------------------------------

_MONTH_NAMES = {
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept",
    "oct", "nov", "dec",
}

_NUMBER_PATTERN = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"
)


def _parse_decimal(value, source_unit=""):
    """Parse a decimal number without inferring a unit or a date."""
    text = _normalize_space(value)
    if not text:
        return None
    unit_text = _string(source_unit).casefold()
    if (("%" in text) or ("percent" in unit_text)) and text.endswith("%"):
        text = text[:-1].strip()
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    text = text.replace(",", "").replace(" ", "")
    if not _NUMBER_PATTERN.match(text):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if negative:
        number = -number
    return number


def _format_decimal(value):
    if value == 0:
        return "0"
    if value == value.to_integral_value():
        return format(value.quantize(Decimal(1)), "f")
    return format(value.normalize(), "f")


def _period_lookup(rule):
    lookup = {}
    for entry in rule.get("explicit_values", []):
        lookup[_match_key(entry.get("source", ""))] = entry
    return lookup


def _value_lookup(group):
    lookup = {}
    for entry in group.get("values", []):
        lookup[_match_key(entry.get("source", ""))] = entry
    return lookup


def _review_merge(existing, new):
    if not new or new == "ok":
        return existing
    parts = [part for part in str(existing or "").split(";") if part and part != "ok"]
    if new not in parts:
        parts.append(new)
    return ";".join(parts) if parts else "ok"


def _base_result(mapping, original_value):
    return {
        "value": "",
        "status": "unchanged",
        "review": "ok",
        "rule": mapping.get("rule", ""),
        "original_value": _cell(original_value),
        "original_unit": "",
        "standardized_unit": "",
        "unit_factor": "",
        "notes": "",
        "calendar": "",
        "changed": False,
    }


def _transform_cell(
    original_value,
    mapping,
    target_column,
    period_rules_by_id,
    unit_rules_by_id,
    value_groups_by_target,
    unmatched_behavior,
    mapping_version,
):
    """Transform one source cell using one configured column mapping."""
    result = _base_result(mapping, original_value)
    original_text = _cell(original_value)
    normalized = _normalize_space(original_text)
    transform = mapping.get("transform", "copy")
    target_type = target_column.get("type", "text")

    # A constant is not a source-derived value.
    if transform == "constant":
        constant = _string(mapping.get("constant"))
        if target_type == "number":
            number = _parse_decimal(constant, target_column.get("unit", ""))
            if number is None:
                result.update({
                    "status": "not_numeric",
                    "review": "not_numeric",
                    "notes": "Configured constant is not numeric.",
                })
                return result
            unit_rule = unit_rules_by_id.get(mapping.get("unit_rule", ""))
            if unit_rule:
                factor = Decimal(unit_rule["factor"])
                number = number * factor
                result["original_unit"] = unit_rule["source_unit"]
                result["standardized_unit"] = unit_rule["target_unit"]
                result["unit_factor"] = unit_rule["factor"]
            result["value"] = _format_decimal(number)
        else:
            result["value"] = _normalize_space(constant)
        result["status"] = "constant"
        result["notes"] = "Constant value declared in the mapping configuration."
        result["changed"] = bool(result["value"])
        return result

    if not normalized:
        result["status"] = "missing_value"
        result["review"] = "missing_value"
        result["notes"] = "Source cell is blank."
        return result

    if transform == "period":
        rule = period_rules_by_id.get(mapping.get("period_rule", ""))
        if rule is None:
            result.update({
                "status": "unmatched_period",
                "review": "period_rule_missing",
                "notes": "Configured period rule was not found.",
            })
            return result
        entry = _period_lookup(rule).get(_match_key(normalized))
        if entry is not None:
            result["value"] = entry.get("target", "")
            result["status"] = "period_normalized"
            result["rule"] = entry.get("rule") or rule.get("rule") or rule.get("id", "")
            result["calendar"] = rule.get("calendar", "")
            result["changed"] = _match_key(result["value"]) != _match_key(normalized)
            result["notes"] = "Explicit period label from the configured rule."
            return result

        first_token = normalized.split(" ", 1)[0].rstrip(".-,").casefold()
        looks_month_only = first_token in _MONTH_NAMES and not re.search(r"\d", normalized)
        result["status"] = "unmatched_period"
        result["review"] = (
            "period_year_not_explicit" if looks_month_only else "period_unmatched"
        )
        result["rule"] = rule.get("rule") or rule.get("id", "")
        result["notes"] = (
            "Month-only period; no year was guessed."
            if looks_month_only
            else "No explicit period normalization rule matched this label."
        )
        return result

    if transform == "number":
        unit_rule = unit_rules_by_id.get(mapping.get("unit_rule", ""))
        source_unit = (
            unit_rule.get("source_unit", "")
            if unit_rule is not None
            else target_column.get("unit", "")
        )
        number = _parse_decimal(normalized, source_unit)
        if number is None:
            result.update({
                "status": "not_numeric",
                "review": "not_numeric",
                "notes": "Value could not be parsed as a finite number.",
            })
            return result
        if unit_rule is not None:
            factor = Decimal(unit_rule["factor"])
            converted = number * factor
            result["original_unit"] = unit_rule.get("source_unit", "")
            result["standardized_unit"] = unit_rule.get("target_unit", "")
            result["unit_factor"] = unit_rule.get("factor", "")
            result["value"] = _format_decimal(converted)
            result["status"] = "converted" if factor != 1 else "number_normalized"
            result["notes"] = (
                "Unit conversion applied from the mapping configuration."
                if factor != 1
                else "Unit confirmed by the mapping configuration; no scaling."
            )
        else:
            result["value"] = _format_decimal(number)
            result["status"] = "number_normalized"
            if target_column.get("unit"):
                result["original_unit"] = target_column["unit"]
                result["standardized_unit"] = target_column["unit"]
            result["notes"] = "Number formatting normalized; no unit conversion."
        result["changed"] = _match_key(result["value"]) != _match_key(normalized)
        return result

    # Value/classification mapping is used for category targets and for any
    # text target that has an explicit value mapping group.
    group = value_groups_by_target.get(target_column["name"].casefold())
    if transform == "category" or group is not None:
        if group is None:
            result.update({
                "status": "unmatched_value",
                "review": "category_not_mapped",
                "notes": "Category target has no configured value mapping.",
            })
            return result
        entry = _value_lookup(group).get(_match_key(normalized))
        if entry is not None:
            result["value"] = entry.get("target", "")
            result["status"] = (
                "mapped"
                if _match_key(result["value"]) != _match_key(normalized)
                else "mapped_unchanged"
            )
            result["rule"] = entry.get("rule") or group.get("rule", "")
            result["changed"] = _match_key(result["value"]) != _match_key(normalized)
            result["notes"] = "Configured value/classification mapping applied."
            return result
        result["rule"] = group.get("rule", "")
        result["review"] = "unmatched_value"
        if unmatched_behavior == UNMATCHED_KEEP:
            result["value"] = normalized
            result["status"] = "unmapped_kept"
            result["notes"] = (
                "No configured value mapping; original text kept and flagged "
                "for review (no equivalence inferred)."
            )
        else:
            result["status"] = "unmatched_value"
            result["notes"] = (
                "No configured value mapping; standardized value left blank "
                "and flagged for review."
            )
        return result

    # Plain copy / text normalization.
    result["value"] = normalized
    result["status"] = "copied" if result["value"] == original_text else "normalized"
    result["changed"] = _match_key(result["value"]) != _match_key(normalized)
    result["notes"] = "Original value copied with whitespace/formatting normalized."
    return result


def _match_profile(profile, rows):
    """Return (header_index, None) or (None, reason) for one profile."""
    header_index = profile["source_schema"].get("header_row_index", 0)
    if header_index >= len(rows):
        return None, "The configured header row does not exist in this table."
    header = [_cell(cell) for cell in rows[header_index]]
    keys = [_match_key(cell) for cell in header if _match_key(cell)]
    if len(keys) != len(set(keys)):
        return None, "The header row contains duplicate labels (ambiguous header)."
    key_set = set(keys)
    source_columns = profile["source_schema"].get("columns", [])
    source_keys = {_match_key(column) for column in source_columns}
    match_columns = (
        profile["source_schema"].get("match_columns") or source_columns
    )
    if not all(_match_key(column) in key_set for column in match_columns):
        return None, "The configured source columns were not all found."
    if profile["source_schema"].get("exact_columns", True):
        if key_set != source_keys:
            return None, "The header contains unexpected non-blank columns."
    return header_index, None


# ---------------------------------------------------------------------------
# Table processing
# ---------------------------------------------------------------------------

def _original_column_plan(header, data_rows):
    """Return an output-column plan that preserves every original cell."""
    width = max([len(header)] + [len(row) for row in data_rows]) if data_rows else len(header)
    width = max(width, len(header), 1)
    plan = []
    used = {}
    for index in range(width):
        raw_name = _cell(header[index]) if index < len(header) else ""
        display = raw_name.replace("\n", " ")
        if display.strip():
            base = "original::" + display
        else:
            base = "original::column_" + str(index + 1)
        count = used.get(base, 0) + 1
        used[base] = count
        output_name = base if count == 1 else base + "::" + str(count)
        plan.append({
            "index": index,
            "name": raw_name,
            "output": output_name,
        })
    return plan


def _source_indices(header):
    indices = {}
    for index, value in enumerate(header):
        key = _match_key(value)
        if key:
            indices[key] = index
    return indices


def _table_output_fields(profile, original_plan):
    fields = [
        "document_id",
        "original_filename",
        "dataset",
        "source_page",
        "source_table",
        "source_global_table",
        "source_csv",
        "table_profile",
        "mapping_version",
        "source_row_number",
        "source_csv_row",
        "transformation_status",
        "review_status",
    ]
    fields.extend(item["output"] for item in original_plan)
    unit_targets = set()
    for mapping in profile.get("column_mappings", []):
        if mapping.get("unit_rule"):
            unit_targets.add(mapping["target"])
    for column in profile["target_schema"]["columns"]:
        fields.append(column["name"])
        if column["name"] in unit_targets:
            fields.append(column["name"] + "__unit")
    return fields, unit_targets


def _process_table(
    table,
    rows,
    profile,
    header_index,
    config,
    document_id,
    filename,
    dataset,
    extraction_dir,
    tmp_tables_dir,
    mapping_log,
):
    """Transform one matched table and return its report record."""
    header = [_cell(cell) for cell in rows[header_index]]
    data_rows = rows[header_index + 1:]
    leading_rows = rows[:header_index]
    original_plan = _original_column_plan(header, data_rows)
    source_indices = _source_indices(header)
    output_fields, unit_targets = _table_output_fields(profile, original_plan)

    target_by_key = {
        column["name"].casefold(): column
        for column in profile["target_schema"]["columns"]
    }
    period_rules_by_id = {
        rule["id"]: rule for rule in profile.get("period_rules", [])
    }
    unit_rules_by_id = {
        rule["id"]: rule for rule in profile.get("unit_rules", [])
    }
    value_groups_by_target = {
        group["target"].casefold(): group
        for group in profile.get("value_mappings", [])
    }
    calendar_target = ""
    for rule in profile.get("period_rules", []):
        if rule.get("calendar_target"):
            calendar_target = rule["calendar_target"]
            break

    mapping_version = config.get("mapping_version", "")
    unmatched_behavior = config.get("unmatched_value_behavior", UNMATCHED_BLANK)
    counts = {
        "rows": 0,
        "target_cells": 0,
        "mapped_cells": 0,
        "unmatched_cells": 0,
        "not_numeric_cells": 0,
        "missing_cells": 0,
        "review_cells": 0,
        "values_changed": 0,
        "unmatched_rows": 0,
        "review_rows": 0,
    }
    warnings = []
    if header_index > 0:
        warnings.append(
            str(header_index) + " leading row(s) before the configured header "
            "row were preserved in the report, not treated as data."
        )
    if len(set(_match_key(item["name"]) for item in original_plan if _match_key(item["name"]))) != len(
        [item for item in original_plan if _match_key(item["name"])]
    ):
        warnings.append("The source header contains duplicate labels.")
    if len(original_plan) > len(header):
        warnings.append(
            "Data rows contain more cells than the header; extra cells are "
            "preserved as original columns."
        )

    output_rows = []
    for row_index, source_row in enumerate(data_rows, start=1):
        padded = list(source_row) + [""] * (len(original_plan) - len(source_row))
        row = {
            "document_id": document_id,
            "original_filename": filename,
            "dataset": dataset,
            "source_page": table.get("page_number", ""),
            "source_table": table.get("table_number", ""),
            "source_global_table": table.get("global_table_number", ""),
            "source_csv": table.get("csv_file", ""),
            "table_profile": profile.get("id", ""),
            "mapping_version": mapping_version,
            "source_row_number": row_index,
            "source_csv_row": header_index + 1 + row_index,
            "transformation_status": "",
            "review_status": "",
        }
        for item in original_plan:
            row[item["output"]] = _cell(padded[item["index"]])
        for column in profile["target_schema"]["columns"]:
            row[column["name"]] = ""
            if column["name"] in unit_targets:
                row[column["name"] + "__unit"] = ""
        if calendar_target:
            row[calendar_target] = ""

        cell_results = []
        for mapping in profile.get("column_mappings", []):
            target = mapping["target"]
            target_column = target_by_key[target.casefold()]
            if mapping.get("transform") == "constant":
                source_column = ""
                original_value = ""
            else:
                source_column = mapping.get("source", "")
                source_index = source_indices.get(_match_key(source_column))
                original_value = (
                    _cell(padded[source_index])
                    if source_index is not None and source_index < len(padded)
                    else ""
                )
            result = _transform_cell(
                original_value,
                mapping,
                target_column,
                period_rules_by_id,
                unit_rules_by_id,
                value_groups_by_target,
                unmatched_behavior,
                mapping_version,
            )
            row[target] = result["value"]
            if target in unit_targets:
                row[target + "__unit"] = result["standardized_unit"]
            if result.get("calendar") and calendar_target:
                row[calendar_target] = result["calendar"]
            cell_results.append(result)
            mapping_log.append({
                "document_id": document_id,
                "original_filename": filename,
                "dataset": dataset,
                "source_page": table.get("page_number", ""),
                "source_table": table.get("table_number", ""),
                "source_global_table": table.get("global_table_number", ""),
                "source_csv": table.get("csv_file", ""),
                "table_profile": profile.get("id", ""),
                "row_number": row_index,
                "source_csv_row": header_index + 1 + row_index,
                "target_column": target,
                "source_column": source_column,
                "original_value": result["original_value"],
                "standardized_value": result["value"],
                "mapping_rule": result["rule"],
                "mapping_version": mapping_version,
                "transformation_status": result["status"],
                "review_status": result["review"],
                "original_unit": result["original_unit"],
                "standardized_unit": result["standardized_unit"],
                "unit_factor": result["unit_factor"],
                "notes": result["notes"],
            })

        successes = [
            result for result in cell_results
            if result["status"] not in (
                "unmatched_value", "unmatched_period", "not_numeric",
                "missing_value",
            )
        ]
        failures = [
            result for result in cell_results
            if result["status"] in ("unmatched_value", "unmatched_period", "not_numeric")
        ]
        missing = [
            result for result in cell_results
            if result["status"] == "missing_value"
        ]
        review_parts = []
        for result in cell_results:
            if result["review"] and result["review"] != "ok":
                review_parts.append(result["review"])
        review_status = ";".join(dict.fromkeys(review_parts)) if review_parts else "ok"

        if not successes and not failures and missing:
            row_status = "blank"
        elif successes and not failures and not missing:
            row_status = "transformed"
        elif successes:
            row_status = "partial"
        else:
            row_status = "unmatched"
        row["transformation_status"] = row_status
        row["review_status"] = review_status

        counts["rows"] += 1
        counts["target_cells"] += len(cell_results)
        counts["mapped_cells"] += len(successes)
        counts["unmatched_cells"] += len(failures)
        counts["not_numeric_cells"] += len(
            [result for result in cell_results if result["status"] == "not_numeric"]
        )
        counts["missing_cells"] += len(missing)
        counts["review_cells"] += len(
            [result for result in cell_results if result["review"] != "ok"]
        )
        counts["values_changed"] += len(
            [result for result in cell_results if result.get("changed")]
        )
        if failures:
            counts["unmatched_rows"] += 1
        if review_status != "ok":
            counts["review_rows"] += 1
        output_rows.append(row)

    global_number = table.get("global_table_number", 0)
    page_number = table.get("page_number", 0)
    table_number = table.get("table_number", 0)
    filename_out = (
        "table_" + str(global_number).zfill(3)
        + "_page_" + str(page_number).zfill(4)
        + "_table_" + str(table_number).zfill(3) + ".csv"
    )
    csv_path = pathlib.Path(tmp_tables_dir) / filename_out
    _write_csv(csv_path, output_fields, output_rows)

    mapped_sources = {
        _match_key(mapping["source"])
        for mapping in profile.get("column_mappings", [])
        if mapping.get("source")
    }
    unmapped_source_columns = [
        column for column in profile["source_schema"].get("columns", [])
        if _match_key(column) not in mapped_sources
    ]
    table_status = STATUS_REVIEW if counts["review_cells"] or warnings else STATUS_HARMONIZED
    if not output_rows:
        table_status = STATUS_NOT_HARMONIZED
    column_mappings = [
        {
            "source": mapping.get("source", ""),
            "target": mapping.get("target", ""),
            "transform": mapping.get("transform", ""),
            "period_rule": mapping.get("period_rule", ""),
            "unit_rule": mapping.get("unit_rule", ""),
            "rule": mapping.get("rule", ""),
            "notes": mapping.get("notes", ""),
        }
        for mapping in profile.get("column_mappings", [])
    ]
    return {
        "global_table_number": global_number,
        "page_number": page_number,
        "table_number": table_number,
        "csv_file": table.get("csv_file", ""),
        "source_region": table.get("region", ""),
        "source_table_title": table.get("table_title", ""),
        "source_table_kind": table.get("normalized_kind", ""),
        "profile_id": profile.get("id", ""),
        "profile_description": profile.get("description", ""),
        "header_row_index": header_index,
        "header_original_used": header,
        "leading_rows": leading_rows,
        "original_row_count": table.get("row_count", ""),
        "data_row_count": counts["rows"],
        "column_count": len(original_plan),
        "source_columns": profile["source_schema"].get("columns", []),
        "target_columns": [
            column["name"] for column in profile["target_schema"]["columns"]
        ],
        "output_columns": output_fields,
        "column_mappings": column_mappings,
        "unit_columns": sorted(unit_targets),
        "unmapped_source_columns": unmapped_source_columns,
        "extraction_warnings": list(table.get("warnings", []) or []),
        "warnings": warnings,
        "counts": counts,
        "status": table_status,
        "harmonized_csv_filename": filename_out,
        "harmonized_csv": "",
    }


# ---------------------------------------------------------------------------
# Report and output helpers
# ---------------------------------------------------------------------------

def _output_paths(harmonized_dir):
    harmonized_dir = pathlib.Path(harmonized_dir)
    return {
        "output_dir": str(harmonized_dir),
        "harmonized_tables_dir": str(harmonized_dir / "harmonized_tables"),
        "harmonization_report_json": str(harmonized_dir / "harmonization_report.json"),
        "mapping_log_csv": str(harmonized_dir / "mapping_log.csv"),
        "harmonization_summary_txt": str(harmonized_dir / "harmonization_summary.txt"),
    }


def _config_descriptor(config, config_path=None):
    config = config or {}
    path_text = str(config_path) if config_path else ""
    checksum = ""
    if path_text and pathlib.Path(path_text).is_file():
        try:
            checksum = hashlib.sha256(
                pathlib.Path(path_text).read_bytes()
            ).hexdigest()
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
        "mapping_version": config.get("mapping_version", ""),
        "dataset": config.get("dataset", ""),
        "table_source": config.get("table_source", TABLE_SOURCE_RAW),
        "path": path_text,
        "sha256": checksum,
    }


def _quality_information(extraction_dir):
    path = pathlib.Path(extraction_dir) / "quality" / "quality_report.json"
    if not path.is_file():
        return {
            "available": False,
            "overall_status": "",
            "report_path": str(path),
            "note": "No quality report exists for this document.",
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {
            "available": False,
            "overall_status": "",
            "report_path": str(path),
            "note": "Quality report could not be read: " + str(exc),
        }
    return {
        "available": True,
        "overall_status": payload.get("overall_status", ""),
        "report_path": str(path),
        "note": "",
    }


def _table_csv_path(table, extraction_dir):
    csv_path = _string(table.get("csv_path"))
    if csv_path and pathlib.Path(csv_path).is_file():
        return csv_path, None
    csv_file = _string(table.get("csv_file"))
    if csv_file:
        candidate = pathlib.Path(extraction_dir) / csv_file
        if candidate.is_file():
            return str(candidate), None
    return "", (
        "Table CSV not found for global table "
        + str(table.get("global_table_number", "?")) + "."
    )


def _load_normalized_core_tables(extraction_dir):
    """Build table records from a document's normalized core-table output.

    The normalized report is treated as a read-only alternate table source.
    Absolute ``csv_path`` values in the report are deliberately ignored; every
    CSV is resolved beneath the current document's ``normalized/`` directory so
    that copied test fixtures cannot read outside their own processed folder.
    """
    extraction_dir = pathlib.Path(extraction_dir)
    normalized_dir = extraction_dir / "normalized"
    report_path = normalized_dir / "normalization_report.json"
    if not report_path.is_file():
        return [], {}, [
            "Normalized core table source was requested, but "
            "normalized/normalization_report.json does not exist. Run AgSS "
            "layout normalization on the Extraction screen first."
        ]
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [], {}, ["Could not read normalization report: " + str(exc)]
    if not isinstance(report, dict):
        return [], {}, ["Normalization report has an unexpected structure."]

    status = _string(report.get("status"))
    if status in ("failed", "no_core_tables"):
        return [], {}, [
            "Normalization status is '" + status
            + "'; no core tables are available for harmonization."
        ]
    raw_tables = report.get("tables", [])
    if not isinstance(raw_tables, list) or not raw_tables:
        return [], {}, ["Normalization report contains no core tables."]

    normalized_root = normalized_dir.resolve()
    tables = []
    errors = []
    for index, item in enumerate(raw_tables, start=1):
        if not isinstance(item, dict):
            errors.append(
                "Normalized table " + str(index) + " is not an object."
            )
            continue
        kind = _string(item.get("kind"))
        if kind not in ("core_crop_4col", "core_crop_6col"):
            errors.append(
                "Normalized table " + str(index) + " has unsupported kind '"
                + (kind or "unknown") + "'."
            )
            continue
        csv_file = _string(item.get("csv_file"))
        if not csv_file:
            errors.append(
                "Normalized table " + str(index) + " has no csv_file."
            )
            continue
        candidate = (normalized_dir / csv_file).resolve()
        try:
            candidate.relative_to(normalized_root)
        except ValueError:
            errors.append(
                "Normalized table " + str(index)
                + " points outside the normalized directory."
            )
            continue
        if not candidate.is_file():
            errors.append(
                "Normalized table CSV not found: " + str(candidate)
            )
            continue
        relative_csv = "normalized/" + csv_file.replace("\\", "/")
        tables.append({
            "global_table_number": index,
            "page_number": item.get("page_number", index),
            "table_number": 1,
            "csv_file": relative_csv,
            "csv_path": str(candidate),
            "row_count": item.get("row_count", 0),
            "column_count": item.get("column_count", 0),
            "data_row_count": item.get("row_count", 0),
            "header_original": item.get("columns", []),
            "warnings": [],
            "region": item.get("region", ""),
            "table_title": item.get("table_title", ""),
            "normalized_kind": kind,
        })

    if errors:
        return [], {}, errors
    summary = report.get("summary", {}) or {}
    provenance = {
        "table_source": TABLE_SOURCE_NORMALIZED,
        "report_path": str(report_path),
        "status": status,
        "generated_at": report.get("generated_at", ""),
        "core_tables": len(tables),
        "core_rows": summary.get("core_rows", 0),
        "core_completeness_pct": summary.get("core_completeness_pct"),
        "note": (
            "Harmonization used the separate normalized core tables. Raw "
            "extraction and the official quality report are unchanged."
        ),
    }
    return tables, provenance, []


def _summary_text(report):
    lines = [
        "ESS Data Harmonization Report",
        "=" * 60,
        "Document ID : " + str(report.get("doc_id", "")),
        "Filename    : " + str(report.get("filename", "")),
        "Dataset     : " + str(report.get("dataset", "")),
        "Table source: " + str(
            report.get("table_source", TABLE_SOURCE_RAW)
        ),
        "Started at  : " + str(report.get("started_at", "")),
        "Finished at : " + str(report.get("finished_at", "")),
        "Extraction  : " + str(report.get("extraction_status", "")),
        "",
        "OVERALL STATUS: " + str(report.get("overall_status", "")),
        "",
        "Mapping configuration",
        "-" * 40,
    ]
    cfg = report.get("mapping_config", {})
    lines += [
        "  Name            : " + str(cfg.get("name", "")),
        "  Version         : " + str(cfg.get("version", "")),
        "  Mapping version : " + str(cfg.get("mapping_version", "")),
        "  Dataset         : " + str(cfg.get("dataset", "")),
        "  Path            : " + str(cfg.get("path", "") or "not supplied"),
        "  SHA-256         : " + str(cfg.get("sha256", "")),
    ]
    source = report.get("source_provenance") or {}
    if source.get("report_path"):
        lines.append(
            "  Normalized source : " + str(source.get("report_path", ""))
        )
    lines += [
        "",
        "Harmonization counts",
        "-" * 40,
    ]
    summary = report.get("summary", {})
    lines += [
        "  Tables in source        : " + str(
            summary.get("tables_in_source", summary.get("tables_in_extraction", 0))
        ),
        "  Tables matched          : " + str(summary.get("tables_matched", 0)),
        "  Tables harmonized       : " + str(summary.get("tables_harmonized", 0)),
        "  Tables skipped          : " + str(summary.get("tables_skipped", 0)),
        "  Data rows processed     : " + str(summary.get("rows_processed", 0)),
        "  Target cells            : " + str(summary.get("target_cells", 0)),
        "  Successfully mapped     : " + str(summary.get("mapped_cells", 0)),
        "  Unmatched values        : " + str(summary.get("unmatched_cells", 0)),
        "  Missing source cells    : " + str(summary.get("missing_cells", 0)),
        "  Non-numeric values      : " + str(summary.get("not_numeric_cells", 0)),
        "  Cells needing review    : " + str(summary.get("review_cells", 0)),
        "  Values changed          : " + str(summary.get("values_changed", 0)),
        "  Rows with unmatched     : " + str(summary.get("unmatched_rows", 0)),
        "  Rows needing review     : " + str(summary.get("review_rows", 0)),
    ]
    if report.get("table_source") == TABLE_SOURCE_NORMALIZED:
        lines += [
            "",
            "Note: printed '-' and '*' markers are preserved but left blank in",
            "numeric targets and counted as review items. They are not zero.",
        ]

    tables = report.get("table_results", [])
    if tables:
        lines += ["", "Harmonized tables", "-" * 40]
        for table in tables:
            counts = table.get("counts", {})
            lines.append(
                "  Table " + str(table.get("global_table_number", "?"))
                + " (page " + str(table.get("page_number", "?"))
                + ", table " + str(table.get("table_number", "?"))
                + ") → " + str(table.get("status", ""))
                + "  | profile: " + str(table.get("profile_id", ""))
                + "  | rows: " + str(counts.get("rows", 0))
                + "  | mapped cells: " + str(counts.get("mapped_cells", 0))
                + "  | unmatched: " + str(counts.get("unmatched_cells", 0))
                + "  | review cells: " + str(counts.get("review_cells", 0))
            )
            for warning in table.get("warnings", []):
                lines.append("      warning: " + str(warning))

    skipped = report.get("skipped_tables", [])
    if skipped:
        lines += ["", "Skipped / unmatched tables", "-" * 40]
        for item in skipped:
            lines.append(
                "  Table " + str(item.get("global_table_number", "?"))
                + " (page " + str(item.get("page_number", "?"))
                + ", table " + str(item.get("table_number", "?"))
                + ") [" + str(item.get("reason_code", "")) + "] "
                + str(item.get("reason", ""))
            )

    unmatched = report.get("unmatched_values", [])
    if unmatched:
        lines += ["", "Unmatched values (first 20)", "-" * 40]
        for item in unmatched[:20]:
            lines.append(
                "  page " + str(item.get("source_page", ""))
                + ", table " + str(item.get("source_table", ""))
                + ", row " + str(item.get("row_number", ""))
                + ", target " + str(item.get("target_column", ""))
                + ": '" + str(item.get("original_value", "")) + "'"
                + " — " + str(item.get("review_status", ""))
            )
        if len(unmatched) > 20:
            lines.append(
                "  ... and " + str(len(unmatched) - 20)
                + " more (see harmonization_report.json / mapping_log.csv)."
            )

    warnings = report.get("warnings", [])
    if warnings:
        lines += ["", "Warnings (first 20)", "-" * 40]
        for warning in warnings[:20]:
            lines.append("  " + str(warning))
        if len(warnings) > 20:
            lines.append("  ... and " + str(len(warnings) - 20) + " more.")

    errors = report.get("errors", [])
    if errors:
        lines += ["", "Errors", "-" * 40]
        for error in errors:
            lines.append("  " + str(error))

    quality = report.get("quality_assessment", {})
    lines += [
        "",
        "Quality assessment linkage",
        "-" * 40,
        "  Available : " + str(quality.get("available", False)),
        "  Status    : " + str(quality.get("overall_status", "")),
        "  Report    : " + str(quality.get("report_path", "")),
    ]
    if quality.get("note"):
        lines.append("  Note      : " + str(quality["note"]))

    lines += ["", "Limitations", "-" * 40]
    for limitation in report.get("limitations", LIMITATIONS):
        lines.append("  - " + str(limitation))

    lines += ["", "Output files", "-" * 40]
    for key, value in report.get("outputs", {}).items():
        lines.append("  " + key + " : " + str(value))

    lines += [
        "",
        "NOTE: Original extraction files, quality reports and PDFs are not modified.",
        "NOTE: No CPI–AgSS join, forced common schema or commodity equivalence is performed.",
        "NOTE: Unmatched values remain unmatched; they are not guessed.",
    ]
    return "\n".join(lines) + "\n"


def _write_outputs(tmp_dir, report, mapping_log_rows):
    tmp_dir = pathlib.Path(tmp_dir)
    (tmp_dir / "harmonized_tables").mkdir(parents=True, exist_ok=True)
    _write_csv(tmp_dir / "mapping_log.csv", MAPPING_LOG_FIELDS, mapping_log_rows)
    _atomic_write_text(
        tmp_dir / "harmonization_report.json",
        json.dumps(report, indent=2, ensure_ascii=False),
    )
    _atomic_write_text(tmp_dir / "harmonization_summary.txt", _summary_text(report))


def _failed_report(
    document_id,
    filename,
    dataset,
    error_message,
    errors=None,
    warnings=None,
    config=None,
    config_path=None,
    config_errors=None,
    extraction_dir=None,
    harmonized_dir=None,
    extraction_status="",
):
    now = _now()
    outputs = _output_paths(harmonized_dir) if harmonized_dir is not None else {}
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "harmonizer_version": HARMONIZER_VERSION,
        "doc_id": document_id,
        "filename": filename,
        "dataset": dataset,
        "table_source": (
            (config or {}).get("table_source", TABLE_SOURCE_RAW)
            if isinstance(config, dict) else TABLE_SOURCE_RAW
        ),
        "started_at": now,
        "finished_at": now,
        "extraction_status": extraction_status or "unknown",
        "mapping_config": _config_descriptor(config, config_path),
        "config_validation": {
            "errors": list(config_errors or []),
            "warnings": list(warnings or []),
        },
        "quality_assessment": (
            _quality_information(extraction_dir)
            if extraction_dir is not None
            else {"available": False, "overall_status": "", "report_path": "", "note": ""}
        ),
        "overall_status": STATUS_NOT_HARMONIZED,
        "overall_status_formula": (
            "Not Harmonized: extraction output is missing or unreadable, the "
            "mapping configuration is invalid, or no table matched a profile."
        ),
        "summary": {
            "tables_in_extraction": 0,
            "tables_in_source": 0,
            "tables_matched": 0,
            "tables_harmonized": 0,
            "tables_skipped": 0,
            "rows_processed": 0,
            "target_cells": 0,
            "mapped_cells": 0,
            "unmatched_cells": 0,
            "missing_cells": 0,
            "not_numeric_cells": 0,
            "review_cells": 0,
            "values_changed": 0,
            "unmatched_rows": 0,
            "review_rows": 0,
            "mapping_log_rows": 0,
        },
        "table_results": [],
        "skipped_tables": [],
        "unmatched_values": [],
        "review_items": [],
        "warnings": list(warnings or []),
        "errors": list(errors or [error_message]),
        "extraction_warnings": [],
        "extraction_errors": [],
        "limitations": LIMITATIONS,
        "outputs": outputs,
    }
    if harmonized_dir is not None and extraction_dir is not None:
        try:
            extraction_dir = pathlib.Path(extraction_dir)
            extraction_dir.mkdir(parents=True, exist_ok=True)
            tmp_dir = pathlib.Path(
                tempfile.mkdtemp(dir=str(extraction_dir), prefix=".harmonized_tmp_")
            )
            try:
                _write_outputs(tmp_dir, report, [])
                publish_error = _publish_output(tmp_dir, pathlib.Path(harmonized_dir))
                if publish_error:
                    report["write_error"] = publish_error
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        except OSError as exc:
            report["write_error"] = "Could not write failed harmonization report: " + str(exc)
    return report


# ---------------------------------------------------------------------------
# Document harmonization
# ---------------------------------------------------------------------------

def harmonize_document(
    document_id,
    document_meta,
    config=None,
    config_path=None,
    output_root=None,
):
    """Harmonize one document's extracted tables without modifying them.

    ``config`` may be a mapping dictionary (validated here).  When it is omitted,
    ``config_path`` is loaded, or the dataset's shipped configuration under
    ``config/harmonization/{dataset}.json`` is used.

    Returns the full ``harmonization_report`` dictionary.  Output files are
    written under ``data/processed/{document_id}/harmonized/`` (or the test
    ``output_root``).  A failed run still writes a report and mapping-log header
    whenever the document directory can be resolved.
    """
    document_meta = document_meta or {}
    started_at = _now()
    filename = _string(document_meta.get("filename") or document_meta.get("name"))
    dataset = _string(document_meta.get("dataset"))

    root = _processed_root(output_root)
    try:
        dir_name = _safe_document_dir(document_id)
    except ValueError as exc:
        return _failed_report(
            document_id, filename, dataset, str(exc)
        )

    extraction_dir = root / dir_name
    harmonized_dir = extraction_dir / "harmonized"
    metadata_path = extraction_dir / "extraction_metadata.json"
    if not metadata_path.is_file():
        return _failed_report(
            document_id,
            filename,
            dataset,
            "Extraction output not found. Run extraction before harmonization.",
            extraction_dir=extraction_dir,
            harmonized_dir=harmonized_dir,
            extraction_status="missing",
        )

    try:
        with open(str(metadata_path), "r", encoding="utf-8") as handle:
            extraction_meta = json.load(handle)
    except (OSError, ValueError) as exc:
        return _failed_report(
            document_id,
            filename,
            dataset,
            "Could not read extraction metadata: " + str(exc),
            extraction_dir=extraction_dir,
            harmonized_dir=harmonized_dir,
            extraction_status="unreadable",
        )
    if not isinstance(extraction_meta, dict):
        return _failed_report(
            document_id,
            filename,
            dataset,
            "Extraction metadata has an unexpected structure.",
            extraction_dir=extraction_dir,
            harmonized_dir=harmonized_dir,
            extraction_status="unreadable",
        )

    extraction_document = extraction_meta.get("document") or {}
    if not isinstance(extraction_document, dict):
        extraction_document = {}
    filename = filename or _string(
        extraction_document.get("filename") or extraction_document.get("name")
    )
    dataset = dataset or _string(extraction_document.get("dataset"))
    extraction_status = _string(extraction_meta.get("status")) or "unknown"
    extraction_warnings = extraction_meta.get("warnings", []) or []
    extraction_errors = extraction_meta.get("errors", []) or []
    if isinstance(extraction_warnings, str):
        extraction_warnings = [extraction_warnings]
    if isinstance(extraction_errors, str):
        extraction_errors = [extraction_errors]
    extraction_tables = extraction_meta.get("tables", []) or []
    if not isinstance(extraction_tables, list):
        extraction_tables = []

    if extraction_status == "failed":
        return _failed_report(
            document_id,
            filename,
            dataset,
            "Extraction failed; harmonization is not possible.",
            errors=[str(item) for item in extraction_errors]
            or ["Extraction failed; harmonization is not possible."],
            extraction_dir=extraction_dir,
            harmonized_dir=harmonized_dir,
            extraction_status=extraction_status,
        )

    quality_info = _quality_information(extraction_dir)

    resolved_path = None
    if config is None:
        resolved_path = (
            pathlib.Path(config_path)
            if config_path is not None
            else config_path_for_dataset(dataset)
        )
        config, config_errors, config_warnings = load_config(dataset, resolved_path)
    else:
        config, config_errors, config_warnings = validate_config(
            config, expected_dataset=dataset or None
        )
        if config_path is not None:
            resolved_path = pathlib.Path(config_path)
    if config_errors:
        return _failed_report(
            document_id,
            filename,
            dataset,
            "Mapping configuration is invalid; harmonization was not run.",
            errors=config_errors,
            warnings=config_warnings,
            config=config,
            config_path=resolved_path,
            config_errors=config_errors,
            extraction_dir=extraction_dir,
            harmonized_dir=harmonized_dir,
            extraction_status=extraction_status,
        )

    table_source = config.get("table_source", TABLE_SOURCE_RAW)
    source_provenance = {
        "table_source": TABLE_SOURCE_RAW,
        "extraction_metadata": str(metadata_path),
        "note": "Harmonization used the raw extracted tables.",
    }
    if table_source == TABLE_SOURCE_NORMALIZED:
        normalized_tables, source_provenance, source_errors = (
            _load_normalized_core_tables(extraction_dir)
        )
        if source_errors:
            return _failed_report(
                document_id,
                filename,
                dataset,
                "Normalized core table source is invalid; harmonization was not run.",
                errors=source_errors,
                warnings=config_warnings,
                config=config,
                config_path=resolved_path,
                config_errors=config_errors,
                extraction_dir=extraction_dir,
                harmonized_dir=harmonized_dir,
                extraction_status=extraction_status,
            )
        extraction_tables = normalized_tables

    doc_year = (document_meta or {}).get("year")
    doc_sub = _string((document_meta or {}).get("sub")).strip()
    if doc_year and table_source == TABLE_SOURCE_NORMALIZED:
        for profile in config.get("profiles", []):
            for mapping in profile.get("column_mappings", []):
                if mapping.get("transform") == "constant":
                    if mapping.get("target") == "year":
                        mapping["constant"] = str(doc_year)
                    elif mapping.get("target") == "period_label" and doc_sub:
                        mapping["constant"] = str(doc_year) + " " + doc_sub

    mapping_version = config.get("mapping_version", "")
    warnings_list = list(config_warnings)
    if not quality_info.get("available"):
        warnings_list.append(
            "Quality assessment report is not available for this document. "
            "Run the Task 04 quality assessment to complete the workflow."
        )
    if extraction_warnings:
        warnings_list.append(
            "Extraction completed with " + str(len(extraction_warnings))
            + " warning(s); the original warning text is listed in "
            "'extraction_warnings'."
        )
    if not extraction_tables:
        warnings_list.append(
            "No normalized core tables are available for this document."
            if table_source == TABLE_SOURCE_NORMALIZED
            else "No tables were extracted for this document."
        )
    if not config.get("profiles"):
        warnings_list.append(
            "The mapping configuration contains no table profiles, so every "
            "table is left unmatched."
        )

    extraction_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = pathlib.Path(
        tempfile.mkdtemp(dir=str(extraction_dir), prefix=".harmonized_tmp_")
    )
    try:
        tmp_tables_dir = tmp_dir / "harmonized_tables"
        tmp_tables_dir.mkdir(parents=True, exist_ok=True)
        mapping_log = []
        table_results = []
        skipped_tables = []

        def add_skip(table, reason_code, reason):
            skipped_tables.append({
                "global_table_number": table.get("global_table_number", ""),
                "page_number": table.get("page_number", ""),
                "table_number": table.get("table_number", ""),
                "csv_file": table.get("csv_file", ""),
                "reason_code": reason_code,
                "reason": reason,
            })
            mapping_log.append({
                "document_id": document_id,
                "original_filename": filename,
                "dataset": dataset,
                "source_page": table.get("page_number", ""),
                "source_table": table.get("table_number", ""),
                "source_global_table": table.get("global_table_number", ""),
                "source_csv": table.get("csv_file", ""),
                "table_profile": "",
                "row_number": "",
                "source_csv_row": "",
                "target_column": "",
                "source_column": "",
                "original_value": "",
                "standardized_value": "",
                "mapping_rule": "",
                "mapping_version": mapping_version,
                "transformation_status": "table_skipped",
                "review_status": reason_code,
                "original_unit": "",
                "standardized_unit": "",
                "unit_factor": "",
                "notes": reason,
            })
            warnings_list.append(
                "Table " + str(table.get("global_table_number", "?"))
                + " was not harmonized: " + reason
            )

        for table in extraction_tables:
            if not isinstance(table, dict):
                continue
            csv_path, csv_error = _table_csv_path(table, extraction_dir)
            if csv_error:
                add_skip(table, "missing_table_csv", csv_error)
                continue
            rows, read_error = extractor.read_table_rows(csv_path)
            if read_error:
                add_skip(table, "unreadable_table_csv", read_error)
                continue
            if not rows:
                add_skip(table, "empty_table_csv", "The table CSV contains no rows.")
                continue

            matches = []
            attempts = []
            for profile in config.get("profiles", []):
                header_index, reason = _match_profile(profile, rows)
                if header_index is not None:
                    matches.append((profile, header_index))
                else:
                    attempts.append(
                        str(profile.get("id", "?")) + ": " + str(reason)
                    )

            if not matches:
                reason = "No configured table profile matched this header."
                if attempts:
                    reason += " " + " | ".join(attempts[:4])
                add_skip(table, "no_mapping_profile", reason)
                continue
            if len(matches) > 1:
                profile_ids = ", ".join(
                    str(profile.get("id", "?")) for profile, _ in matches
                )
                add_skip(
                    table,
                    "ambiguous_profile",
                    "More than one table profile matched this header ("
                    + profile_ids + "). The table was left unmatched rather "
                    "than choosing one silently.",
                )
                continue

            profile, header_index = matches[0]
            data_row_count = max(0, len(rows) - header_index - 1)
            if data_row_count == 0:
                add_skip(
                    table,
                    "no_data_rows",
                    "The table has no data rows after the configured header.",
                )
                continue
            try:
                result = _process_table(
                    table,
                    rows,
                    profile,
                    header_index,
                    config,
                    document_id,
                    filename,
                    dataset,
                    extraction_dir,
                    tmp_tables_dir,
                    mapping_log,
                )
            except Exception as exc:  # keep the document-level report alive
                add_skip(
                    table,
                    "processing_error",
                    "The table could not be harmonized: " + str(exc),
                )
                continue
            result["harmonized_csv"] = str(
                harmonized_dir / "harmonized_tables"
                / result["harmonized_csv_filename"]
            )
            table_results.append(result)
            for warning in result.get("warnings", []):
                warnings_list.append(
                    "Table " + str(result.get("global_table_number", "?"))
                    + ": " + str(warning)
                )
            for warning in result.get("extraction_warnings", []):
                warnings_list.append(
                    "Table " + str(result.get("global_table_number", "?"))
                    + " extraction warning: " + str(warning)
                )

        summary = {
            "tables_in_extraction": len(extraction_tables),
            "tables_in_source": len(extraction_tables),
            "tables_matched": len(table_results),
            "tables_harmonized": len([
                result for result in table_results
                if result.get("harmonized_csv")
            ]),
            "tables_skipped": len(skipped_tables),
            "rows_processed": sum(
                result.get("counts", {}).get("rows", 0)
                for result in table_results
            ),
            "target_cells": sum(
                result.get("counts", {}).get("target_cells", 0)
                for result in table_results
            ),
            "mapped_cells": sum(
                result.get("counts", {}).get("mapped_cells", 0)
                for result in table_results
            ),
            "unmatched_cells": sum(
                result.get("counts", {}).get("unmatched_cells", 0)
                for result in table_results
            ),
            "missing_cells": sum(
                result.get("counts", {}).get("missing_cells", 0)
                for result in table_results
            ),
            "not_numeric_cells": sum(
                result.get("counts", {}).get("not_numeric_cells", 0)
                for result in table_results
            ),
            "review_cells": sum(
                result.get("counts", {}).get("review_cells", 0)
                for result in table_results
            ),
            "values_changed": sum(
                result.get("counts", {}).get("values_changed", 0)
                for result in table_results
            ),
            "unmatched_rows": sum(
                result.get("counts", {}).get("unmatched_rows", 0)
                for result in table_results
            ),
            "review_rows": sum(
                result.get("counts", {}).get("review_rows", 0)
                for result in table_results
            ),
            "mapping_log_rows": len(mapping_log),
        }

        unmatched_values = []
        review_items = []
        for entry in mapping_log:
            if entry.get("transformation_status") in (
                "unmatched_value", "unmatched_period", "not_numeric"
            ):
                unmatched_values.append({
                    "source_page": entry.get("source_page", ""),
                    "source_table": entry.get("source_table", ""),
                    "source_global_table": entry.get("source_global_table", ""),
                    "row_number": entry.get("row_number", ""),
                    "target_column": entry.get("target_column", ""),
                    "source_column": entry.get("source_column", ""),
                    "original_value": entry.get("original_value", ""),
                    "mapping_rule": entry.get("mapping_rule", ""),
                    "review_status": entry.get("review_status", ""),
                    "notes": entry.get("notes", ""),
                })
            if (
                entry.get("review_status") not in ("", "ok")
                and entry.get("transformation_status") != "table_skipped"
            ):
                review_items.append({
                    "source_page": entry.get("source_page", ""),
                    "source_table": entry.get("source_table", ""),
                    "source_global_table": entry.get("source_global_table", ""),
                    "row_number": entry.get("row_number", ""),
                    "target_column": entry.get("target_column", ""),
                    "original_value": entry.get("original_value", ""),
                    "standardized_value": entry.get("standardized_value", ""),
                    "transformation_status": entry.get("transformation_status", ""),
                    "review_status": entry.get("review_status", ""),
                    "notes": entry.get("notes", ""),
                })

        has_review = (
            summary["review_cells"] > 0
            or summary["tables_skipped"] > 0
            or any(
                result.get("status") == STATUS_REVIEW
                for result in table_results
            )
        )
        if not table_results:
            overall_status = STATUS_NOT_HARMONIZED
        elif has_review:
            overall_status = STATUS_REVIEW
        else:
            overall_status = STATUS_HARMONIZED

        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "harmonizer_version": HARMONIZER_VERSION,
            "doc_id": document_id,
            "filename": filename,
            "dataset": dataset,
            "table_source": table_source,
            "source_provenance": source_provenance,
            "started_at": started_at,
            "finished_at": _now(),
            "extraction_status": extraction_status,
            "extraction_warnings": [str(item) for item in extraction_warnings],
            "extraction_errors": [str(item) for item in extraction_errors],
            "quality_assessment": quality_info,
            "mapping_config": _config_descriptor(config, resolved_path),
            "config_validation": {
                "errors": [],
                "warnings": list(config_warnings),
            },
            "overall_status": overall_status,
            "overall_status_formula": (
                "Not Harmonized: no table matched an approved profile or the "
                "run could not use extraction output. "
                "Harmonized with Review Items: at least one table was "
                "harmonized but unmatched values, missing values, non-numeric "
                "values, ambiguous headers, skipped tables or table warnings "
                "require review. "
                "Harmonized: every processed table was mapped without review "
                "items. No value is ever guessed to improve this status."
            ),
            "summary": summary,
            "table_results": table_results,
            "skipped_tables": skipped_tables,
            "unmatched_values": unmatched_values,
            "review_items": review_items,
            "warnings": warnings_list,
            "errors": [],
            "limitations": LIMITATIONS + list(config.get("limitations", [])),
            "outputs": _output_paths(harmonized_dir),
        }

        try:
            _write_outputs(tmp_dir, report, mapping_log)
        except OSError as exc:
            report["write_error"] = (
                "Could not write harmonization output files: " + str(exc)
            )
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return report

        publish_error = _publish_output(tmp_dir, harmonized_dir)
        if publish_error:
            report["write_error"] = publish_error
        return report
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def load_harmonization_report(document_id, output_root=None):
    """Return ``(report, error)`` for a saved harmonization report.

    ``(None, None)`` means harmonization has not been run for the document.
    """
    root = _processed_root(output_root)
    try:
        dir_name = _safe_document_dir(document_id)
    except ValueError as exc:
        return None, str(exc)
    path = root / dir_name / "harmonized" / "harmonization_report.json"
    if not path.is_file():
        return None, None
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            report = json.load(handle)
        return report, None
    except (OSError, ValueError) as exc:
        return None, "Could not read harmonization report: " + str(exc)


# === END OF MODULE ===
