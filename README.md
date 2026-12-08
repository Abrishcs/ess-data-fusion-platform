# ESS Data Fusion Platform

A governed, provenance-tracked Streamlit application for collecting, extracting, quality-checking, harmonizing, validating, and fusing Ethiopian Statistical Service (**ESS**) public survey reports (**AgSS** — Agricultural Sample Survey, and **CPI** — Consumer Price Index).

> **Note:** Outputs produced by this prototype are project artefacts for analysis and demonstration, not official ESS statistics.

---

## Key Capabilities

1. **Document Acquisition & Registry (`src/ui/documents.py`, `src/registry.py`, `src/pdf_store.py`)**
   - **Option A:** Manual PDF upload with SHA-256 deduplication and SQLite provenance metadata (`data/ess_registry.db`).
   - **Option B:** Live report discovery and retrieval from `https://ess.gov.et` (`/price/` and `/agriculture/`) with **From/To year**, **CPI month range**, **AgSS season**, and **keyword** filters.
   - **Workflow Focus:** Switch globally between **All**, **Same-Survey (CPI or AgSS)**, and **Cross-Survey (AgSS + CPI)**.

2. **Extraction & Data Quality Assessment (`src/extractor.py`, `src/quality.py`, `src/ui/extraction.py`)**
   - Extracts text, tables, and page references from digital PDFs.
   - Runs structural, completeness, duplicate, and type-consistency checks and saves per-document quality reports.

3. **Configuration-Driven Harmonization (`src/harmonizer.py`, `src/ui/harmonization.py`)**
   - Maps source tables to standardized target columns using explicit JSON rules in `config/harmonization/`.
   - Preserves original values (`original::*`), flags unmatched/review items honestly without guessing, and records full mapping logs.

4. **Validation, Human Authorization & Two-Stage Fusion (`src/validator.py`, `src/fusion.py`, `src/ui/approval.py`)**
   - **Stage 1 (Same-Survey & Cross-Survey):** Create or select fusion configs (`config/fusion/`), validate prerequisites/schemas/bridges, record reviewer name & role sign-off, and authorize atomic output generation (`fused_dataset.csv`, `source_lineage.csv`, `validation_report.json`, `fusion_report.json`, `fusion_summary.txt`).
   - **CPI Time-Series Cleanup:** Automatic EFY year fill-down and overlapping-month deduplication for multi-month CPI appends.
   - **Stage 2 (Gold Layer):** Combine two already-fused datasets (`append` or `join`) with full provenance.

5. **Results, Export & Data Analysis (`src/ui/results.py`, `src/ui/dashboard.py`)**
   - **3-tab Results workspace:** Clean CSV preview & download, ESS-branded **Data Analysis & Charts** (regional crop share vs. CPI inflation and CPI trend charts), and **Audit & Provenance**.
   - **Dashboard:** Pipeline progress stepper (also in the sidebar) and downloadable **Activity Log (CSV)**.

---

## Quick Start (Windows PowerShell)

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Launch the Streamlit app
streamlit run app.py
```

---

## Running Tests

```powershell
# Compile check
python -m compileall -q app.py src/ui src/fusion.py

# Core validation and fusion tests
python -m unittest src/test_validator.py src/test_fusion.py
```

---

## Project Structure

```text
├── app.py                  # Streamlit entry point & sidebar stepper
├── requirements.txt        # Python dependencies
├── .streamlit/config.toml  # Official ESS brand theme (#2659AC, #099E42, #BB9271, #FFFFFF)
├── config/
│   ├── bridges/            # Documented cross-survey concordance bridges
│   ├── fusion/             # Fusion configuration JSON files
│   └── harmonization/      # Survey mapping rules & target schemas
├── data/
│   ├── ess_registry.db     # SQLite document registry (created/updated at runtime)
│   ├── raw/                # Stored source PDFs
│   ├── processed/          # Extracted, quality, and harmonized outputs
│   └── fused/              # Authorized fused datasets & provenance reports
└── src/
    ├── ui/                 # Modular Streamlit screens (dashboard, documents, extraction, harmonization, approval, results)
    ├── extractor.py        # PDF table & text extraction
    ├── quality.py          # Data quality assessment engine
    ├── harmonizer.py       # Configuration-driven harmonization engine
    ├── validator.py        # Pre-fusion validation engine
    └── fusion.py           # Stage 1 & Stage 2 fusion engine
```

