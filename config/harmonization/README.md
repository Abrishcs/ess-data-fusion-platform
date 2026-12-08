# Harmonization mapping configurations

These JSON files are the shipped, dataset-specific mapping configurations used
by `src/harmonizer.py`.

- `CPI.json` contains verified table profiles for the clean CPI tables extracted
  from the March EFY2017 Inflation Report. It reads the raw extraction tables.
- `AgSS.json` contains verified profiles for the separate normalized 4-column
  and 6-column core crop tables of the 2014 E.C. Meher AgSS report. It does not
  map the sparse raw generic-grid tables.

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
| `table_source` | no | `raw_extraction` (default) reads the extracted tables. `normalized_core` reads the separate normalized core-table output. |
| `description` | no | Purpose and scope of the configuration. |
| `unmatched_value_behavior` | no | `blank` (default) leaves the standardized value empty; `keep_original` copies the normalized original text and flags it for review. No equivalence is inferred either way. |
| `cross_dataset_bridge` | no | Declares whether a documented bridge exists. This engine never applies a bridge automatically. |
| `limitations` | no | Extra limitations copied into the harmonization report. |
| `profiles` | yes | List of table profiles. An empty list is valid but every table will be unmatched. |

## Normalized core-table source

A configuration may set:

```json
"table_source": "normalized_core"
```

In that mode the engine reads:

```text
data/processed/{document_id}/normalized/normalization_report.json
data/processed/{document_id}/normalized/tables/*.csv
```

The report's relative `csv_file` values are resolved beneath the selected
document's own `normalized/` directory. Absolute `csv_path` values in the
normalization report are ignored so that copied test fixtures cannot read
outside their processed folder. Missing, malformed or outside-directory table
paths stop the run with a clear error; the engine never falls back to the raw
tables or silently skips them.

`table_source` affects harmonization input only:

- Raw extraction, extraction metadata and the official raw quality report are
  never modified.
- Normalized core completeness is a separate measure. It does not replace the
  official quality verdict.
- CPI remains on the default `raw_extraction` source.

### AgSS profiles

`AgSS.json` maps exactly two normalized core schemas:

- `agss_core_4col`: `Region`, `Crop`, `Number of Holders`,
  `Area in Hectares`, `Production in Quintals`, `Yield (Qt/Hac)`.
- `agss_core_6col`: `Region`, `Crop`, `Area`, `Area Standard Error`,
  `Area CV (%)`, `Production`, `Production Standard Error`,
  `Production CV (%)`.

Both profiles:

- copy `Region` and `Crop` as text without classification or relabelling;
- set `year` to the constant `2014`, `period_label` to `2014 Meher`, and
  `calendar` to `Ethiopian` from the report title and document metadata;
- record a `table_layout` constant (`4_column` or `6_column`);
- keep numeric values on their published scale with unit rules whose factor is
  `1`;
- preserve aggregate rows such as `Grain Crops` and `Cereals` exactly as
  printed. They are not dropped, relabelled or classified;
- leave printed `-`, `*` and malformed marker variants blank in numeric targets
  and flag them `not_numeric`. Markers are never converted to zero. The exact
  source text remains in the `original::` columns and mapping log;
- include no CPI-AgSS classification, unit, geography or period bridge and do
  not authorize fusion.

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
  unmatched values, review items, warnings, quality linkage, output paths,
  `table_source` and `source_provenance`.
- `harmonization_summary.txt` — a human-readable summary.

Original PDFs, extraction CSVs, extraction metadata and quality reports are
never modified.

## Adding a verified mapping

1. Extract a real document and inspect its table headers and values. If the
   configuration will use `normalized_core`, run and inspect the normalized
   output first.
2. Add a profile only for headers/values that are actually present.
3. Use explicit period labels and factor-only unit conversions.
4. Do not repair truncated OCR labels by guessing; either add a documented rule
   with evidence or leave them unmatched.
5. Preserve printed markers such as `-` and `*`. Do not turn them into zero or
   invent a meaning for them; let numeric targets flag them for review.
6. Run `python src/test_harmonizer.py`.
7. Re-run harmonization for the affected document and review the report.
