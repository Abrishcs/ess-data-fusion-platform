# Harmonization mapping configurations

These JSON files are the shipped, dataset-specific mapping configurations used
by `src/harmonizer.py`.

- `CPI.json` contains verified table profiles for the clean CPI tables extracted
  from the March EFY2017 Inflation Report.
- `AgSS.json` is intentionally a template with no profiles. No real AgSS
  extraction output or documented AgSS mapping was available, so no AgSS
  columns, values, periods or units are invented.

CPI and AgSS are harmonized separately. The engine never joins the two
datasets, forces a common schema, equates values, or creates a statistical
relationship.

## Top-level fields

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Human-readable configuration name. |
| `version` | yes | Configuration version. |
| `mapping_version` | yes | Version recorded on every mapping-log row. May equal `version`. |
| `dataset` | yes | `CPI` or `AgSS`. Must match the selected document. |
| `description` | no | Purpose and scope of the configuration. |
| `unmatched_value_behavior` | no | `blank` (default) leaves the standardized value empty; `keep_original` copies the normalized original text and flags it for review. No equivalence is inferred either way. |
| `cross_dataset_bridge` | no | Declares whether a documented bridge exists. This engine never applies a bridge automatically. |
| `limitations` | no | Extra limitations copied into the harmonization report. |
| `profiles` | yes | List of table profiles. An empty list is valid but every table will be unmatched. |

## Table profile

Each profile describes one expected source table and its target schema.

```json
{
  "id": "cpi_month_to_month",
  "description": "What this table is.",
  "source_schema": {
    "columns": ["Month", "General month-to-month inflation"],
    "header_row_index": 0,
    "exact_columns": true
  },
  "target_schema": {
    "columns": [
      {"name": "period_label", "type": "period", "required": true},
      {"name": "calendar", "type": "text", "required": true},
      {"name": "general_month_to_month_inflation",
       "type": "number", "required": true, "unit": "percent"}
    ]
  },
  "period_rules": [],
  "unit_rules": [],
  "value_mappings": [],
  "column_mappings": []
}
```

### Source schema and matching

- `columns` lists the expected extracted header labels. Matching ignores case,
  line breaks and repeated whitespace, but does not remove punctuation or repair
  spelling.
- `header_row_index` supports tables whose first extracted row is a title rather
  than a header. Leading rows are preserved in the report, not treated as data.
- `exact_columns: true` requires the non-blank header labels to match the
  configured set exactly. `false` allows extra columns. A header with duplicate
  labels is treated as ambiguous and the table is skipped.
- If more than one profile matches a table, the table is skipped as ambiguous.
  The engine never silently chooses a profile.

### Target schema

- `name` is the standardized output column. Names must be unique.
- `type` is one of `text`, `number`, `period`, `category`, `identifier`,
  `year`.
- `required` means a column mapping (or a period calendar target) must exist.
- `value_mapping_required` defaults to true for `category` targets.
- `unit` is descriptive metadata; conversion requires a `unit_rules` entry.

### Column mappings

```json
{
  "source": "Month",
  "target": "period_label",
  "transform": "period",
  "period_rule": "cpi_period_explicit_m2m",
  "rule": "CPI-M2M-COL-PERIOD",
  "notes": "Why this mapping is safe."
}
```

- `rule` is required and is recorded in the mapping log.
- `transform` is `copy`, `number`, `period`, `category` or `constant`.
- A `constant` mapping uses `"constant": "value"` instead of `source`.
- `period_rule` is required for `period` transforms.
- `unit_rule` is optional for `number` transforms.
- A source column may be mapped only once in a profile. A target column may be
  mapped only once. Both are validation errors.

### Period rules

Period values are normalized only through explicit configured labels:

```json
{
  "id": "cpi_period_explicit_m2m",
  "rule": "CPI-PER-M2M",
  "calendar": "Ethiopian",
  "calendar_target": "calendar",
  "explicit_values": [
    {"source": "MarchEFY 2016", "target": "March EFY2016",
     "rule": "CPI-PER-M2M-001"}
  ]
}
```

- `calendar` must be stated. The engine does not convert between calendars.
- `calendar_target` is populated only when an explicit period is matched.
- Month-only labels are left blank and flagged `period_year_not_explicit`.
  Years are never inferred from row order, headings or neighbouring rows.
- A non-matching label is left blank and flagged `period_unmatched`.

### Unit rules

```json
{
  "id": "fraction_to_percent",
  "rule": "UNIT-FRACTION-PERCENT",
  "source_unit": "fraction",
  "target_unit": "percent",
  "factor": "100"
}
```

- `factor` must be a finite number greater than zero.
- Only multiplication is supported. There is no offset conversion, date
  conversion or implicit unit assumption.
- The mapping log records the original unit, target unit and factor for every
  converted cell.
- A factor of `1` identifies/confirms a unit without scaling.

### Value mappings and classifications

```json
{
  "target": "item_standard",
  "classification": "CPI item label formatting",
  "rule": "CPI-ITEM-VALUE-MAP",
  "values": [
    {"source": "Vegetables", "target": "Vegetables",
     "rule": "CPI-ITEM-VALUE-002"}
  ]
}
```

- Value mapping keys are compared with whitespace and case normalized.
- Duplicate normalized source values in one group are validation errors.
- A `category` target must have a value mapping group.
- Values not present in the group are never guessed. They are left unmatched
  (or explicitly kept with review flagging if `keep_original` is configured).
- Classification mappings do not imply an official ESS classification or a
  cross-dataset bridge.

## Outputs

A successful or failed run writes under
`data/processed/{document_id}/harmonized/`:

- `harmonized_tables/` — one CSV per matched table, containing traceability
  fields, every original source column prefixed `original::`, and standardized
  target columns beside them.
- `mapping_log.csv` — one row per standardized cell transformation, including
  the mapping rule and mapping version.
- `harmonization_report.json` — configuration validation, table results,
  unmatched values, review items, warnings, quality linkage and output paths.
- `harmonization_summary.txt` — a human-readable summary.

Original PDFs, extraction CSVs, extraction metadata and quality reports are
never modified.

## Adding a verified mapping

1. Extract a real document and inspect its table headers and values.
2. Add a profile only for headers/values that are actually present.
3. Use explicit period labels and factor-only unit conversions.
4. Do not repair truncated OCR labels by guessing; either add a documented rule
   with evidence or leave them unmatched.
5. Run `python src/test_harmonizer.py`.
6. Re-run harmonization for the affected document and review the report.
