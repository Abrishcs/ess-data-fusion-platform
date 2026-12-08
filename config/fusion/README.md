# Fusion configurations

Fusion is **configuration-driven**. The engine never guesses a join key from
matching column names, and it never joins CPI and AgSS without a documented
cross-dataset bridge.

A same-dataset CPI append configuration is present:
`CPI_12m_overall_mar_nov_efy2017.json`. It appends the harmonized
`cpi_12m_overall` table from the March and November EFY2017 CPI reports.
It is available for validation and reviewer authorization; it does not join
CPI to AgSS.

There is still **no CPI-AgSS fusion configuration**. AgSS now has a separate
normalized-core harmonized output, but its official raw quality is **Poor**,
so the validator rejects it as a fusion source. No documented CPI-AgSS
classification/unit/geography/period bridge exists. The normalized core
completeness measure (97.28%) is separate and does not override the official
quality verdict for fusion. The CPI harmonized tables also contain month-only
rows with blank `period_label`/`calendar` keys. The CPI append configuration
does not use period keys; it preserves the printed month label in
`source_month` and leaves the standardized period blank. A period-based join
would still fail missing-key and unmatched-record checks, so no CPI-AgSS
fusion is authorized.

The Approval screen stays locked until a configuration in this directory
validates successfully and a reviewer explicitly authorizes it.

## File location

Create one UTF-8 JSON file per fusion, for example:

```
config/fusion/CPI_period_profile.json
```

The filename does not determine the fusion ID; the `fusion_id` field does.
Outputs are written to:

```
data/fused/{fusion_id}/
    fused_dataset.csv
    fusion_report.json
    validation_report.json
    source_lineage.csv
    fusion_summary.txt
```

A rejected fusion writes no dataset.

## Configuration format

```json
{
  "fusion_id": "example_period_join",
  "name": "Example period alignment",
  "version": "1.0.0",
  "description": "Technical example only; not an ESS statistical result.",
  "operation": "join",
  "join_type": "inner",
  "expected_cardinality": "one_to_one",
  "join_keys": [
    {"name": "period", "left": "period_label", "right": "period_label", "type": "period"},
    {"name": "calendar", "left": "calendar", "right": "calendar", "type": "text"}
  ],
  "sources": [
    {
      "id": "left",
      "dataset": "CPI",
      "document_id": "CPI_xxxxxxxxxxxx",
      "table_profile": "cpi_12m_overall",
      "required_columns": ["period_label", "calendar", "overall_inflation"],
      "column_types": {"period_label": "period", "calendar": "text", "overall_inflation": "number"}
    },
    {
      "id": "right",
      "dataset": "CPI",
      "document_id": "CPI_xxxxxxxxxxxx",
      "table_profile": "cpi_12m_food_nonfood",
      "required_columns": ["period_label", "calendar", "food_inflation", "nonfood_inflation"]
    }
  ],
  "output_schema": [
    {"name": "period_label", "source": "left", "column": "period_label", "type": "period"},
    {"name": "calendar", "source": "left", "column": "calendar", "type": "text"},
    {"name": "overall_inflation", "source": "left", "column": "overall_inflation", "type": "number", "unit": "percent"},
    {"name": "food_inflation", "source": "right", "column": "food_inflation", "type": "number", "unit": "percent"},
    {"name": "nonfood_inflation", "source": "right", "column": "nonfood_inflation", "type": "number", "unit": "percent"}
  ],
  "compatibility": {
    "allow_unmatched": false,
    "require_same_calendar": true,
    "require_same_units": true
  },
  "max_output_rows": 1000000,
  "referential_checks": [],
  "limitations": ["Any statistical interpretation must be reviewed by an economist."]
}
```

### Required fields

| Field | Meaning |
| --- | --- |
| `fusion_id` | Safe output identifier (`A-Z`, `a-z`, `0-9`, `.`, `_`, `-`; no path separators). |
| `name` | Human-readable fusion name. |
| `version` | Configuration version. |
| `operation` | `join` or `append`. |
| `sources` | At least two source objects. A join requires exactly two. |
| `output_schema` | Ordered output columns. Each column must have a unique `name`. |

### Source objects

Every source must specify:

- `id` — unique, safe source identifier.
- `dataset` — `CPI` or `AgSS`; must match the registered document.
- `document_id` — registered document ID.
- a table selector:
  - `table_profile`, or
  - `global_table_number`, or
  - `harmonized_table` (file name).
- `required_columns` — explicit list of columns required for the fusion.
- optional `column_types` — `number`, `integer`, `text`, `period`, `category`
  or `boolean`, used for numeric/key checks.
- optional `expected_columns` and `exact_columns` — detect unexpected columns.
- optional `period_column` — missing values are rejected.
- optional `category_columns` — inconsistent case/spacing is warned.
- optional `column_map` — for append fusion, maps an output name to the source
  column name.

For a join, `join_keys` must be explicit. A key may be a string (same column
name on both sides) or an object with `left`, `right`, `name` and `type`.
Key types are used to compare values; the engine does not infer keys from
matching column names.

### Join safety

Supported `expected_cardinality` values:

- `one_to_one` — both sides must have unique keys.
- `one_to_many` — the left source must be unique; the right may repeat.
- `many_to_one` — the right source must be unique; the left may repeat.
- `many_to_many` — rejected unless
  `compatibility.allow_many_to_many` is `true` **and** a non-empty
  `compatibility.many_to_many_justification` is supplied.

Unmatched records are rejected by default. Set
`compatibility.allow_unmatched` to `true` only after reviewing the unmatched
counts; they are then reported as warnings. A join that would multiply rows is
rejected.

Supported join types: `inner`, `left`, `right`, `outer`.

### Append safety

Append requires two or more sources. Each source must contain every output
column (or map it through `column_map`). Inferred data types and units must be
compatible. Calendar labels are compared when present.

### Cross-dataset compatibility

CPI and AgSS are different statistical populations. A configuration with
sources from different datasets is rejected unless it declares:

```json
"compatibility": {
  "cross_dataset_bridge": {
    "available": true,
    "bridge_id": "documented-bridge-id",
    "mapping_version": "1.0.0",
    "description": "Where the reviewed classification/unit/geography/period mapping is documented."
  }
}
```

The validator checks that the declaration is present and complete. It cannot
prove statistical equivalence; an economist must review the documented bridge.
No such real CPI–AgSS bridge currently exists in this project, so no real
cross-dataset fusion is authorized.

### Prerequisites

Before fusion, every source must have:

1. completed extraction output,
2. a saved quality assessment (Poor and Not Assessable sources are rejected;
   Needs Review is a warning),
3. a saved harmonization report and the selected harmonized table CSV,
4. matching provenance columns (`document_id`, `original_filename`, `dataset`,
   `source_page`, `source_table`, `table_profile`, `mapping_version`, etc.).

Source files are never modified. A successful fusion is the only operation
that writes under `data/fused/`.

### Technical tests

Synthetic fixtures and temporary configurations are used by
`src/test_validator.py` and `src/test_fusion.py`. They are clearly labelled
technical tests and do not represent ESS statistical observations.
