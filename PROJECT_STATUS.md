# PROJECT STATUS — ESS AUTOMATED DATA FUSION

**Status date:** 2026-11-18  
**Current task:** TASK 06 — Validation and Governed Fusion
**Task status:** **COMPLETE** (within the stated scope)
**Previous tasks:** TASK 03 — PDF Text and Table Extraction; TASK 04 — Data Quality Assessment; TASK 05 — Configuration-Driven Harmonization (all complete; retained as history below)
**Application:** `app.py` — Streamlit, six screens, ESS branding and CSS preserved

> **How to read this file:** sections 1–9 describe the completed Task 03
> extraction work. Section 10 describes the completed Task 04 quality-assessment
> work. Section 11 describes Task 05 harmonization. Section 12 describes Task 06
> validation and fusion, its verification results, the real-data limitation, and
> the recommended next step.

---

## 1. What this task changed

Task 03 replaces the Extraction placeholder with real, persistent extraction:

- Registered PDFs from SQLite can be selected on the **Extraction** screen.
- Text and tables are extracted with `pdfplumber`.
- Outputs are saved under `data/processed/{document_id}/`.
- The PDF itself is never modified.
- No OCR, harmonization, validation, or fusion was added.

The workflow remains the same six-screen application. Documents and PDFs from
Tasks 01 and 02 are untouched.

---

## 2. Extractor design

### 2.1 Module

`src/extractor.py` is the extraction engine. It has no Streamlit dependency and
exposes these functions:

| Function | Purpose |
| :--- | :--- |
| `extract_document(doc, output_root=None)` | Extract one registry document and return metadata. |
| `load_extraction(document_id, output_root=None)` | Load saved extraction metadata. |
| `load_text_pages(document_id, output_root=None)` | Load saved page-by-page text. |
| `read_table_rows(csv_path, max_rows=None)` | Read a saved table CSV for preview. |
| `processed_root()` | Return the configured output root. |

The output root defaults to `<project>/data/processed` and can be redirected
with `ESS_PROCESSED_DIR` for isolated tests.

### 2.2 Text extraction

Every page is processed in order:

- `page.extract_text()` returns the page text.
- Character, word, and line counts are recorded.
- Text is saved exactly as extracted; the extractor does not rewrite prose.
- Text-only PDFs produce text and zero tables.

### 2.3 Table extraction

The extractor uses pdfplumber's line-based table strategy only:

```python
TABLE_SETTINGS = {
    "vertical_strategy": "lines",
    "horizontal_strategy": "lines",
}
```

The text-based fallback strategy is deliberately not used, because it can turn
ordinary prose into false tables. Every table pdfplumber returns is preserved;
questionable tables are warned about, never silently dropped.

For each table the extractor records:

- document ID, original filename, dataset, year, period, and SHA-256;
- page number and table number on that page;
- global table number;
- original header row and all extracted rows;
- row count, data-row count, and column count;
- original row lengths;
- whether the header row is empty;
- whether rows have different lengths;
- whether the table may continue on the next page;
- warnings for that table.

The first row of each table CSV is the original extracted header row, followed
by the original extracted data rows. Missing cells remain empty. Rows are padded
only when a ragged table requires CSV columns; the original row lengths remain
in the metadata.

### 2.4 Detected conditions and warnings

The extractor reports:

- **Empty pages:** no text, no tables, and no images.
- **Image-only pages:** no text or tables, but image data is present.
- **Likely scanned PDF:** no extractable text anywhere, but images exist. The
  warning states that OCR is not implemented.
- **No extractable text:** a separate warning for blank, unsupported, or
  image-only PDFs.
- **Empty or incomplete headers:** original blanks are preserved and warned.
- **Single-column tables:** possible text blocks are preserved and marked.
- **Ragged rows:** short CSV rows are padded; original lengths are recorded.
- **Possible multi-page continuation:** the next page's first table has the same
  header. The tables stay separate and are not merged.
- **Invalid or missing PDF paths:** extraction fails cleanly with an error.
- **CSV write failures:** raw rows remain in metadata where possible.

Successful output is written into a temporary directory and then published to
the final document directory, so a re-run does not expose half-written output.

### 2.5 Output layout

```text
data/processed/{document_id}/
    extraction_metadata.json   # status, PDF info, summary, table metadata
    text.json                  # page-by-page text and page metrics
    tables_index.csv           # one row per detected table
    summary.txt                # human-readable extraction report
    tables/
        page_0001_table_001.csv
        page_0001_table_002.csv
        ...
```

`extraction_metadata.json` includes the document snapshot, extractor version,
timestamps, duration, PDF details, summary counts, warnings, errors, tables, and
absolute output paths. Table metadata includes raw header and row information
needed for traceability.

A failed extraction is represented by `status: "failed"` and explanatory
`errors`; no exception is deliberately raised into the Streamlit UI.

---

## 3. Extraction screen

The Extraction screen now provides:

1. **Source PDF selection** from the authoritative SQLite registry.
2. **Run / Re-run extraction** for the selected document.
3. **Extraction status** with page, text-page, and table counts.
4. **Extracted text preview** by page, read back from `text.json`.
5. **Extracted table preview** with the original header row and raw values.
6. **Warnings and errors** in expandable sections.
7. **Source references** with page number, table number, row/column counts, and
   possible-continuation markers.
8. **Downloads** for the summary, metadata, page text, table index, and selected
   table CSV.
9. **Extraction status by document**, read from persistent output files.

The screen reads saved files on later reruns. It does not depend on session-only
extraction state. Missing registered PDF paths are visible before extraction and
produce a clean failure rather than a crash.

Other UI updates:

- Dashboard pipeline now reports extraction progress from saved outputs.
- Dashboard copy no longer says extraction is unimplemented.
- Dataset module table reports extraction as implemented for both configured
  datasets.
- Approval checklist now shows `PDF text/tables extracted` as `Done`, `Partial`,
  `Not run`, or `No documents`.
- Approval remains locked; harmonization and validation are still missing.
- Persistence note now mentions `data/processed/{document_id}/`.

---

## 4. Files changed / added for TASK 03

| File | State |
| :--- | :--- |
| `src/extractor.py` | **Added:** text/table extraction, failure handling, persistent output, load/preview API |
| `src/test_extractor.py` | **Added:** 64 focused extraction checks with clearly labelled synthetic fixtures |
| `src/test_extraction_ui.py` | **Added:** 29 end-to-end AppTest checks against a seeded temporary SQLite registry |
| `app.py` | Modified: extractor import, real Extraction screen, pipeline/approval status, copy, persistence note |
| `requirements.txt` | Modified: added test-only `fpdf2>=2.7` and `Pillow>=10` for fixture generation |
| `PROJECT_STATUS.md` | Updated for TASK 03 (this file) |

No changes were made to `src/pdf_store.py` or `src/registry.py` in TASK 03.
`data/raw/CPI/*.pdf` was not modified.

No commit was created. Git baseline remains:

```text
3e9d570 Task01 checkpoint: before persistent PDF storage
```

A pre-TASK-03 checkpoint is retained outside the repository at:

```text
C:\Users\Administrator\AppData\Local\Temp\opencode\ess_task02_checkpoint_20261116_203626
```

---

## 5. Verification results

All tests were run with the system Python 3.12 installation.

| Check | Result |
| :--- | :--- |
| `python src/test_registry.py` | **50 / 50 passed** |
| `python src/test_pdf_store.py` | **23 / 23 passed** |
| `python src/test_integration.py` | **63 / 63 passed** |
| `python src/test_extractor.py` | **64 / 64 passed** |
| `python src/test_extraction_ui.py` | **29 / 29 passed** |
| `python src/test_screens.py` | **6 / 6 screens rendered, 0 exceptions** |
| `py_compile` for `app.py` and all `src/*.py` modules | Passed (11 files) |
| SQLite `PRAGMA integrity_check` on `data/ess_registry.db` | `ok` (currently 0 document rows) |

The extraction tests cover:

- valid digital PDFs with text;
- valid PDFs with drawn tables;
- text-only PDFs with zero tables;
- empty pages;
- image-only/scanned-like PDFs;
- invalid PDF bytes;
- missing PDF paths;
- missing document IDs;
- missing table CSVs;
- re-running and replacing previous output safely;
- preservation of original headers, values, empty cells, page numbers, and table
  numbers;
- persistent metadata, text, summary, table index, and table CSV outputs.

The UI test seeds a temporary SQLite registry and a clearly labelled synthetic
table PDF, selects the document on the Extraction screen, runs extraction,
reloads the saved outputs, checks the preview widgets, and runs extraction a
second time. It never opens the real registry or real PDF storage.

The AppTest screen suite still uses an isolated temporary registry and renders
all six screens with zero exceptions.

### Real CPI smoke check

The real SQLite registry currently has **0 rows**, so the two real ESS CPI PDFs
under `data/raw/CPI/` were **not registered** and were not used as the formal
application test. Their Task 01 metadata was session-only and cannot be
reconstructed automatically.

As an additional read-only engineering check, both PDFs were extracted into a
temporary output root with no registry or real `data/processed` writes:

| Report PDF | Pages | Text pages | Tables | Warnings | Errors |
| :--- | ---: | ---: | ---: | ---: | ---: |
| August EFY2017 | 13 | 13 | 18 | 15 | 0 |
| March EFY2017 | 12 | 12 | 16 | 13 | 0 |

Both returned `completed_with_warnings`, were not classified as scanned, and had
no empty or image-only pages. The warnings are mainly single-column structures
that may be text blocks rather than statistical tables, plus blank header cells.
They were preserved and flagged rather than dropped. The temporary output was
deleted afterwards. This smoke check is not a substitute for comparing extracted
values with the official ESS tables.

---

## 6. Behaviour matrix

| Input / action | Extractor result | Output |
| :--- | :--- | :--- |
| Digital text PDF | Text saved, tables if drawn lines exist | `completed`, or warnings if the PDF needs them |
| Digital table PDF | Tables saved with original headers and rows | `completed` / `completed_with_warnings` |
| Text-only PDF | Text saved; zero tables | `completed` |
| Empty page | Page recorded, warning issued | `completed_with_warnings` |
| Image-only page | Page recorded, warning issued | `completed_with_warnings` |
| Likely scanned PDF | No text invented; OCR limitation reported | `completed_with_warnings` |
| Invalid PDF bytes | Clean failure, error recorded | `failed` |
| Missing PDF path | Clean failure, error recorded | `failed` |
| Re-run extraction | Temporary output replaces the prior directory | New metadata/artefacts |
| Missing document ID | Clean failure, no output directory | `failed` |

---

## 7. How to use the Extraction screen

1. Add or restore a PDF on **Documents** so it has a SQLite registry row and a
   valid `disk_path`.
2. Open **Extraction** and select the document.
3. Check the displayed PDF path and period.
4. Click **Run extraction**.
5. Review text, tables, warnings, and source references.
6. Use the download buttons for the summary, metadata, text, table index, and
   selected table CSV.
7. Review status on the Dashboard and Approval screens.

Output is persistent. Removing a document from the Documents screen does not
currently remove its `data/processed/{document_id}/` directory; that cleanup is
outside TASK 03.

---

## 8. Known limitations / not in this task

1. **No OCR.** Scanned/image-only PDFs are detected and reported; their text is
   not guessed or generated.
2. **Line-based tables only.** Borderless tables may not be detected; using the
   text strategy was rejected because it produces false tables from prose.
3. **Tables can include text blocks.** Single-column structures are preserved
   and warned about rather than discarded. A human must decide whether they are
   genuine statistical tables.
4. **No cross-page merge.** Matching headers on the next page are marked as a
   possible continuation, but rows are kept in separate per-page CSVs.
5. **No validation against official ESS tables.** The smoke check confirms the
   engine runs on real CPI PDFs; it does not prove numerical or structural
   correctness.
6. **Real CPI PDFs are not in the registry.** They still need to be re-uploaded
   through Documents to regain their original filename, period, and provenance.
7. **No automatic processed-output cleanup.** Deleting a registry document does
   not delete its extraction directory.
8. **No harmonization, validation, or fusion.** Approval remains locked.
9. **Absolute output paths.** Metadata stores local absolute paths; it is not a
   portable export.
10. **Quality assessment was outside TASK 03.** It is implemented in TASK 04;
    see section 10. `assess_pdf()` now delegates to the shared extractor PDF
    classifier and returns `Digital`, `Likely Scanned`, or `Unknown`.

---

## 9. Status

TASK 03 is complete within the requested scope:

- Real text and table extraction is implemented in `src/extractor.py`.
- Extracted artefacts persist under `data/processed/{document_id}/`.
- Original PDFs are never modified.
- Empty, text-only, table, invalid, missing-path, and image-only cases are
  covered by automated tests.
- The Extraction screen is functional and covered by an AppTest end-to-end flow.
- Existing Tasks 01 and 02 still pass their test suites.
- No OCR, harmonization, validation, fusion, or approval work was started.

---

# TASK 04 — DATA QUALITY ASSESSMENT

## 10. What Task 04 adds

Task 04 adds a reusable, read-only quality-assessment engine for extraction
outputs and exposes it through the existing Extraction, Dashboard, and Approval
screens. It does not rebuild the six-screen application and does not add
harmonization, validation, fusion, or approval logic.

The original PDFs and existing extraction artefacts are not modified. Quality
outputs are written in a separate directory:

```text
data/processed/{document_id}/quality/
    quality_report.json
    table_quality.csv
    quality_summary.txt
```

## 10.1 Quality engine

`src/quality.py` is independent of Streamlit and exposes:

| Function | Purpose |
| :--- | :--- |
| `assess_document(document_id, document_meta, output_root=None)` | Assess all saved tables for one document and write the three report files. |
| `load_quality_report(document_id, output_root=None)` | Load a saved report, returning `(report, error)`. |
| `assess_pdf_quality(pdf_bytes)` | Registration-time PDF classification; delegates to the extractor. |

The engine reuses extractor functionality rather than re-implementing it:

- `extractor.classify_pdf_bytes()` owns registration-time PDF classification.
- `extractor._safe_document_dir()` defines the output directory name, so quality
  assessment and extraction cannot disagree about the path.
- `extractor.read_table_rows()` reads the saved table CSVs.
- Extractor metadata is used for ragged rows, original row lengths, possible
  continuation tables, raw-row fallback when a CSV could not be written, and
  verbatim warnings.

### Checks performed

| Area | Checks |
| :--- | :--- |
| Structure | Empty table, header-only table, completely empty columns, blank header cells, duplicate header labels, inconsistent CSV row lengths, and original ragged structure recorded by the extractor. |
| Completeness | Missing cells, missing-value percentage per table, excessive-missing-column observations, and cell-weighted document completeness. |
| Uniqueness | Exact duplicate non-empty rows and conservative potential-duplicate records after normalising case, repeated whitespace, and equivalent numeric formatting. Fully empty rows are reported separately and are not counted as duplicate records. |
| Data types | Numeric columns containing non-numeric text, columns mixing date-like and numeric values, columns mixing Ethiopian fiscal years (EFY) with Gregorian years, and non-consecutive year ranges such as `2016/18`. |
| Extraction quality | Extractor warnings, empty pages, image-only pages, likely-scanned PDFs, blank headers, single-column/text-block tables, ragged rows, possible continuation tables, unreadable table CSVs, and raw-row fallback. |

Every issue carries document ID, filename, dataset, page number, table number,
global table number, CSV reference, column name where applicable, row
reference where applicable, a description, and a severity (`info`, `warning`,
or `error`).

### Completeness and status rules

Document completeness is:

```text
100 × (total non-missing cells across all assessed tables)
      / (total cells across all assessed tables)
```

It is not an average of table percentages and is not a weighted quality score.
Tables with no assessable cells are excluded from the cell total.

Statuses are applied in this order:

1. **Not Assessable** — extraction failed or no extraction output exists.
2. **Needs Review** — no tables were extracted (text may still be useful).
3. **Poor** — completeness below 60% or a structural check failed.
4. **Needs Review** — any issue was observed, including info-level warnings,
   empty rows, duplicates, potential duplicates, missing values, data-type or
   date/year concerns, or extractor warnings.
5. **Good** — no issues and 100% complete.

The 60% boundary is a documented review threshold, not a hidden weighted score.
A failed report still writes all three required output files.

## 10.2 Streamlit integration

### Extraction screen

The quality panel provides:

- selection through the existing extracted-document selector;
- **Run quality assessment** and **Re-run quality assessment**;
- overall status and quality indicators;
- per-table completeness, structural consistency, duplicate counts, potential
  duplicate counts, data-type issues, and status;
- severity filtering for all document- and table-level issues;
- row references in the issue table;
- a read-only preview of `quality_summary.txt`;
- downloads for all three report files.

### Dashboard and Approval

- The Dashboard pipeline reports extraction plus quality-assessment progress
  and a status mix (`Good`, `Needs Review`, `Poor`, `Not Assessable`).
- The Dataset modules table reports Quality as implemented for both datasets.
- The Approval checklist reports `PDF quality assessed` and the actual quality
  status mix.
- The **Authorize Fusion** button remains disabled. No approval workflow was
  implemented.

## 10.3 `assess_pdf()` registration path

`assess_pdf()` has one production call site: `make_doc()` during registration.
It is a lightweight classification step and does not run full extraction or
create extraction output. It now delegates through:

```text
app.assess_pdf()
  -> quality.assess_pdf_quality()
    -> extractor.classify_pdf_bytes()
```

The classifier samples the first five pages so registration remains fast. A
PDF with text only after those pages can be classified as `Likely Scanned` or
`Unknown` until full extraction is run. This limitation is documented in the
extractor function.

## 10.4 Files changed / added for TASK 04

| File | State |
| :--- | :--- |
| `src/quality.py` | **Added:** quality engine, table/document checks, report persistence, extractor reuse |
| `src/test_quality.py` | **Added:** 79 focused quality checks, including one real-extraction integration test |
| `src/test_quality_ui.py` | **Added:** 38 isolated AppTest checks for the quality panel, Dashboard, and locked Approval view |
| `src/extractor.py` | Modified: added `classify_pdf_bytes()` and `io` import; no extraction behaviour removed |
| `app.py` | Modified: quality import/panel, Dashboard progress, module table, Approval status mix, quality downloads/preview, `assess_pdf()` documentation |
| `PROJECT_STATUS.md` | Updated for TASK 04 (this section) |

No changes were made to `src/pdf_store.py` or `src/registry.py`. No original
PDF under `data/raw/` was modified. Existing extraction CSVs and metadata were
not rewritten; only the separate quality directory was generated. No commit
was created.

Current Git baseline before the uncommitted Task 04 changes:

```text
7067c32 Task04 checkpoint: before quality assessment engine
```

A pre-edit checkpoint is retained outside the repository at:

```text
C:\Users\Administrator\AppData\Local\Temp\opencode\ess_task04_handover_checkpoint_20261118_052040
```

The real registry still has 2 rows and `PRAGMA integrity_check` returns `ok`.

## 10.5 Verification results

All suites were run with the system Python 3.12 installation. The final results
were:

| Check | Result |
| :--- | :--- |
| `python src/test_registry.py` | **50 / 50 passed** |
| `python src/test_pdf_store.py` | **23 / 23 passed** |
| `python src/test_integration.py` | **63 / 63 passed** |
| `python src/test_extractor.py` | **64 / 64 passed** |
| `python src/test_extraction_ui.py` | **29 / 29 passed** |
| `python src/test_quality.py` | **79 / 79 passed** |
| `python src/test_quality_ui.py` | **38 / 38 passed** |
| `python src/test_screens.py` | **6 / 6 screens rendered, 0 exceptions** |
| `py_compile` for `app.py` and every `src/*.py` module | Passed |
| SQLite `PRAGMA integrity_check` on `data/ess_registry.db` | `ok` (2 document rows) |

The quality suite covers clean tables, missing values, empty structures,
duplicate headers, ragged and padded rows, exact duplicates, potential
duplicates, empty rows, mixed numeric types, EFY/Gregorian inconsistencies,
invalid year ranges, extractor warnings, continuation flags, multiple tables,
cell-weighted completeness, missing CSV fallback, missing extraction output,
failed extraction, report generation, report round-trips, repeated assessment,
and a real CPI extraction.

The UI test seeds an isolated registry and synthetic extraction output, never
opens the real registry or real processed outputs, and verifies selection,
assessment, report display, severity filtering, all three downloads, re-running,
Dashboard quality progress, Approval quality status, and that approval remains
locked.

### Real CPI quality result

The existing March EFY2017 CPI extraction was assessed read-only. The generated
report under `data/processed/CPI_3c38829f163b/quality/` shows:

| Indicator | Result |
| :--- | :--- |
| Document ID | `CPI_3c38829f163b` |
| Filename | `1.Inflation Report Mar, EFY 2017 final.pdf` |
| Dataset | CPI |
| Extraction status | `completed_with_warnings` |
| Pages / tables | 12 / 16 |
| Overall status | **Needs Review** |
| Completeness | **83.1%** (260 of 313 cells; 53 missing) |
| Structural consistency | **OK** |
| Duplicate data rows | **1** |
| Potential duplicate records | **0** |
| Data-type issue count | **5** |
| Total issues | **53** (13 document-level, 40 table-level) |
| Table status mix | 3 Good, 12 Needs Review, 1 Poor |

Table 16 is the only **Poor** table (40.0% complete). The three **Good** tables
are 5, 7, and 10. The duplicate-row count excludes completely empty spacer rows.
The date/year checks were corrected for concatenated labels such as
`MarchEFY 2016`; after that correction, the real report has no calendar or
year-range false positives. All three required quality files exist.

This is a structural and extraction-quality assessment only. It does not compare
values with the official ESS tables and does not prove that extracted numbers are
semantically correct.

## 10.6 Known limitations of TASK 04

1. **Quality is tied to the current extraction.** Re-running extraction replaces
   the document output directory and removes its old quality report; quality
   assessment must be run again.
2. **No OCR.** Scanned or image-only PDFs can be marked Not Assessable or Needs
   Review, but no text is invented.
3. **Heuristics are conservative, not authoritative.** Single-column tables,
   potential duplicates, and date/year checks are observations for a human, not
   automatic corrections.
4. **No cross-page merge.** Possible continuation tables are flagged but remain
   separate, so they are assessed as separate tables.
5. **No semantic validation.** The engine checks structure, completeness,
   duplicates, and lightweight type/calendar consistency. It does not validate
   definitions, totals, official regional classifications, or publication
   accuracy.
6. **Extractor artefacts affect quality results.** Text blocks and prose that
   pdfplumber returns as tables are assessed and flagged rather than discarded.
7. **Absolute output paths.** Report outputs store local absolute paths and are
   not a portable export.
8. **No harmonization, validation, fusion, or approval.** Approval remains
   locked.

---

# TASK 05 — CONFIGURATION-DRIVEN HARMONIZATION

## 11. What Task 05 adds

Task 05 replaces the Harmonization placeholder with a reusable,
configuration-driven harmonization engine and a working Streamlit workflow. It
harmonizes extracted CPI and AgSS tables separately. It does not validate,
join, fuse, or approve data.

The key boundaries are deliberate:

- CPI and AgSS are never joined, forced into one schema, or treated as
  equivalent.
- Original column names, values, units, and period labels remain beside every
  standardized form.
- Years and dates are never inferred. A period is normalized only when an
  explicit configured label matches.
- Values without a documented mapping stay blank and are flagged for review;
  they are never copied as if equivalent.
- No CPI–AgSS classification bridge is included or applied.
- Approval remains locked; validation and final fusion are still unimplemented.

## 11.1 Harmonization engine

`src/harmonizer.py` is independent of Streamlit. Its public API is:

| Function | Purpose |
| :--- | :--- |
| `config_path_for_dataset(dataset)` | Resolve `config/harmonization/{dataset}.json`, with an `ESS_HARMONIZATION_CONFIG_DIR` test override. |
| `validate_config(config, expected_dataset=None)` | Validate and normalize a mapping configuration; returns `(config, errors, warnings)`. |
| `load_config(dataset, config_path=None)` | Load and validate a JSON configuration. |
| `harmonize_document(document_id, document_meta, config=None, config_path=None, output_root=None)` | Harmonize one document's extracted tables and write outputs. |
| `load_harmonization_report(document_id, output_root=None)` | Load a saved report, returning `(report, error)`. |

The engine reads extraction metadata and table CSVs only. It reuses
`extractor._safe_document_dir()`, `extractor.read_table_rows()`, and the existing
processed-output directory convention, so it does not create a competing path
or output system.

Output layout:

```text
data/processed/{document_id}/harmonized/
    harmonized_tables/
        table_005_page_0004_table_002.csv
        ...
    harmonization_report.json
    mapping_log.csv
    harmonization_summary.txt
```

Outputs are written to a temporary directory and published atomically. A
repeated run replaces only the document's `harmonized/` directory; extraction
metadata, extraction CSVs, quality reports, and PDFs are never modified.

### Validation and matching

The engine reports understandable errors or warnings for:

- missing, unreadable, empty, or invalid JSON configurations;
- a configuration whose `dataset` does not match the selected document;
- missing `name`, `version`, `mapping_version`, `dataset`, or `profiles`;
- duplicate target columns;
- duplicate source columns or duplicate target mappings in one profile;
- duplicate normalized value-mapping keys;
- unknown period-rule or unit-rule references;
- invalid numeric unit factors (non-finite or not greater than zero);
- malformed target schemas or profile structures;
- ambiguous table profiles: if more than one profile matches a header, the
  table is skipped rather than guessed;
- tables with duplicate header labels or unsupported headers;
- missing extraction output or failed extraction;
- profiles with no configured periods or units where a transform requires them;
- extraction warnings, leading rows before the configured header, and other
  review conditions.

A configuration with no profiles is valid but produces a report with every
table unmatched. This is used deliberately for the AgSS template.

### Transformations

Supported column transforms are `copy`, `number`, `period`, `category`, and
`constant`.

- Column matching ignores case, line breaks, and repeated whitespace, but does
  not repair spelling or punctuation.
- `exact_columns` can require the configured non-blank header set to match
  exactly; otherwise extra columns are allowed.
- `header_row_index` supports extracted tables with a title row before the
  header. Leading rows are preserved in the report, not treated as data.
- Numeric formatting is normalized without inventing values. Percent signs,
  thousands separators, and parenthesized negatives are handled only when the
  source configuration declares the relevant unit.
- Unit conversion is multiplication by a configured finite factor only. No
  offset conversion, calendar conversion, or implicit unit assumption exists.
- Period normalization uses only explicit configured source labels. Month-only
  rows are left blank and flagged `period_year_not_explicit`.
- Category/value mapping uses only explicitly configured values. Unmapped
  values remain blank (default) and are flagged `unmatched_value`.
- Classification mappings are declared as project mappings; they do not imply
  an official ESS classification or a cross-dataset equivalence.

### Preservation and traceability

Every harmonized table CSV contains:

- document ID, original filename, dataset, source page, source table/global
  table number, and source row number;
- original source columns named `original::<column>`;
- standardized target columns;
- mapping rule and mapping version per row;
- transformation and review status;
- unit columns named `<target>__unit` when a unit rule applies;
- original and standardized values in the mapping log.

`mapping_log.csv` records every target-cell transformation (including period
and category mappings), the mapping rule, mapping version, original and
standardized values, units, factor, status, and review status.
`harmonization_report.json` records the configuration descriptor and checksum, quality-report
linkage, table results, skipped tables, unmatched values, review items,
warnings, limitations, and output paths. `harmonization_summary.txt` is the
human-readable version.

## 11.2 Shipped configuration files

The authoritative configurations are:

| File | Contents |
| :--- | :--- |
| `config/harmonization/CPI.json` | Four verified profiles for the clean March EFY2017 CPI extraction: `cpi_item_inflation`, `cpi_month_to_month`, `cpi_12m_overall`, and `cpi_12m_food_nonfood`. Mapping version `1.0.0`. |
| `config/harmonization/AgSS.json` | A valid template with `profiles: []`. No verified AgSS extraction or documented AgSS schema/mapping was available, so no AgSS columns, values, periods, units, or classifications are invented. |
| `config/harmonization/README.md` | Mapping-format documentation and unmatched-value behaviour. |

The CPI configuration maps only headers and labels that are actually present in
the extracted CSV files. Safe identity/formatting-only CPI item mappings are
included for fully legible labels. Truncated or malformed labels are deliberately
left unmatched. No CPI–AgSS bridge is present; both configurations declare
`cross_dataset_bridge.available: false`.

The existing rule-file registry was extended, not replaced: a Mapping-rules
upload may now use either the legacy provisional `name`/`version`/`items`
envelope or the documented harmonization format. Harmonization configurations are
validated by `src/harmonizer.py` before they can be stored in the session
registry. Target schemas remain structure-checked only.

## 11.3 Streamlit workflow

The Harmonization screen now provides:

1. **Source document selection** with visible extraction and quality status.
2. **Prerequisite blocking** when extraction or quality assessment is missing
   or failed.
3. **Mapping configuration review** for shipped and session-uploaded
   configurations, including mapping version, dataset, profile table, profile
   counts, limitations, warnings, and a JSON download.
4. **Run / Re-run harmonization** with clear success, warning, or error logging.
5. **Harmonized table preview** with original columns beside standardized
   columns.
6. **Mapping-log inspection** with a transformation-status filter.
7. **Unmatched/review inspection**, skipped-table list, warnings, configuration
   validation, and limitations.
8. **Downloads** for the selected table CSV, report JSON, mapping log CSV, and
   summary TXT.

Other screens were updated without changing the six-screen navigation or ESS
branding:

- Dashboard pipeline and captions now report saved harmonization progress.
- Dataset module and platform status copy distinguish CPI (implemented and
  exercised on real data) from AgSS (template only).
- Approval loads saved harmonization reports into the mapping-review and
  unmatched-record summaries and includes harmonization/mapping checklist rows.
- The Approval button remains disabled with an explicit validation/fusion
  lock message.

## 11.4 Files changed / added for TASK 05

| File | State |
| :--- | :--- |
| `src/harmonizer.py` | **Added:** configuration validation, table-profile matching, column/value/period/unit transforms, mapping log, report generation, atomic output publishing |
| `src/test_harmonizer.py` | **Added:** 16 tests covering required validation, transformation, preservation, repeated-run, dataset-separation, report, and real-CPI cases |
| `config/harmonization/CPI.json` | **Added:** verified March EFY2017 CPI profiles and documented limitations |
| `config/harmonization/AgSS.json` | **Added:** template-only AgSS configuration with no invented mappings |
| `config/harmonization/README.md` | **Added:** mapping-format documentation |
| `app.py` | Modified: harmonizer import/statuses, Dashboard progress, rule-file validation, full Harmonization screen, Approval mapping/unmatched panels, locked-status copy |
| `PROJECT_STATUS.md` | Updated for TASK 05 (this section) |
| `data/processed/CPI_3c38829f163b/harmonized/` | **Generated:** real CPI harmonization output |
| `data/processed/CPI_3c38829f163b/quality/` | **Generated:** missing Task 04 quality report, using the existing engine |

No original PDF, extraction CSV, extraction metadata, summary, or existing
quality report was rewritten by the harmonizer. The March quality report did not
exist before the UI prerequisite check; it was generated with the existing
Task 04 engine. No November quality report is required or generated for Task 05.
`data/ess_registry.db` was restored to its exact HEAD bytes after an `init_db()`
call rewrote only the file representation; its schema, version, and both
document rows were unchanged.

Git baseline before the uncommitted Task 04/05 changes:

```text
7067c32 Task04 checkpoint: before quality assessment engine
```

A pre-Task-05 checkpoint is retained outside the repository at:

```text
C:\Users\Administrator\AppData\Local\Temp\opencode\ess_task05_checkpoint_20261118_055659
```

No commit was created.

## 11.5 Verification results

All suites were run with the system Python 3.12 installation. The final results
were:

| Check | Result |
| :--- | :--- |
| `python src/test_registry.py` | **50 / 50 passed** |
| `python src/test_pdf_store.py` | **23 / 23 passed** |
| `python src/test_integration.py` | **63 / 63 passed** |
| `python src/test_extractor.py` | **64 / 64 passed** |
| `python src/test_extraction_ui.py` | **29 / 29 passed** |
| `python src/test_quality.py` | **79 / 79 passed** |
| `python src/test_quality_ui.py` | **38 / 38 passed** |
| `python src/test_screens.py` | **6 / 6 screens rendered, 0 exceptions** |
| `python src/test_harmonizer.py` | **16 / 16 passed** |
| `python -m py_compile app.py src\\harmonizer.py src\\test_harmonizer.py` | Passed |
| Isolated real-data AppTest workflow | **27 / 27 checks passed** |
| Real CPI extraction file hashes before/after harmonization | Unchanged |
| SQLite `PRAGMA integrity_check` on `data/ess_registry.db` | `ok` (2 document rows) |

The harmonizer test suite covers valid column/category mappings, unmapped
values, missing and invalid configurations, duplicate target columns, ambiguous
column/value/profile mappings, period normalization and unmatched periods,
configured unit conversion, original-value preservation, mapping-version
tracking, multiple tables, repeated runs replacing stale output, missing
extraction outputs, separate CPI/AgSS processing, report generation, shipped
configuration validation, and the real March EFY2017 CPI extraction.

The isolated real-data AppTest copied the real CPI extraction into a temporary
processed root and used a temporary registry. It selected the document, reviewed
the shipped CPI configuration, ran harmonization from the UI, verified the
report and four matched/skipped counts, checked downloads and tabs, confirmed
Dashboard progress, confirmed Approval mapping/unmatched summaries, and
confirmed the Approval button remained disabled. It also rendered all other
screens without exceptions.

## 11.6 Real CPI harmonization result

The March EFY2017 CPI extraction (`CPI_3c38829f163b`) was harmonized read-only
with `config/harmonization/CPI.json` mapping version `1.0.0`:

| Indicator | Result |
| :--- | :--- |
| Overall status | **Harmonized with Review Items** |
| Tables in extraction | 16 |
| Tables matched / harmonized | **4 / 4** |
| Tables skipped | **12** |
| Data rows processed | 51 |
| Target cells | 152 |
| Mapped cells | 114 |
| Unmatched cells | 38 |
| Missing source cells | 0 |
| Non-numeric cells | 0 |
| Review cells / rows | 38 / 38 |
| Values changed by standardization | 15 |
| Mapping-log rows | 164 |
| Linked quality status | Needs Review |

Matched profiles:

| Table | Page | Profile | Rows | Mapped | Unmatched |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 5 | 4 | `cpi_item_inflation` | 12 | 43 | 5 |
| 7 | 5 | `cpi_month_to_month` | 13 | 15 | 11 |
| 10 | 7 | `cpi_12m_overall` | 13 | 28 | 11 |
| 12 | 8 | `cpi_12m_food_nonfood` | 13 | 28 | 11 |

The 38 unmatched cells are intentional and documented:

- **5 malformed/truncated CPI item labels** in Table 5
  (`Major Food and Non-Alcoholic Bever- ge components`, `read and Cereals`,
  `Housing, Water, Electricity, Gas and Other uels`, `estaurants and Hotels`,
  and `urnishings, Household Equipment and outine Maintenance of the House`).
  They were not repaired by guessing.
- **11 month-only periods in each of Tables 7, 10, and 12** remain blank and
  are flagged `period_year_not_explicit`. No year was inferred from row order,
  headings, or neighbouring rows.

The 12 skipped tables are prose blocks, page headers, false tables, or tables
whose headers do not match a configured profile. They remain unchanged in the
extraction output and are listed in `harmonization_report.json` and
`harmonization_summary.txt`. Table 12's leading title row is preserved and
reported as a review warning rather than treated as data.

All four harmonized CSVs contain `original::<column>` source columns,
standardized target columns, mapping-version fields, and review status. The
mapping log records mapping rules and version `1.0.0` for every row. All
extraction files were hashed before and after the run and were unchanged.

## 11.7 Known limitations of TASK 05

1. **CPI profiles are verified only for the March EFY2017 extraction.** The
   November EFY2017 extraction has different hyphenated headers and table
   positions; it is not configured here and will produce skipped tables rather
   than guessed matches.
2. **AgSS is template-only.** No real AgSS extraction output or documented AgSS
   mapping exists, so `AgSS.json` has no profiles and every AgSS table remains
   unmatched.
3. **Month-only periods stay unmatched.** This is intentional under the
   no-year-guessing rule. A documented period-sequence rule would be required
   before those rows can be normalized.
4. **Truncated CPI item labels stay unmatched.** The extractor output is
   preserved exactly; OCR/truncation repair is not performed.
5. **No CPI–AgSS classification bridge.** The datasets remain separate and are
   not joined or equated.
6. **No calendar conversion.** Period standardization is limited to explicit
   configured labels; the Ethiopian/Gregorian relationship is not converted.
7. **Unit conversion is factor-only.** Only multiplication by a configured
   finite factor is supported; no offsets or implicit assumptions.
8. **No official ESS classification or validation.** Mapping values are project
   configurations, not agreed ESS standards. Extracted and harmonized values
   have not been compared with official ESS tables.
9. **No region harmonization.** No region mapping is configured or inferred.
10. **Absolute output paths.** Harmonization reports store local absolute paths
    and are not a portable export.
11. **Extractor artefacts remain visible.** Prose blocks and false tables are
    reported as skipped rather than silently deleted.
12. **The March CPI quality report was generated because it was missing before
    the workflow test.** It is a Task 04 output and does not prove semantic
    correctness of the extracted numbers.
13. **Validation and fusion are not implemented.** Approval remains locked.

**Task 05 stops here.** No validation, fusion, export, or approval work was
started.

---

# TASK 06 - VALIDATION AND GOVERNED FUSION

## 12. What Task 06 adds

Task 06 replaces the Approval placeholder and the Results demonstration table
with a configuration-driven validation and fusion path:

- `src/validator.py` validates a proposed fusion before any output is written.
- `src/fusion.py` executes only a validated configuration and publishes the
  required outputs atomically.
- `config/fusion/README.md` documents the explicit configuration format.
- Approval selects a configuration, validates it read-only, displays its
  prerequisites and checks, and unlocks authorization only after validation
  passes and a reviewer confirms the review and statistical justification.
- Results lists only real saved fusion reports from `data/fused/`, with preview,
  lineage, validation details and downloads.

No real fusion configuration is shipped. The default installation has no
validated or authorized fusion, so the Results screen honestly shows an empty
state and the Approval screen keeps authorization unavailable.

## 12.1 Validation design

Validation is read-only. It resolves registered documents and their saved
extraction, quality and harmonization evidence, then checks:

- the extraction output exists and completed;
- the saved quality report exists and is not Poor or Not Assessable
  (Needs Review is a warning);
- the harmonization report exists, completed, and contains the selected table;
- the selected harmonized CSV exists and is readable;
- required columns are present, duplicate headers are rejected, exact-column
  rules are enforced when requested, and declared column types are checked;
- provenance columns match the registered document, dataset, table profile and
  mapping version;
- reporting-period keys are present when declared;
- join keys are explicit and present on both sides;
- source key types are compatible and calendars match when required;
- expected cardinality matches the actual key multiplicities;
- unmatched records are rejected unless `compatibility.allow_unmatched` is
  explicitly true;
- row multiplication and `max_output_rows` overruns are rejected;
- append sources have compatible inferred types, units and calendars;
- referential checks declared in the configuration pass;
- CPI and AgSS are rejected unless a documented cross-dataset bridge is
  declared.

The result is a JSON-serializable report with status `Valid`,
`Valid with Warnings` or `Invalid`, structured checks, source summaries,
prerequisite results, relationship/cardinality summaries and errors/warnings.

## 12.2 Fusion safety and outputs

The fusion engine never infers join keys from matching column names. A join
requires exactly two sources and an explicit `join_keys` list. An append
requires at least two sources with matching declared output columns and
compatible types/units.

Safety rules:

- many-to-many is rejected by default; an explicit opt-in still requires a
  justification and is still rejected if row multiplication would occur;
- unmatched rows are rejected by default and only become warnings after an
  explicit configuration decision;
- a rejected or failed fusion writes no dataset;
- only a validated, authorized fusion can write under `data/fused/`;
- source files are never modified.

A successful fusion publishes exactly:

```text
data/fused/{fusion_id}/
    fused_dataset.csv
    fusion_report.json
    validation_report.json
    source_lineage.csv
    fusion_summary.txt
```

`source_lineage.csv` records every contributing source row, including unmatched
left/right markers. The fusion report records source hashes, configuration hash,
output hash, repeatable-input information, validation summary and absolute
output paths. Publication is atomic: a temporary directory is built first and
then moved into place after the previous output, if any, is moved aside.

## 12.3 Approval and Results screens

Approval now provides:

- a configuration selector for files in `config/fusion/`;
- explicit invalid-configuration reporting;
- source prerequisite status for extraction, quality, harmonization and table
  existence;
- schema, join-key, cardinality, unmatched-record and provenance summaries;
- all validation checks in an expandable table;
- CPI–AgSS compatibility/bridge messaging;
- reviewer checkboxes for the validation review and statistical justification;
- an `Authorize Fusion` button that stays disabled unless validation passes and
  both confirmations are checked.

Results now provides:

- only saved reports discovered under `data/fused/`;
- fusion status, operation, versions, row counts, hashes and source details;
- a preview read directly from the saved `fused_dataset.csv`;
- source lineage read from the saved `source_lineage.csv`;
- validation errors, warnings and checks read from
  `validation_report.json`;
- download buttons for the actual saved files;
- an honest empty state when no fused dataset exists.

The old demonstration table and all fabricated result values were removed.
There is no fallback output if no compatible real sources exist.

## 12.4 Files changed / added for TASK 06

| File | State |
| :--- | :--- |
| `src/validator.py` | **Added:** fusion-config validation, source resolution, prerequisite, schema, record, key, cardinality, provenance and compatibility checks |
| `src/fusion.py` | **Added:** configuration discovery, safe join/append execution, lineage, deterministic hashes, atomic output publishing and saved-report loaders |
| `src/test_validator.py` | **Added:** 33 synthetic validator tests |
| `src/test_fusion.py` | **Added:** 19 synthetic fusion tests |
| `src/test_fusion_ui.py` | **Added:** 29 isolated AppTest checks for Approval → Results |
| `src/fusion_test_fixtures.py` | **Added:** clearly labelled synthetic fixture builder shared by the Task 06 tests |
| `config/fusion/README.md` | **Added:** explicit fusion configuration format and rejection rules; no active JSON configuration is shipped |
| `app.py` | Modified: validator/fusion imports, Dashboard stage/pipeline/status updates, full Approval validation/authorization flow, real-only Results screen |
| `PROJECT_STATUS.md` | Updated for TASK 06 (this section) |

No original PDF, extraction output, quality report or harmonized source file
was changed by Task 06. No real fusion configuration was created. No
`data/fused/` dataset exists.

Git baseline remains the same uncommitted baseline:

```text
7067c32 Task04 checkpoint: before quality assessment engine
```

A pre-Task-06 checkpoint is retained outside the repository at:

```text
C:\Users\Administrator\AppData\Local\Temp\ess_task06_checkpoint_20261118_152528
```

No commit was created.

## 12.5 Verification results

All suites were run with the system Python 3.12 installation and
`PYTHONIOENCODING=utf-8`. The final results were:

| Check | Result |
| :--- | :--- |
| `python src/test_registry.py` | **50 / 50 passed** |
| `python src/test_pdf_store.py` | **23 / 23 passed** |
| `python src/test_extractor.py` | **64 / 64 passed** |
| `python src/test_extraction_ui.py` | **29 / 29 passed** |
| `python src/test_quality.py` | **79 / 79 passed** |
| `python src/test_quality_ui.py` | **38 / 38 passed** |
| `python src/test_integration.py` | **63 / 63 passed** |
| `python src/test_harmonizer.py` | **16 / 16 passed** |
| `python src/test_validator.py` | **33 / 33 passed** |
| `python src/test_fusion.py` | **19 / 19 passed** |
| `python src/test_fusion_ui.py` | **29 / 29 passed** |
| `python src/test_screens.py` | **6 / 6 screens rendered, 0 exceptions** |
| `python -m py_compile app.py src\validator.py src\fusion.py src\test_validator.py src\test_fusion.py src\test_fusion_ui.py src\fusion_test_fixtures.py` | Passed |
| Real-data tree against pre-Task-06 checkpoint | **54 files, 0 added, 0 removed, 0 changed** |
| Default fusion configuration discovery | **0 active JSON configurations** (README only) |
| Default saved fusion reports | **0** |
| `data/fused/` | **No output directories** |

The Task 06 suites cover:

- valid one-to-one schemas and relationships;
- missing/duplicate/unexpected columns and invalid numeric values;
- missing periods, duplicate data rows and inconsistent categories;
- missing or inferred join keys, one-to-one duplicate keys, one-to-many and
  many-to-one joins;
- many-to-many rejection, explicit override behavior and row multiplication;
- unmatched-record rejection and reviewed warning behavior;
- key-type, calendar, unit, provenance and prerequisite failures;
- append compatibility, append unit mismatch and referential checks;
- CPI–AgSS rejection without a bridge;
- successful join and append output, left/right/outer joins, atomic no-output
  rejection, repeatable hashes, lineage, report loading and listing;
- an isolated AppTest Approval → Results flow that verifies the button stays
  locked before reviewer confirmations, unlocks after both confirmations,
  writes exactly the five required files, and previews the saved values.

The existing test suites can rewrite their own temporary roots. During the
final run, the registry test and the real-CPI quality test touched
`data/ess_registry.db` and the real CPI quality-report timestamps. The three
affected files were restored byte-for-byte from the pre-Task-06 checkpoint
afterward. The final data-tree comparison above is against the restored
checkpoint and shows no remaining differences. Those files were already
uncommitted Task 04/05 work relative to Git HEAD.

## 12.6 Real-data status and the decision not to fuse

No real fusion was run, and no real fused dataset is claimed.

The blockers are concrete:

1. **AgSS has no verified extraction and no documented AgSS mapping.** The
   shipped AgSS harmonization configuration is template-only.
2. **The March EFY2017 CPI tables 7, 10 and 12 contain month-only rows with
   blank `period_label`/`calendar` keys.** A real period-key join therefore
   fails missing-key/unmatched checks, and the project rule forbids guessing a
   year from row order.
3. **No documented CPI–AgSS classification/unit/geography/period bridge
   exists.** The validator rejects a cross-dataset configuration unless a
   bridge is declared, and a declaration alone is only a warning requiring
   economist review, not proof of equivalence.

The correct default behavior is therefore to keep authorization unavailable and
show no Results output. Synthetic fixtures prove the mechanics of validation
and fusion, not a statistical relationship in the real ESS data.

## 12.7 Known limitations of TASK 06

1. **Synthetic-only functional proof.** Validation and fusion were exercised
   with synthetic fixtures; no real fused dataset exists.
2. **Bridge declaration is not proof.** The validator can require a documented
   bridge identifier/version, but it cannot prove classification, unit,
   geography or period equivalence. That remains a human review obligation.
3. **No calendar conversion.** Calendar labels are compared; no automatic
   Ethiopian/Gregorian conversion is performed.
4. **No statistical correctness check.** Structural validation does not prove
   that a fused value is the right official ESS figure.
5. **Output paths are absolute.** Fused reports store local absolute paths and
   are not a portable sharing format.
6. **Configuration format may evolve.** The shipped README documents version
   `1.0`; compatibility with future configuration versions is not guaranteed.
7. **Only one selected configuration is authorized at a time.** The Approval
   screen validates the selected configuration; it does not batch-run or
   schedule many configurations.
8. **No export/BI layer.** Results provides CSV and report downloads, not a
   Power BI model or an official publication export.
9. **No real fusion configuration is shipped.** Users must supply, review and
   validate their own documented configuration.
10. **Controller test side effects were restored.** No real source data was
    left changed.

## 12.8 Recommended next task

The next step should be **real-data readiness, not more invented mappings**:

1. Complete and verify AgSS extraction and a documented AgSS harmonization
   mapping.
2. Document a reviewed classification/unit/geography/period bridge for any
   intended CPI–AgSS fusion, or explicitly decide to keep the datasets
   separate.
3. Document a reviewed period-sequence rule for the March CPI month-only rows,
   without guessing years.
4. Add the first real fusion configuration, run validation read-only, and
   inspect the report before authorizing any output.
5. Only after those reviews should a real `data/fused/{fusion_id}/` dataset be
   produced.

**Task 06 stops here.** No later-stage real fusion, bridge invention, export or
commit was performed.
