# PROJECT STATUS — ESS AUTOMATED DATA FUSION

**Status date:** 2026-11-18  
**Current task:** TASK 03 — PDF Text and Table Extraction  
**Task status:** **COMPLETE** (within the stated scope)  
**Application:** `app.py` — Streamlit, six screens, ESS branding and CSS preserved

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
10. **No quality assessment.** `assess_pdf()` still returns `"Not assessed"`.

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
