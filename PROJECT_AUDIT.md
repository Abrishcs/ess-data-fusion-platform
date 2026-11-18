# PROJECT AUDIT: ESS AUTOMATED DATA FUSION PLATFORM

**Audit Date:** 2026-11-16  
**Auditor:** Senior Software Architect & Data Engineering Reviewer  
**Target Codebase:** `ess_data_fusion` prototype (`app.py`, 2,081 lines, ~78.7 KB)  
**Execution Mode:** Strictly Read-Only Inspection  

---

## 1. Executive Summary & Existing Architecture

The current application is a single-file Streamlit prototype (`app.py`) designed as a foundation for acquiring, cataloging, harmonizing, validating, and fusing official Ethiopian Statistical Service (ESS) survey and census data.

### Architectural Pattern
- **Presentation Layer:** Custom styled Streamlit UI incorporating CSS design variables (`:root { --navy:#1B365D; --green:#1E7E34; ... }`), responsive HTML KPI cards, progress steppers, and badge indicators.
- **State Management:** In-memory session state (`st.session_state`) holding documents, rule files, audit logs, flash alerts, and catalogue state.
- **Storage Layer:** Completely ephemeral. Binary PDF data is stored in memory as Python byte strings (`doc["data"]`). There is no local filesystem cache, database (DuckDB/SQLite), or persistent disk store.
- **Processing Engine:** Generic document registry with SHA-256 hash calculation, duplicate detection, and size accounting. Extraction, harmonization, and fusion modules are completely unbuilt placeholders.

```
+-----------------------------------------------------------------------------------+
|                           STREAMLIT PRESENTATION LAYER                            |
|  [ Dashboard ]  [ Documents ]  [ Extraction ]  [ Harmonization ]  [ Approval ]  [ Results ] |
+----------------------------------------+------------------------------------------+
                                         |
                                         v
+-----------------------------------------------------------------------------------+
|                        APPLICATION LOGIC & SESSION STATE                          |
|  - init_state()                       - add_to_registry()                         |
|  - SURVEYS registry (AgSS, CPI)        - validate_pdf()                            |
|  - activity_log & flash alerts        - manifest_frame()                          |
+-------------------+-----------------------------------+---------------------------+
                    |                                   |
                    v                                   v
+---------------------------------------+   +---------------------------------------+
|      DATA ACQUISITION METHOD A        |   |      DATA ACQUISITION METHOD B        |
|  - Manual PDF upload                  |   |  - ESS Catalogue Check & Retrieve     |
|  - Multi-file staging preview         |   |  - URL verification (HTTPS/hosts)     |
|  - Period tagging (Year, Sub-period)  |   |  - Pending status (URL & hosts empty) |
+---------------------------------------+   +---------------------------------------+
                    |                                   |
                    +-----------------+-----------------+
                                      |
                                      v
+-----------------------------------------------------------------------------------+
|                             EPHEMERAL STORAGE LAYER                               |
|  st.session_state.documents[dataset] = [ {"name", "data": bytes, "checksum", ...} ] |
|  st.session_state.rule_files = [ {"rule_name", "items", "checksum", ...} ]         |
|  * NO PERSISTENCE: Data is lost on browser refresh or process restart *           |
+-----------------------------------------------------------------------------------+
```

---

## 2. Existing Folder Structure

The active project workspace at `C:\Users\Administrator\Documents\Main Folder\ESS\New folder` contains:

```
New folder/
├── .streamlit/
│   └── config.toml               # Streamlit light theme styling configuration
├── .venv/                        # Python 3.12 virtual environment (isolated)
├── __pycache__/
│   └── app.cpython-312.pyc       # Compiled bytecode
├── app.py                        # Main monolithic Streamlit application (78,668 bytes, 2,081 lines)
└── requirements.txt              # Dependency specification file (72 bytes)
```

*Note: In the parent directory (`C:\Users\Administrator\Documents\Main Folder\ESS`), sample real-world ESS reports exist (`2013-MEHER-REPORT.FINAL_.pdf`, `The 2014 EC Meher Season Report on Area and Production of Major Crops_Final.pdf`), providing authentic test vectors for upcoming extraction development.*

---

## 3. Six-Screen Workflow Analysis

The application defines six screens in `NAV_ITEMS` (`app.py:95-102`), rendered dynamically via `PAGE_FUNCTIONS[page]()` (`app.py:2071-2079`):

| Screen | Function Name | Line Range | Status | Description |
| :--- | :--- | :--- | :--- | :--- |
| **1. 📊 Dashboard** | `page_dashboard()` | `app.py:1580-1701` | **IMPLEMENTED** | Executive summary: survey counts, storage meter, pipeline progress stepper, composition breakdown, module statuses, recent activity feed, platform capability matrix. |
| **2. 📁 Documents** | `page_documents()` | `app.py:1539-1576` | **IMPLEMENTED** | Acquisition hub: Method A / Method B selector, PDF uploaders, period tagging, document registry table, SHA-256 viewer, removal, period editor, CSV manifest export, clear all, full activity log. |
| **3. 🔍 Extraction** | `page_extraction()` | `app.py:1705-1768` | **PARTIALLY IMPLEMENTED** *(UI only)* | UI skeleton for source PDF selection, PDF page preview, extracted table preview, extraction status table, and page references. No underlying extraction logic or PDF parsing. |
| **4. 🔀 Harmonization** | `page_harmonization()` | `app.py:1853-1903` | **PARTIALLY IMPLEMENTED** | Contains 6 placeholder cards for mapping tasks; contains an **IMPLEMENTED** reporting calendar viewer (`render_calendars`) and rule/schema JSON file manager (`render_rule_files`). |
| **5. ✅ Approval** | `page_approval()` | `app.py:1907-1977` | **PARTIALLY IMPLEMENTED** | Displays dynamic source document metrics, dynamic validation checklist (partially hooked up), provenance table. The "Authorize Fusion" button is intentionally locked (`disabled=True`). |
| **6. 📤 Results** | `page_results()` | `app.py:1981-2052` | **PARTIALLY IMPLEMENTED** | Export screen with disabled placeholders for Fused Dataset, Data Dictionary, Validation Report, CSV Export. Contains functional session log download and manifest export, plus a hardcoded demonstration layout. |

---

## 4. Assessment of Required Data Acquisition Methods

The project specification mandates two distinct data acquisition pathways that must feed into a unified downstream pipeline.

```
                      +-----------------------------+
                      |   Method A: Manual Upload   |
                      |   - Drag & drop PDFs        |
                      |   - Manual period tagging   |
                      +--------------+--------------+
                                     |
                                     | (bytes, metadata)
                                     v
                      +-----------------------------+
                      |      add_to_registry()      | <--- UNIFIED INGESTION POINT
                      |  1. validate_pdf()          |      (app.py:682)
                      |  2. SHA-256 checksum        |
                      |  3. Cross-survey deduplication
                      |  4. Name collision check    |
                      |  5. Quota & limit checks    |
                      +--------------+--------------+
                                     ^
                                     | (bytes, metadata)
                                     |
                      +--------------+--------------+
                      |  Method B: Automated ESS    |
                      |  - Catalogue query          |
                      |  - Period matching          |
                      |  - http_get() download      |
                      +-----------------------------+
```

### Method A: Manual PDF Upload
- **Status:** **IMPLEMENTED**
- **Existing Implementation:**
  - Files are staged in memory via `st.file_uploader` in `render_uploader()` (`app.py:1162`).
  - Staged files are pre-screened in a temporary table via `staged_frame()` (`app.py:1014`) showing size, preliminary validation status, and duplicate warnings before saving.
  - User can optionally tag files with year and sub-period via `render_period_tag_inputs()` (`app.py:1128`).
  - Replacement protection: If a file with the same name exists, overwrite is blocked unless "Allow replacing" is checked (`app.py:703-720`).
  - Execution occurs via `process_uploads()` (`app.py:749`) calling `add_to_registry()`.

### Method B: Automated ESS Website Retrieval
- **Status:** **PARTIALLY IMPLEMENTED** (Awaiting real URL & catalogue endpoint)
- **Existing Implementation:**
  - Architecture and UI are fully designed in `render_option_b()` (`app.py:1239`) and `fetch_catalogue()` (`app.py:564`).
  - Period calculation logic in `expected_periods()` (`app.py:388`) calculates expected reporting windows across past 1–5 years.
  - Security gates are in place: `is_safe_url()` and `host_allowed()` (`app.py:505-515`) enforce HTTPS and check against `ALLOWED_HOSTS`.
  - Batch downloader with progress indicator in `retrieve_reports()` (`app.py:775`) downloads PDFs via `http_get()` and routes them into `add_to_registry()`.
  - **Why it is incomplete:** `ESS_CATALOGUE_URL = ""` and `ALLOWED_HOSTS = ()` (`app.py:37-38`). The app sits in a safe `"PENDING"` state. The retrieval button is disabled until a live ESS report catalogue endpoint is configured or real web-scraping logic is introduced.

---

## 5. Detailed Codebase Audit Matrix

| Feature / Capability | Status | Filename & Identifier | Audit Findings & Technical Evidence |
| :--- | :--- | :--- | :--- |
| **Theme & UI Layout** | IMPLEMENTED | `app.py:160-224` (`CSS`) | Full custom CSS, responsive navigation bar, KPI widgets, and custom dropzone styles. Configured in `.streamlit/config.toml`. |
| **Session State Architecture** | IMPLEMENTED | `app.py:470-494` (`init_state`) | Initializes `documents`, `rule_files`, `activity_log`, `flash`, `ui_version`, `reg_version`, `catalogue`, `acq_method`. |
| **Survey Registry Model** | IMPLEMENTED | `app.py:60-91` (`SURVEYS`) | Configures `AgSS` (seasonal: Meher/Belg, max 20) and `CPI` (monthly: 12 periods, max 60). Calendars marked unverified (`verified: False`). |
| **Calendar Period Engine** | IMPLEMENTED | `app.py:330-409` (`normalize_sub`, `expected_periods`) | Validates periods, formats year/period labels, and computes expected survey cycles. |
| **PDF Format Validation** | IMPLEMENTED | `app.py:618-626` (`validate_pdf`) | Validates non-empty file, size <= 25 MB (`MAX_FILE_MB`), and verifies `b"%PDF"` magic byte header in the first 1024 bytes. |
| **SHA-256 Provenance & Dedup** | IMPLEMENTED | `app.py:645-734` (`make_doc`, `add_to_registry`) | Calculates 64-character SHA-256 hash. Performs cross-dataset deduplication and prevents silent overwriting. |
| **In-Memory Quota Management** | IMPLEMENTED | `app.py:664-680` (`size_ok`, `reject_size`) | Tracks total document storage and blocks ingest if exceeding 500 MB (`MAX_TOTAL_MB`) or survey `max_files`. |
| **Document Tag Editor & Removal** | IMPLEMENTED | `app.py:799-830` (`remove_selected`, `apply_period_edit`) | Allows modifying year/period metadata and removing documents from registry with reactive cache-busting. |
| **Manifest Export** | IMPLEMENTED | `app.py:1062-1114` (`manifest_frame`), `1518-1537` | Generates a CSV manifest containing filename, year, period, SHA-256, source, and size. Formula injection mitigated via `csv_safe_value()`. |
| **Rule & Schema Registry** | IMPLEMENTED | `app.py:848-947` (`validate_rule_file`, `add_rule_file`) | Accepts JSON rule/schema files, checks top-level envelope (`name`, `version`, `items`), checks duplicates, computes SHA-256. |
| **ESS HTTP Downloader** | IMPLEMENTED | `app.py:517-534` (`http_get`) | Secure HTTPS client with timeout (`DOWNLOAD_TIMEOUT_SEC`), redirect host verification, and size limits. |
| **ESS Catalogue Parser** | IMPLEMENTED | `app.py:535-602` (`clean_entry`, `fetch_catalogue`) | JSON catalogue parser verifying dataset, year, period, and HTTPS URL. |
| **PDF Quality Assessment** | PARTIALLY IMPLEMENTED *(Stub)* | `app.py:629-631` (`assess_pdf`) | Hardcoded stub returning `"Not assessed"`. No digital vs. scanned OCR assessment. |
| **PDF Table Extraction** | NOT IMPLEMENTED | `app.py:1705-1768` (`page_extraction`) | UI placeholder. No parsing library (`pdfplumber`) is called. No text or table extraction code exists. |
| **PDF Page Visual Preview** | NOT IMPLEMENTED | `app.py:1756-1759` (`ext_prev`) | Empty placeholder card. No PDF-to-image renderer (`pdf2image`, `pypdfium2`, or PyMuPDF). |
| **Harmonization Pipeline** | NOT IMPLEMENTED | `app.py:1853-1875` (`HARMONIZATION_ITEMS`) | 6 placeholder cards (Variable mapping, Geography, Periods, Units, Keys, Compatibility). No transformation code. |
| **Validation Rules Engine** | NOT IMPLEMENTED | `app.py:1928-1941` (`app_check`) | Checklist UI displays hardcoded "Not run" for quality, extraction, compatibility, and mapping. |
| **Fusion Engine (DuckDB/Pandas)**| NOT IMPLEMENTED | `app.py:1967-1976`, `1981-2052` | "Authorize Fusion" is hardcoded disabled. Results screen displays hardcoded 2-row synthetic demonstration DataFrame. |
| **Persistent Database / Storage**| NOT IMPLEMENTED | Global (`app.py`) | All data resides in `st.session_state`. No database, Parquet storage, or SQLite/DuckDB disk file. |

---

## 6. Inventory of Reusable Functions

The existing `app.py` has high modular quality in its utility layer. These functions should be preserved and re-used:

1. **Security & Validation:**
   - `validate_pdf(data)` (`app.py:618`): Fast, lightweight magic-byte and size check.
   - `is_safe_url(url)` & `host_allowed(url)` (`app.py:505-515`): Domain allowlisting and HTTPS enforcement.
   - `csv_safe_value(value)` (`app.py:1055`): Neutralizes CSV formula injection exploits.
2. **Metadata & Registry Management:**
   - `make_doc(dataset, name, data, meta)` (`app.py:645`): Standardized document entity dictionary with SHA-256.
   - `add_to_registry(...)` (`app.py:682`): Unified gateway for both manual and automated ingestion with deduplication.
   - `normalize_sub(dataset, sub)` (`app.py:359`): Validates sub-periods against defined calendar configurations.
   - `expected_periods(datasets, latest_year, n_years)` (`app.py:388`): Calculates temporal coverage requirements.
   - `manifest_frame()` (`app.py:1062`): Provenance manifest DataFrame builder.
3. **UI Presentational Helpers:**
   - `kpi_card(...)`, `badge(...)`, `stepper_html(...)`, `activity_html(...)`, `page_header(...)` (`app.py:230-316`): Consistent UI styling components.
   - `log_event(action, detail, level)` & `flash(level, message)` (`app.py:422-447`): Event logging and non-blocking toast/flash notifications.

---

## 7. Dependencies & Environment Analysis

### `requirements.txt` Inspection:
```text
streamlit>=1.30
pandas>=2.0
pdfplumber>=0.11
openpyxl>=3.1
plotly>=5.18
```

### Environment Status:
- **Active Python:** 3.12.10 (`C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe`)
- **Virtual Environment:** `.venv` is created and active at `.\.venv\Scripts\python.exe`.
- **Package Status in Active Environment:**
  - `pandas`: `3.0.6` (Installed)
  - `streamlit`: `1.65.0` (Installed)
  - `pdfplumber`: `0.11.10` (Installed)
  - `duckdb`: **`MISSING`** *(Must be installed before analytical fusion development begins)*
  - `openpyxl`: Installed
  - `plotly`: Installed

---

## 8. Architectural Weaknesses and Latent Bugs

1. **Severe Memory Consumption Risk (Out of Memory):**
   - Uploaded PDF binary blobs are stored directly inside `st.session_state.documents[dataset][i]["data"]`.
   - With `MAX_TOTAL_MB = 500`, holding 500 MB of binary data inside Streamlit session state consumes high memory per user session and can cause browser or server crashes.
   - *Recommendation:* Save uploaded and retrieved PDFs to a dedicated local directory (e.g., `data/raw/{dataset}/`) and store only the file path, metadata, and SHA-256 in session state or database.
2. **Zero Session Persistence:**
   - Refreshing the browser tab or restarting the server immediately destroys all registered documents, rule files, and logs.
   - *Recommendation:* Introduce DuckDB or SQLite for metadata and tabular storage, backed by a persistent file (e.g., `data/ess_fusion.duckdb`).
3. **Monolithic Code Smells (2,081 lines in a single file):**
   - Mixing custom CSS strings, HTTP networking, UI components, state callbacks, and screen layout in one file will make adding real PDF extraction and harmonization code error-prone and untestable.
4. **Formula Injection Vulnerability in Session Log Export:**
   - While `manifest_frame()` applies `csv_safe_value()` to prevent spreadsheet formula execution, `page_results()` exports `st.session_state.activity_log` directly to CSV (`app.py:2008`) without sanitization. An uploaded file named `=cmd|' /C calc'!A0.pdf` would be logged and exported unsanitized.
5. **Catalogue Retrieval Disconnected from Actual ESS Website:**
   - Method B assumes a static JSON catalogue file (`ESS_CATALOGUE_URL`). The actual ESS website (`statsethiopia.gov.et`) publishes reports as WordPress/Drupal download pages. If no direct JSON API exists, a web scraper/crawler module will be needed.

---

## 9. Exact Stopping Point of Current Development

Development stopped at **Stage 1 (Platform Foundation)**:
- **Completed:** Document acquisition UI for Method A and Method B, file validation, SHA-256 hashing, duplicate checks, session-based document registry, rule file envelope validation, and manifest generation.
- **Starting Point for Next Phase:** **Screen 3 (Extraction)** has not been started. `app.py` has no import of `pdfplumber`, no table extraction logic, and no persistence layer.

---

## 10. Recommended Implementation Sequence

To advance the platform from Stage 1 (Foundation) to Stage 2 (Extraction & Ingestion), the following sequential order is recommended:

```
[Step 1: Environment & Persistence Foundation]
  ├── Install DuckDB into .venv
  └── Create local directory structure: data/raw/, data/extracted/, data/processed/
  
[Step 2: Disk-backed Document Ingestion]
  ├── Refactor add_to_registry() to write PDF bytes to data/raw/{dataset}/{hash}.pdf
  └── Store metadata in DuckDB table 'documents' instead of pure RAM

[Step 3: PDF Quality & Type Assessment]
  ├── Implement assess_pdf() using pdfplumber/pypdf to detect:
  │     - Text-based digital PDF (extractable text layer)
  │     - Scanned image PDF (requires OCR)
  │     - Page count and dimensions

[Step 4: PDF Table Extraction Engine (Screen 3)]
  ├── Implement extract_tables_from_pdf(filepath, page_range, settings) using pdfplumber
  ├── Connect Screen 3 dropdowns to select registered documents
  ├── Display extracted tables in st.dataframe with confidence scores
  └── Store extracted tabular data in DuckDB / Parquet

[Step 5: ESS Automated Web Scraper (Method B Live Support)]
  └── Implement a scraper or direct downloader for statsethiopia.gov.et reports

[Step 6: Harmonization & Fusion Engine (Screens 4, 5, 6)]
  ├── Build schema alignment and geographic crosswalk mappings
  ├── Build validation rules engine with economist approval gate
  └── Generate fused analytical dataset and Power BI CSV export
```

---

## 11. First Coding Task for Claude

### Priority Task: **Install DuckDB & Build Disk-Backed PDF Storage + Extraction Engine Foundation**

Before modifying UI or extraction code, Claude should execute this specific first task:
1. **Install DuckDB:** Run `pip install duckdb` in the `.venv` environment.
2. **Implement Storage Utility (`src/storage.py` or modular helper):**
   - Create local directory `data/raw/` to persist incoming PDF binaries by hash.
   - Offload PDF byte storage from `st.session_state` to disk so memory remains small and files survive page refreshes.
3. **Implement Real PDF Inspection & Extraction Helper (`src/extractor.py`):**
   - Import `pdfplumber`.
   - Replace the placeholder `assess_pdf()` in `app.py` with real detection of digital vs. scanned pages.
   - Implement basic table extraction on sample reports (e.g. `2013-MEHER-REPORT.FINAL_.pdf`).

