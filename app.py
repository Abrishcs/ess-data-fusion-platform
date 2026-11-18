import hashlib
import html as html_lib
import json
import os
import pathlib
import sys
import urllib.request
from datetime import datetime
from urllib.parse import urlparse

import pandas as pd
import streamlit as st

# ---------------------------------------------------------------------------
# Persistent storage helpers (src/pdf_store.py and src/registry.py).
# Add the project root's src/ directory to sys.path so the helpers are always
# importable regardless of where Streamlit is launched from.
# ---------------------------------------------------------------------------
_SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import pdf_store  # noqa: E402  (import after path manipulation)
import registry  # noqa: E402  (SQLite metadata registry)
import extractor  # noqa: E402  (PDF text/table extraction)
import quality  # noqa: E402  (Task 04: data quality assessment engine)
import harmonizer  # noqa: E402  (Task 05: configuration-driven harmonization)
import validator  # noqa: E402  (Task 06: validation engine)
import fusion  # noqa: E402  (Task 06: configuration-driven fusion engine)

# =====================================================================
# SETTINGS
# =====================================================================
MAX_FILE_MB = 25
MAX_TOTAL_MB = 500
MAX_RULE_FILE_MB = 2
MAX_LOG_ENTRIES = 300
DOWNLOAD_TIMEOUT_SEC = 30
APP_STAGE = "Stage 2 - validation and governed fusion"

# ---------------------------------------------------------------------
# ESS connection settings.
# Leave BOTH empty until the ESS website and its report catalogue have
# been verified. While empty, the app stays in "connection pending" state
# and never contacts any website.
#
# Expected catalogue format (a JSON list prepared from verified report
# pages; the app never guesses URLs):
# [
#   {"dataset": "AgSS", "year": 2024, "period": "Meher",
#    "title": "AgSS report", "url": "https://..."},
#   {"dataset": "CPI", "year": 2024, "period": 3,
#    "title": "CPI March", "url": "https://..."}
# ]
# "period" must match the reporting calendar of the dataset (see SURVEYS).
# ---------------------------------------------------------------------
ESS_CATALOGUE_URL = ""
ALLOWED_HOSTS = ()  # example after verification: ("example.gov.et",)

# ---------------------------------------------------------------------
# DATASET REGISTRY
# One entry per dataset. The document registry (upload, checksums,
# duplicates, limits, removal, manifest) is generic and reads this table.
#
# IMPORTANT: a registry entry is only the FIRST step for a new dataset.
# Each dataset will probably also need its own extraction, validation and
# harmonization rules, which are separate pieces of work (see "modules").
#
# Reporting calendar types:
#   "monthly"   -> numbered periods; "periods_per_year" (default 12)
#   "seasonal"  -> named periods listed in "labels"
#   "annual"    -> one period per year
#   "irregular" -> free-text period labels; expected periods are NOT computed
#
# The calendars below are working assumptions taken from the project
# discussion. They have NOT been verified against real ESS reports
# ("verified": False). Season names are labels only: no month ranges are
# configured, because none have been verified.
# ---------------------------------------------------------------------
SURVEYS = {
    "AgSS": {
        "full_name": "Agricultural Sample Survey",
        "short": "AgSS report",
        "max_files": 20,
        "calendar": {
            "type": "seasonal",
            "labels": ["Meher", "Belg"],
            "verified": False,
        },
        "modules": {
            "extraction": "Implemented",
            "quality": "Implemented",
            "validation": "Implemented",
            "harmonization": "Template only",
            "fusion": "Requires documented bridge",
        },
    },
    "CPI": {
        "full_name": "Consumer Price Index",
        "short": "CPI report",
        "max_files": 60,
        "calendar": {
            "type": "monthly",
            "periods_per_year": 12,
            "verified": False,
        },
        "modules": {
            "extraction": "Implemented",
            "quality": "Implemented",
            "validation": "Implemented",
            "harmonization": "Implemented",
            "fusion": "Requires configuration",
        },
    },
}

RULE_KINDS = ["Mapping rules", "Target schema"]

NAV_ITEMS = [
    "📊 Dashboard",
    "📁 Documents",
    "🔍 Extraction",
    "🔀 Harmonization",
    "✅ Approval",
    "📤 Results",
]

# Honest feature list shown on the Dashboard.
# implemented = code written and checked on synthetic data only
# awaiting    = code written but never run against a real ESS server
# placeholder = screen exists, no real function behind it
# planned     = not started
FEATURES = [
    ("Manual PDF upload with optional period tags", "implemented",
     "Files are saved only after you click an Add button."),
    ("Document registry", "implemented",
     "SHA-256, duplicate check, replace control, limits, removal, log."),
    ("Reporting-calendar configuration", "implemented",
     "Calendars are NOT yet verified against real ESS reports."),
    ("Registry manifest download", "implemented",
     "Metadata and hashes only. Keeps provenance only if you download it."),
    ("Rule and schema file registry", "implemented",
     "Provisional format. Checks structure only, not meaning."),
    ("ESS catalogue check and report retrieval", "awaiting",
     "Written, but never run against a real ESS server."),
    ("PDF quality assessment", "implemented",
     "Registration-time classification (Digital/Likely Scanned/Unknown) and "
     "full table-level quality assessment (completeness, structure, "
     "duplicates, data types). Reports saved under "
     "data/processed/<document_id>/quality/."),
    ("PDF text and table extraction", "implemented",
     "Real pdfplumber extraction. Text and table artefacts are saved under "
     "data/processed/<document_id>/. No OCR."),
    ("Harmonization", "implemented",
     "Configuration-driven CPI/AgSS engine. CPI mapping was checked on the "
     "real March EFY2017 extraction; AgSS is template-only because no verified "
     "AgSS extraction or documented mapping exists. Reports are saved under "
     "data/processed/<document_id>/harmonized/."),
    ("Human approval workflow", "implemented",
     "A fusion is authorized only after its configuration and source data "
     "pass validation. No active real fusion configuration is shipped, so the "
     "button remains locked in the default installation."),
    ("Validation checks", "implemented",
     "Schema, records, join keys, cardinality, unmatched records, row "
     "multiplication and provenance are checked before fusion. Reports are "
     "saved with fused outputs."),
    ("Same-domain and cross-domain fusion", "implemented",
     "Explicit joins and appends are supported. CPI-AgSS fusion is rejected "
     "unless a documented cross-dataset bridge is configured; no real bridge "
     "exists yet."),
    ("Fused dataset and validation report", "implemented",
     "Successful fusion writes fused_dataset.csv, fusion_report.json, "
     "validation_report.json, source_lineage.csv and fusion_summary.txt under "
     "data/fused/{fusion_id}/. Rejected fusion writes no dataset."),
    ("Persistent document registry", "implemented",
     "Metadata is stored in data/ess_registry.db and PDFs under "
     "data/raw/<dataset>/. Both survive restarts."),
]
FEATURE_STYLE = {
    "implemented": ("Implemented", "ok"),
    "awaiting": ("Awaiting ESS", "warn"),
    "placeholder": ("Placeholder", "pend"),
    "planned": ("Planned", "lock"),
}

PERSISTENCE_NOTE = (
    "Document metadata is stored in data/ess_registry.db and PDF files under "
    "data/raw/<dataset>/. Extraction text, tables, and summaries are stored "
    "under data/processed/<document_id>/. Quality reports are stored under "
    "data/processed/<document_id>/quality/, harmonized outputs under "
    "data/processed/<document_id>/harmonized/, and validated fused outputs "
    "under data/fused/{fusion_id}/. All survive a page refresh or server "
    "restart. The activity log and rule-file registry remain session-only. "
    "The manifest is a portable provenance export, not a backup of the SQLite "
    "database."
)

st.set_page_config(
    page_title="ESS Data Fusion",
    page_icon="🇪🇹",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# =====================================================================
# STYLE
# =====================================================================
CSS = """
<style>
:root { --navy:#1B365D; --green:#1E7E34; --bg:#F5F7FA; --line:#D5DCE8; --ink:#1F2A37; --muted:#475467; }
.stApp { background: var(--bg); }
html, body, [class*="css"] { font-family: 'Segoe UI','Nyala',Roboto,'Helvetica Neue',Arial,sans-serif; font-size: 16px; color: var(--ink); }
.block-container { padding-top: 1.2rem; padding-bottom: 3rem; max-width: 1280px; }
footer { visibility: hidden; }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p { color: var(--muted); font-size: 0.92rem; line-height: 1.45; }
.hero { background: var(--navy); color: #fff; padding: 18px 24px; border-radius: 12px; border-bottom: 4px solid var(--green); display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; margin-bottom: 14px; }
.hero h1 { font-size: 1.55rem; font-weight: 700; margin: 0; color: #fff; padding: 0; }
.hero .sub { opacity: .92; font-size: .92rem; margin-top: 4px; }
.stage-pill { background: rgba(255,255,255,.14); border: 1px solid rgba(255,255,255,.4); padding: 6px 14px; border-radius: 999px; font-size: .78rem; font-weight: 700; letter-spacing: .05em; }
.st-key-nav div[role="radiogroup"] { display: flex; flex-wrap: wrap; gap: 6px; background: #fff; border: 1px solid var(--line); border-radius: 12px; padding: 6px; box-shadow: 0 1px 3px rgba(16,24,40,.06); margin-bottom: 18px; }
.st-key-nav label { flex: 1 1 140px; justify-content: center; margin: 0 !important; padding: 10px 14px; border-radius: 8px; cursor: pointer; }
.st-key-nav label > div:first-child { display: none; }
.st-key-nav label p { margin: 0; font-weight: 600; color: var(--navy); font-size: .98rem; text-align: center; }
.st-key-nav label:hover { background: #EEF2F8; }
.st-key-nav label:has(input:checked) { background: var(--navy); }
.st-key-nav label:has(input:checked) p { color: #fff; }
[class*="st-key-card_"] { background: #fff; border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 1px 3px rgba(16,24,40,.06); padding: 16px 18px; }
.page-head h2 { color: var(--navy); font-size: 1.5rem; margin: 6px 0 0 0; padding: 0; }
.page-head p { color: var(--muted); margin: 2px 0 16px 0; font-size: 1rem; }
.card-title { color: var(--navy); font-weight: 700; font-size: 1.08rem; margin-bottom: 2px; }
.card-sub { color: var(--muted); font-size: .94rem; margin-bottom: 8px; line-height: 1.45; }
.kpi { background: #fff; border: 1px solid var(--line); border-top: 3px solid var(--navy); border-radius: 12px; padding: 14px 18px; box-shadow: 0 1px 3px rgba(16,24,40,.06); height: 100%; }
.kpi-green { border-top-color: var(--green); }
.kpi-label { color: var(--muted); font-size: .8rem; font-weight: 700; text-transform: uppercase; letter-spacing: .05em; }
.kpi-value { color: var(--navy); font-size: 1.8rem; font-weight: 700; line-height: 1.25; margin-top: 4px; }
.kpi-value-sm { font-size: 1.2rem; padding-top: 8px; padding-bottom: 4px; }
.kpi-sub { color: var(--muted); font-size: .86rem; margin-top: 2px; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: .78rem; font-weight: 700; letter-spacing: .02em; white-space: nowrap; }
.badge-ok { background: #DDF1E3; color: #14612A; }
.badge-warn { background: #FFEFD0; color: #7A4800; }
.badge-err { background: #FBDCDC; color: #9B1C12; }
.badge-pend { background: #E6EAF1; color: #344054; }
.badge-lock { background: #DCE4F1; color: #1B365D; }
.badge-info { background: #DCE7F6; color: #1B365D; }
.stepper { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin-bottom: 10px; }
@media (max-width: 900px) { .stepper { grid-template-columns: repeat(2, 1fr); } }
.step { background: #fff; border: 1px solid var(--line); border-radius: 12px; padding: 12px; text-align: center; }
.step-num { width: 30px; height: 30px; line-height: 30px; border-radius: 50%; margin: 0 auto 8px auto; font-weight: 700; background: #E6EAF1; color: #344054; }
.step-ok .step-num { background: var(--green); color: #fff; }
.step-warn .step-num { background: #F59E0B; color: #fff; }
.step-lock .step-num { background: #667085; color: #fff; }
.step-name { font-weight: 700; color: var(--navy); margin-bottom: 6px; }
.step-note { color: var(--muted); font-size: .84rem; margin-top: 6px; }
.act { display: flex; gap: 10px; align-items: flex-start; padding: 8px 0; border-bottom: 1px solid #E6EAF1; font-size: .92rem; }
.act:last-child { border-bottom: none; }
.act-time { color: var(--muted); min-width: 140px; }
.act-text { color: var(--ink); word-break: break-word; }
.tbl { width: 100%; border-collapse: collapse; font-size: .94rem; }
.tbl th { text-align: left; color: var(--muted); font-size: .8rem; text-transform: uppercase; letter-spacing: .04em; padding: 8px 10px; border-bottom: 2px solid var(--line); }
.tbl td { padding: 9px 10px; border-bottom: 1px solid #E6EAF1; vertical-align: top; color: var(--ink); }
.empty { text-align: center; padding: 26px 16px; color: var(--muted); }
.empty-icon { font-size: 2rem; }
.empty h4 { color: var(--navy); margin: 6px 0; padding: 0; }
.ph { border: 2px dashed #B5C0D3; border-radius: 10px; padding: 34px 10px; text-align: center; color: #667085; font-size: .92rem; background: #FAFBFD; }
[data-testid="stFileUploaderDropzone"] { border: 2px dashed #8FA0BC; background: #FAFBFD; border-radius: 12px; }
[data-testid="stBaseButton-primary"], button[kind="primary"] { background: var(--green) !important; border-color: var(--green) !important; color: #fff !important; font-weight: 600; border-radius: 8px; }
[data-testid="stBaseButton-primary"] p, button[kind="primary"] p { color: #fff !important; }
[data-testid="stBaseButton-secondary"], button[kind="secondary"] { background: #fff !important; border: 1px solid var(--navy) !important; color: var(--navy) !important; font-weight: 600; border-radius: 8px; }
button:disabled { opacity: .5; }
</style>
"""


# =====================================================================
# UI COMPONENTS (presentation only)
# =====================================================================
def esc(text):
    return html_lib.escape(str(text), quote=True)


def badge(text, kind="info"):
    return '<span class="badge badge-' + kind + '">' + esc(text) + "</span>"


def kpi_card(label, value, sub="", accent="navy", small=False):
    value_class = "kpi-value kpi-value-sm" if small else "kpi-value"
    return (
        '<div class="kpi kpi-' + accent + '">'
        '<div class="kpi-label">' + esc(label) + "</div>"
        '<div class="' + value_class + '">' + esc(value) + "</div>"
        '<div class="kpi-sub">' + esc(sub) + "</div></div>"
    )


def page_header(title, subtitle):
    st.markdown(
        '<div class="page-head"><h2>' + esc(title) + "</h2><p>"
        + esc(subtitle) + "</p></div>",
        unsafe_allow_html=True,
    )


def card_title(title, subtitle="", badge_html=""):
    html = '<div class="card-title">' + esc(title) + " " + badge_html + "</div>"
    if subtitle:
        html += '<div class="card-sub">' + esc(subtitle) + "</div>"
    st.markdown(html, unsafe_allow_html=True)


def empty_state(icon, title, text):
    return (
        '<div class="empty"><div class="empty-icon">' + esc(icon) + "</div>"
        "<h4>" + esc(title) + "</h4><div>" + esc(text) + "</div></div>"
    )


def placeholder(text):
    return '<div class="ph">' + esc(text) + "</div>"


def stepper_html(stages):
    parts = []
    for number, (name, kind, label, note) in enumerate(stages, start=1):
        parts.append(
            '<div class="step step-' + kind + '">'
            '<div class="step-num">' + str(number) + "</div>"
            '<div class="step-name">' + esc(name) + "</div>"
            + badge(label, kind)
            + '<div class="step-note">' + esc(note) + "</div></div>"
        )
    return '<div class="stepper">' + "".join(parts) + "</div>"


def activity_html(entries):
    if not entries:
        return empty_state("🗒️", "No activity yet", "Actions will appear here.")
    kinds = {"INFO": "info", "WARN": "warn", "ERROR": "err"}
    rows = []
    for entry in reversed(entries):
        rows.append(
            '<div class="act"><span class="act-time">' + esc(entry["time"])
            + "</span>" + badge(entry["action"], kinds.get(entry["level"], "info"))
            + '<span class="act-text">' + esc(entry["detail"]) + "</span></div>"
        )
    return "".join(rows)


def feature_table_html(rows):
    body = []
    for feature, status_key, note in rows:
        label, kind = FEATURE_STYLE[status_key]
        body.append(
            "<tr><td>" + esc(feature) + "</td><td>" + badge(label, kind)
            + "</td><td>" + esc(note) + "</td></tr>"
        )
    head = "<tr><th>Feature</th><th>Status</th><th>Note</th></tr>"
    return '<table class="tbl">' + head + "".join(body) + "</table>"


def card(name):
    return st.container(key="card_" + name)


def render_header():
    st.markdown(
        '<div class="hero"><div><h1>🇪🇹 ESS Automated Data Fusion Platform</h1>'
        '<div class="sub">Ethiopian Statistical Service · document and data '
        "fusion pipeline (prototype)</div>"
        '</div><div class="stage-pill">STAGE 2 · PROTOTYPE · INTERNAL REVIEW</div></div>',
        unsafe_allow_html=True,
    )


# =====================================================================
# BACKEND: calendars
# =====================================================================
def calendar_text(cal):
    kind = cal["type"]
    if kind == "monthly":
        return "Monthly (" + str(cal.get("periods_per_year", 12)) + " periods per year)"
    if kind == "seasonal":
        return "Seasonal (" + ", ".join(cal["labels"]) + ")"
    if kind == "annual":
        return "Annual (one period per year)"
    return "Irregular (free-text period labels)"


def period_options(cal):
    """Choices a user can pick from. Empty for annual and irregular."""
    kind = cal["type"]
    if kind == "monthly":
        count = int(cal.get("periods_per_year", 12))
        return [str(number).zfill(2) for number in range(1, count + 1)]
    if kind == "seasonal":
        return list(cal["labels"])
    return []


def period_slots(cal):
    """Expected sub-periods within one year. None means 'the whole year'."""
    if cal["type"] == "annual":
        return [None]
    return period_options(cal)


def normalize_sub(dataset, sub):
    """Check a sub-period against the dataset calendar. Returns (sub, error)."""
    kind = SURVEYS[dataset]["calendar"]["type"]
    if kind == "annual":
        if sub is None or sub == "":
            return None, None
        return None, "annual datasets have no sub-period."
    if not isinstance(sub, str) or not sub.strip():
        return None, "a period is required."
    sub = sub.strip()
    if kind == "irregular":
        if len(sub) > 40:
            return None, "the period label is longer than 40 characters."
        return sub, None
    if sub in period_options(SURVEYS[dataset]["calendar"]):
        return sub, None
    return None, "'" + sub + "' is not a valid period for " + dataset + "."


def period_text(year, sub):
    if year is None:
        return "Not tagged"
    if sub is None:
        return str(year)
    if sub.isdigit():
        return str(year) + "-" + sub
    return str(year) + " " + sub


def expected_periods(datasets, latest_year, n_years):
    """Returns (list of (dataset, year, sub), list of notes)."""
    periods = []
    notes = []
    for dataset in datasets:
        cal = SURVEYS[dataset]["calendar"]
        if cal["type"] == "irregular":
            notes.append(
                dataset + ": irregular calendar, expected periods cannot be computed."
            )
            continue
        for year in range(latest_year - n_years + 1, latest_year + 1):
            for sub in period_slots(cal):
                periods.append((dataset, year, sub))
    return periods, notes


def period_label(dataset, year, sub):
    return dataset + " " + period_text(year, sub)


# =====================================================================
# BACKEND: helpers and state
# =====================================================================
def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def fmt_size(num_bytes):
    if num_bytes < 1024 * 1024:
        return str(round(num_bytes / 1024, 1)) + " KB"
    return str(round(num_bytes / (1024 * 1024), 2)) + " MB"


def log_event(action, detail, level="INFO"):
    entry = {
        "time": now_str(),
        "level": level,
        "action": action,
        "detail": detail,
    }
    st.session_state.activity_log.append(entry)
    del st.session_state.activity_log[:-MAX_LOG_ENTRIES]


def flash(level, message):
    st.session_state.flash.append((level, message))


def show_flash():
    for level, message in st.session_state.flash:
        if level == "ERROR":
            st.error(message)
        elif level == "WARN":
            st.warning(message)
        elif level == "OK":
            st.success(message)
        else:
            st.info(message)
    st.session_state.flash = []


def connection_configured():
    return bool(ESS_CATALOGUE_URL) and bool(ALLOWED_HOSTS)


def initial_catalogue():
    if connection_configured():
        return {
            "status": "NOT_CHECKED",
            "entries": [],
            "message": "Catalogue configured but not checked yet.",
            "checked_at": "",
        }
    return {
        "status": "PENDING",
        "entries": [],
        "message": "ESS website and report catalogue not verified yet.",
        "checked_at": "",
    }


def migrate_legacy_documents():
    """Move PDF bytes from pre-persistence sessions onto disk.

    Older versions of this app kept the whole PDF in ``doc["data"]``.  If a
    session created by that version survives an app reload, write those bytes
    to data/raw/{dataset}/{sha256}.pdf, record the path and release the
    in-memory copy.  A failed write keeps the bytes in memory so no document
    is silently lost.
    """
    migrated = 0
    failed = []
    for dataset in SURVEYS:
        for doc in st.session_state.documents.get(dataset, []):
            checksum = doc.get("checksum", "")
            path_value = doc.get("disk_path", "")
            on_disk = bool(path_value) and os.path.isfile(path_value)

            # Repair a missing path when the checksum-named file already exists.
            if not on_disk and checksum:
                try:
                    candidate = pdf_store.disk_path(dataset, checksum)
                except ValueError:
                    candidate = None
                if candidate is not None and candidate.is_file():
                    doc["disk_path"] = str(candidate)
                    on_disk = True

            data = doc.get("data")
            if not isinstance(data, (bytes, bytearray)) or not data:
                continue
            if not on_disk:
                try:
                    path_value, error = pdf_store.save_pdf(
                        dataset, checksum, bytes(data)
                    )
                except ValueError as exc:
                    path_value, error = "", str(exc)
                if error:
                    failed.append(doc.get("name", "unnamed document") + ": " + error)
                    continue
                doc["disk_path"] = path_value
            doc.pop("data", None)
            migrated += 1

    if migrated:
        log_event("MIGRATE", str(migrated) + " legacy in-memory PDF(s) moved to disk.")
        flash(
            "OK",
            str(migrated) + " existing document(s) were saved to persistent storage.",
        )
    for detail in failed:
        log_event("MIGRATE_ERROR", detail, "ERROR")
    if failed:
        flash(
            "WARN",
            str(len(failed))
            + " legacy document(s) could not be saved to disk; their bytes were kept in memory.",
        )


def init_state():
    state = st.session_state
    if "documents" not in state:
        state.documents = {}
    for dataset in SURVEYS:
        if dataset not in state.documents:
            state.documents[dataset] = []
    if "rule_files" not in state:
        state.rule_files = []
    if "activity_log" not in state:
        state.activity_log = []
    if "flash" not in state:
        state.flash = []
    if "ui_version" not in state:
        state.ui_version = 0
    if "reg_version" not in state:
        state.reg_version = 0
    if "catalogue" not in state:
        state.catalogue = initial_catalogue()
    if "acq_method" not in state:
        state.acq_method = "A"
    if "registry_loaded" not in state:
        state.registry_loaded = False
    if "registry_error" not in state:
        state.registry_error = ""
    if not state.activity_log:
        log_event("SYSTEM", "Session started.")
    migrate_legacy_documents()
    if not state.registry_loaded:
        state.registry_error = load_registry_state() or ""
        state.registry_loaded = True


def all_docs():
    docs = []
    for dataset in SURVEYS:
        docs.extend(st.session_state.documents[dataset])
    return docs


def load_registry_state():
    """Load SQLite into the session cache; return an error string or None.

    Order matters:
      1. Create the database/table.
      2. Import any session documents that predate the database (Task 01 /
         older sessions) without overwriting existing rows.
      3. Replace the session cache with the authoritative database snapshot.
    """
    error = registry.init_db()
    if error:
        log_event("REGISTRY_ERROR", "Initialization failed: " + error, "ERROR")
        flash("ERROR", "Persistent registry unavailable: " + error)
        return error

    inserted, sync_errors = registry.sync_documents(all_docs())
    for detail in sync_errors:
        log_event("REGISTRY_WARN", detail, "WARN")
    if sync_errors:
        flash(
            "WARN",
            str(len(sync_errors))
            + " document(s) could not be imported into the persistent registry.",
        )

    documents, load_error = registry.load_documents()
    if load_error:
        log_event("REGISTRY_ERROR", "Loading failed: " + load_error, "ERROR")
        flash(
            "ERROR",
            "Persistent registry could not be loaded; the session cache is "
            "being used instead.",
        )
        return load_error

    grouped = {dataset: [] for dataset in SURVEYS}
    skipped = 0
    for doc in documents:
        if doc["dataset"] in grouped:
            grouped[doc["dataset"]].append(doc)
        else:
            skipped += 1
    st.session_state.documents = grouped

    if skipped:
        log_event(
            "REGISTRY_WARN",
            str(skipped)
            + " database row(s) use a dataset that is not configured and were "
            + "not shown.",
            "WARN",
        )
    if inserted:
        log_event(
            "REGISTRY",
            str(inserted) + " existing session document(s) imported into SQLite.",
        )
    log_event("REGISTRY", "Loaded " + str(len(documents)) + " document(s) from SQLite.")
    return None


# =====================================================================
# BACKEND: ESS connection (safe by default)
# =====================================================================
def host_allowed(url):
    host = urlparse(url).hostname or ""
    for allowed in ALLOWED_HOSTS:
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


def is_safe_url(url):
    return url.startswith("https://") and host_allowed(url)


def http_get(url, max_bytes):
    """Download a URL (HTTPS and allowed hosts only). Returns (data, error)."""
    if not is_safe_url(url):
        return None, "URL is not HTTPS or its host is not in ALLOWED_HOSTS."
    try:
        headers = {"User-Agent": "ESS-Data-Fusion-Prototype"}
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SEC) as resp:
            if not is_safe_url(resp.geturl()):
                return None, "Redirected to a host that is not allowed."
            data = resp.read(max_bytes + 1)
    except Exception as exc:
        return None, "Download failed: " + str(exc)
    if len(data) > max_bytes:
        return None, "Download is larger than the allowed size."
    return data, None


def clean_entry(item):
    """Validate one catalogue entry. Returns a clean dict or None."""
    if not isinstance(item, dict):
        return None
    dataset = item.get("dataset")
    year = item.get("year")
    period = item.get("period")
    url = item.get("url")
    if dataset not in SURVEYS:
        return None
    if isinstance(year, bool) or not isinstance(year, int):
        return None
    if year < 1900 or year > 2200:
        return None
    cal = SURVEYS[dataset]["calendar"]
    if cal["type"] == "monthly":
        if isinstance(period, int) and not isinstance(period, bool):
            period = str(period).zfill(2)
    sub, error = normalize_sub(dataset, period)
    if error:
        return None
    if not isinstance(url, str) or not is_safe_url(url):
        return None
    title = item.get("title")
    if not isinstance(title, str) or not title:
        title = dataset + " " + str(year)
    return {"dataset": dataset, "year": year, "sub": sub, "title": title, "url": url}


def fetch_catalogue():
    state = {
        "status": "UNREACHABLE",
        "entries": [],
        "message": "",
        "checked_at": now_str(),
    }
    data, error = http_get(ESS_CATALOGUE_URL, 2 * 1024 * 1024)
    if error:
        state["message"] = error
        return state
    try:
        raw = json.loads(data.decode("utf-8"))
    except Exception as exc:
        state["status"] = "INVALID"
        state["message"] = "Catalogue is not valid JSON: " + str(exc)
        return state
    if not isinstance(raw, list):
        state["status"] = "INVALID"
        state["message"] = "Catalogue must be a JSON list."
        return state
    entries = []
    dropped = 0
    for item in raw:
        entry = clean_entry(item)
        if entry is None:
            dropped += 1
        else:
            entries.append(entry)
    state["status"] = "CONNECTED"
    state["entries"] = entries
    state["message"] = (
        str(len(entries))
        + " report(s) listed; "
        + str(dropped)
        + " invalid entries ignored."
    )
    return state


def check_catalogue():
    """Button callback: check the ESS catalogue (only if configured)."""
    if not connection_configured():
        st.session_state.catalogue = initial_catalogue()
        return
    state = fetch_catalogue()
    st.session_state.catalogue = state
    level = "INFO" if state["status"] == "CONNECTED" else "ERROR"
    log_event("CATALOGUE", state["status"] + ": " + state["message"], level)


# =====================================================================
# BACKEND: document registry (generic, works for any configured dataset)
# =====================================================================
def validate_pdf(data):
    """Return a problem description, or None if the file looks fine."""
    if len(data) == 0:
        return "the file is empty."
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        return "the file is larger than " + str(MAX_FILE_MB) + " MB."
    if b"%PDF" not in data[:1024]:
        return "the file does not look like a valid PDF."
    return None


def assess_pdf(data):
    """Lightweight registration-time PDF classification.

    Delegates through quality.assess_pdf_quality() to
    extractor.classify_pdf_bytes(), so registration and extraction share one
    PDF-classification implementation.  Returns "Digital", "Likely Scanned",
    or "Unknown".

    This is intentionally fast and approximate.  It does not run full text or
    table extraction.  Full table-level quality assessment is a separate step
    (see the Quality section of the Extraction screen).
    """
    return quality.assess_pdf_quality(data)


def new_meta(method, url="", year=None, sub=None):
    retrieved = now_str() if method == "ESS retrieval" else ""
    return {
        "method": method,
        "source_url": url,
        "retrieved_at": retrieved,
        "year": year,
        "sub": sub,
    }


def make_doc(dataset, name, data, meta):
    checksum = hashlib.sha256(data).hexdigest()
    return {
        "id": dataset + "_" + checksum[:12],
        "dataset": dataset,
        "name": name,
        "size": len(data),
        "checksum": checksum,
        "stored_at": now_str(),
        "method": meta["method"],
        "source_url": meta["source_url"],
        "retrieved_at": meta["retrieved_at"],
        "year": meta["year"],
        "sub": meta["sub"],
        "pdf_quality": assess_pdf(data),
        "status": "registered",
        # NOTE: "data" (raw bytes) is intentionally omitted here.
        # The binary is written to disk by add_to_registry() and the path is
        # stored in "disk_path".  This keeps session-state memory small.
        "disk_path": "",   # filled in by add_to_registry() after disk write
    }


def size_ok(extra_bytes):
    total = sum(doc["size"] for doc in all_docs())
    return total + extra_bytes <= MAX_TOTAL_MB * 1024 * 1024


def describe_source(meta):
    if meta["method"] == "ESS retrieval":
        return " [ESS retrieval: " + meta["source_url"] + "]"
    return " [manual upload]"


def reject_size(name):
    text = "total registry size limit of " + str(MAX_TOTAL_MB) + " MB reached."
    log_event("REJECTED", name + ": " + text, "ERROR")
    flash("ERROR", name + " was rejected: " + text)
    return "rejected"


def add_to_registry(dataset, name, data, meta, allow_replace):
    """The ONE entry point for manual upload and ESS retrieval."""
    problem = validate_pdf(data)
    if problem:
        log_event("REJECTED", name + ": " + problem, "ERROR")
        flash("ERROR", name + " was rejected: " + problem)
        return "rejected"

    label = SURVEYS[dataset]["short"]
    docs = st.session_state.documents[dataset]
    doc = make_doc(dataset, name, data, meta)
    source = describe_source(meta)

    # --- authoritative SHA-256 duplicate check -------------------------
    db_duplicate, db_error = registry.find_by_checksum(doc["checksum"])
    if db_error:
        log_event("REGISTRY_ERROR", "Duplicate check failed: " + db_error, "ERROR")
        flash(
            "ERROR",
            name
            + " could not be checked against the persistent registry: "
            + db_error,
        )
        return "rejected"
    if db_duplicate is not None:
        where = (
            ""
            if db_duplicate["dataset"] == dataset
            else " (stored under " + db_duplicate["dataset"] + ")"
        )
        log_event("DUPLICATE", name + " already stored" + where, "WARN")
        flash("INFO", name + " is already stored" + where + ". Skipped.")
        return "duplicate"

    # Defensive cache check: catches an unsynced session before the DB write.
    for other in SURVEYS:
        for existing in st.session_state.documents[other]:
            if existing["checksum"] == doc["checksum"]:
                where = "" if other == dataset else " (stored under " + other + ")"
                log_event("DUPLICATE", name + " already stored" + where, "WARN")
                flash("INFO", name + " is already stored" + where + ". Skipped.")
                return "duplicate"

    # --- same-name replacement, checked against SQLite first -----------
    db_named, name_error = registry.find_by_name(dataset, name)
    if name_error:
        log_event("REGISTRY_ERROR", "Filename check failed: " + name_error, "ERROR")
        flash(
            "ERROR",
            name
            + " could not be checked against the persistent registry: "
            + name_error,
        )
        return "rejected"

    existing = db_named
    if existing is None:
        for candidate in docs:
            if candidate["name"] == name:
                existing = candidate
                break

    if existing is not None:
        if not allow_replace:
            log_event("BLOCKED", "Replacement blocked: " + name, "WARN")
            flash(
                "WARN",
                name
                + " has the same name as a stored file but different "
                + "content. Tick 'Allow replacing' to overwrite it.",
            )
            return "blocked"
        if not size_ok(doc["size"] - existing["size"]):
            return reject_size(name)

        # --- persist the new binary before the database transaction ---
        already_on_disk = pdf_store.already_on_disk(dataset, doc["checksum"])
        disk_path_str, disk_err = pdf_store.save_pdf(
            dataset, doc["checksum"], data
        )
        if disk_err:
            log_event("DISK_ERROR", name + ": " + disk_err, "ERROR")
            flash("ERROR", name + " could not be saved to disk: " + disk_err)
            return "rejected"
        doc["disk_path"] = disk_path_str

        replaced, db_error = registry.replace_document(existing["id"], doc)
        if not replaced:
            # The old database row and old PDF are intact.  Remove the new
            # file only if this upload created it.
            if not already_on_disk:
                cleanup_err = pdf_store.delete_pdf(dataset, doc["checksum"])
                if cleanup_err:
                    log_event(
                        "DISK_WARN",
                        "Cleanup after failed replacement: " + cleanup_err,
                        "WARN",
                    )
            log_event("REGISTRY_ERROR", "Replacement failed: " + str(db_error), "ERROR")
            flash("ERROR", name + " was not replaced: " + str(db_error))
            return "rejected"

        # The database now points at the new file; remove the old binary.
        if existing["checksum"] != doc["checksum"]:
            old_err = pdf_store.delete_pdf(dataset, existing["checksum"])
            if old_err:
                log_event(
                    "DISK_WARN",
                    "Old file for " + name + " not deleted: " + old_err,
                    "WARN",
                )
                flash(
                    "WARN",
                    name
                    + " was replaced, but its previous disk file could not be deleted: "
                    + old_err,
                )

        cache = st.session_state.documents[dataset]
        cache[:] = [
            item
            for item in cache
            if item["id"] != existing["id"] and item["name"] != doc["name"]
        ]
        cache.append(doc)
        detail = label + " replaced (same name): " + name + source
        log_event("REPLACE", detail, "WARN")
        return "replaced"

    limit = SURVEYS[dataset]["max_files"]
    if len(docs) >= limit:
        text = dataset + " limit of " + str(limit) + " files reached."
        log_event("REJECTED", name + ": " + text, "ERROR")
        flash("ERROR", name + " was rejected: " + text)
        return "rejected"
    if not size_ok(doc["size"]):
        return reject_size(name)

    # --- persist to disk, then insert the authoritative database row ---
    already_on_disk = pdf_store.already_on_disk(dataset, doc["checksum"])
    disk_path_str, disk_err = pdf_store.save_pdf(dataset, doc["checksum"], data)
    if disk_err:
        log_event("DISK_ERROR", name + ": " + disk_err, "ERROR")
        flash("ERROR", name + " could not be saved to disk: " + disk_err)
        return "rejected"
    doc["disk_path"] = disk_path_str

    status, db_error = registry.register_document(doc)
    if status == "duplicate":
        # The canonical file for this checksum belongs to the existing row;
        # never delete it here.
        log_event("DUPLICATE", name + " already stored in SQLite", "WARN")
        flash("INFO", name + " is already stored. Skipped.")
        return "duplicate"
    if status != "added":
        if not already_on_disk:
            cleanup_err = pdf_store.delete_pdf(dataset, doc["checksum"])
            if cleanup_err:
                log_event(
                    "DISK_WARN",
                    "Cleanup after failed registration: " + cleanup_err,
                    "WARN",
                )
        log_event("REGISTRY_ERROR", "Registration failed: " + str(db_error), "ERROR")
        flash("ERROR", name + " could not be registered: " + str(db_error))
        return "rejected"

    docs.append(doc)
    action = "RETRIEVE" if meta["method"] == "ESS retrieval" else "UPLOAD"
    log_event(action, label + " saved: " + name + source)
    return "added"


# ---------- Option A: manual upload ----------
def add_uploaded_file(dataset, uploaded_file, allow_replace, year, sub):
    name = uploaded_file.name
    try:
        data = uploaded_file.getvalue()
    except Exception as exc:
        log_event("READ_ERROR", "Could not read " + name + ": " + str(exc), "ERROR")
        flash("ERROR", "Could not read " + name + ".")
        return "rejected"
    meta = new_meta("Manual upload", "", year, sub)
    return add_to_registry(dataset, name, data, meta, allow_replace)


def process_uploads(dataset, files, allow_replace, year, sub):
    """Button callback: save the selected files, then reset the uploaders."""
    saved = 0
    for uploaded_file in files:
        status = add_uploaded_file(dataset, uploaded_file, allow_replace, year, sub)
        if status in ("added", "replaced"):
            saved += 1
    if saved:
        flash("OK", str(saved) + " " + dataset + " file(s) saved.")
    st.session_state.ui_version += 1
    st.session_state.reg_version += 1


# ---------- Option B: ESS retrieval ----------
def file_name_from_url(entry):
    last = urlparse(entry["url"]).path.rstrip("/").split("/")[-1]
    if not last:
        last = "report"
    if not last.lower().endswith(".pdf"):
        last = last + ".pdf"
    prefix = entry["dataset"] + "_" + str(entry["year"])
    if entry["sub"] is not None:
        prefix = prefix + "-" + entry["sub"]
    return prefix + "_" + last


def retrieve_reports(entries):
    progress = st.progress(0.0)
    saved = 0
    for position, entry in enumerate(entries):
        data, error = http_get(entry["url"], MAX_FILE_MB * 1024 * 1024)
        if error:
            log_event("RETRIEVE_ERROR", entry["title"] + ": " + error, "ERROR")
            flash("ERROR", entry["title"] + ": " + error)
        else:
            meta = new_meta(
                "ESS retrieval", entry["url"], entry["year"], entry["sub"]
            )
            name = file_name_from_url(entry)
            status = add_to_registry(entry["dataset"], name, data, meta, False)
            if status == "added":
                saved += 1
        progress.progress((position + 1) / len(entries))
    if saved:
        flash("OK", str(saved) + " report(s) retrieved and registered.")
    st.session_state.ui_version += 1
    st.session_state.reg_version += 1


# ---------- Removal and period edits ----------
def remove_selected(dataset, widget_key):
    doc_id = st.session_state.get(widget_key)
    if not doc_id:
        return
    docs = st.session_state.documents[dataset]
    for doc in docs:
        if doc["id"] == doc_id:
            # Delete the authoritative row first.  If that fails, leave both
            # the session entry and the PDF untouched.
            deleted, db_error = registry.delete_document(doc_id)
            if not deleted:
                log_event(
                    "REGISTRY_ERROR", "Deletion failed: " + str(db_error), "ERROR"
                )
                flash("ERROR", doc["name"] + " was not removed: " + str(db_error))
                return
            docs.remove(doc)
            log_event("REMOVE", SURVEYS[dataset]["short"] + " removed: " + doc["name"])
            flash("OK", "Removed: " + doc["name"])
            # --- delete the file from disk ---
            disk_err = pdf_store.delete_pdf(dataset, doc.get("checksum", ""))
            if disk_err:
                log_event("DISK_WARN", "File not deleted from disk: " + disk_err, "WARN")
                flash("WARN", "Registry entry removed but disk file could not be deleted: " + disk_err)
            break
    st.session_state.reg_version += 1


def period_display(doc):
    return period_text(doc["year"], doc["sub"])


def apply_period_edit(doc_id, year, sub):
    for dataset in SURVEYS:
        for doc in st.session_state.documents[dataset]:
            if doc["id"] == doc_id:
                old = period_display(doc)
                updated, db_error = registry.update_period(doc_id, year, sub)
                if not updated:
                    log_event(
                        "REGISTRY_ERROR", "Period update failed: " + str(db_error), "ERROR"
                    )
                    flash(
                        "ERROR",
                        doc["name"] + " period was not updated: " + str(db_error),
                    )
                    return
                doc["year"] = year
                doc["sub"] = sub
                detail = doc["name"] + ": " + old + " -> " + period_display(doc)
                log_event("TAG", detail)
                flash("OK", "Period tag updated for " + doc["name"] + ".")
                st.session_state.reg_version += 1
                return


def clear_all():
    # Build the file-deletion set from both the cache and the authoritative
    # database, then clear SQLite first.  A database failure aborts before any
    # PDF is removed.
    db_documents, load_error = registry.load_documents()
    if load_error:
        log_event("REGISTRY_ERROR", "Clear-all load failed: " + load_error, "ERROR")
        flash("ERROR", "Documents were not cleared: " + load_error)
        return

    targets = {}
    for doc in all_docs() + db_documents:
        targets[(doc["dataset"], doc.get("checksum", ""))] = doc
    count = len(targets)

    deleted, db_error = registry.delete_all_documents()
    if db_error:
        log_event("REGISTRY_ERROR", "Clear-all failed: " + db_error, "ERROR")
        flash("ERROR", "Documents were not cleared: " + db_error)
        return
    if deleted != len(db_documents):
        log_event(
            "REGISTRY_WARN",
            "Clear-all deleted "
            + str(deleted)
            + " row(s), expected "
            + str(len(db_documents))
            + ".",
            "WARN",
        )

    failed = []
    for (dataset, _checksum), doc in targets.items():
        disk_err = pdf_store.delete_pdf(dataset, _checksum)
        if disk_err:
            failed.append(doc.get("name", "unnamed document") + ": " + disk_err)

    st.session_state.documents = {dataset: [] for dataset in SURVEYS}
    st.session_state.ui_version += 1
    st.session_state.reg_version += 1
    log_event(
        "CLEAR",
        "All documents cleared (" + str(count) + " file(s) and their saved PDFs).",
        "WARN",
    )
    for detail in failed:
        log_event("DISK_WARN", "Clear all: " + detail, "WARN")
    if failed:
        flash(
            "WARN",
            "Registry cleared, but "
            + str(len(failed))
            + " saved PDF(s) could not be deleted from disk.",
        )
    else:
        flash("OK", "All documents cleared and saved PDFs deleted.")


# =====================================================================
# BACKEND: rule and schema files (PROVISIONAL FORMAT)
# =====================================================================
# The real format for mapping rules and schemas has NOT been agreed with the
# supervisor. Excel was discussed earlier; JSON is used here only because it
# is easy to check. This envelope is a placeholder and may change:
#   {"name": "text", "version": "text", "items": [ {...}, {...} ]}
# Only the structure is checked. The meaning of the items is not validated.
def validate_rule_file(data, kind=""):
    """Returns (info, error). info has name, version, count.

    Mapping-rule uploads may use either the legacy provisional envelope
    (``name``/``version``/``items``) or the documented harmonization mapping
    format (``name``/``version``/``mapping_version``/``dataset``/``profiles``).
    The latter is validated by ``harmonizer.validate_config`` before it can be
    stored in the session registry.
    """
    if len(data) == 0:
        return None, "the file is empty."
    if len(data) > MAX_RULE_FILE_MB * 1024 * 1024:
        return None, "the file is larger than " + str(MAX_RULE_FILE_MB) + " MB."
    try:
        obj = json.loads(data.decode("utf-8-sig"))
    except Exception as exc:
        return None, "not valid JSON: " + str(exc)
    if not isinstance(obj, dict):
        return None, "the top level must be a JSON object."

    is_harmonization_config = kind == "Mapping rules" and (
        "profiles" in obj or "mapping_version" in obj
    )
    if is_harmonization_config:
        config, errors, warnings = harmonizer.validate_config(obj)
        if errors:
            return None, "harmonization mapping configuration: " + errors[0]
        return {
            "name": config["name"],
            "version": config["version"],
            "count": len(config["profiles"]),
            "mapping_version": config["mapping_version"],
            "dataset": config["dataset"],
            "payload": config,
            "config_warnings": warnings,
            "harmonization": True,
        }, None

    name = obj.get("name")
    version = obj.get("version")
    items = obj.get("items")
    if not isinstance(name, str) or not name.strip():
        return None, "missing text field 'name'."
    if not isinstance(version, str) or not version.strip():
        return None, "missing text field 'version'."
    if not isinstance(items, list):
        return None, "'items' must be a list."
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            return None, "item " + str(index + 1) + " is not an object."
    return {"name": name.strip(), "version": version.strip(), "count": len(items)}, None


def add_rule_file(kind, uploaded_file):
    name = uploaded_file.name
    try:
        data = uploaded_file.getvalue()
    except Exception as exc:
        log_event("READ_ERROR", "Could not read " + name + ": " + str(exc), "ERROR")
        flash("ERROR", "Could not read " + name + ".")
        return "rejected"
    info, error = validate_rule_file(data, kind)
    if error:
        log_event("REJECTED", name + ": " + error, "ERROR")
        flash("ERROR", name + " was rejected: " + error)
        return "rejected"
    checksum = hashlib.sha256(data).hexdigest()
    for existing in st.session_state.rule_files:
        if existing["checksum"] == checksum:
            log_event("DUPLICATE", "Rule file already stored: " + name, "WARN")
            flash("INFO", name + " is already stored. Skipped.")
            return "duplicate"
    for existing in st.session_state.rule_files:
        same = existing["kind"] == kind
        same = same and existing["rule_name"] == info["name"]
        same = same and existing["rule_version"] == info["version"]
        if same:
            log_event("BLOCKED", "Same name and version, different content: " + name, "WARN")
            flash(
                "WARN",
                name
                + " has the same name and version as a stored file but "
                + "different content. Change the version number or remove "
                + "the stored file first.",
            )
            return "blocked"
    st.session_state.rule_files.append(
        {
            "id": "rule_" + checksum[:12],
            "kind": kind,
            "name": name,
            "rule_name": info["name"],
            "rule_version": info["version"],
            "item_count": info["count"],
            "mapping_version": info.get("mapping_version", ""),
            "dataset": info.get("dataset", ""),
            "payload": info.get("payload"),
            "config_warnings": list(info.get("config_warnings", [])),
            "harmonization": bool(info.get("harmonization", False)),
            "size": len(data),
            "checksum": checksum,
            "stored_at": now_str(),
        }
    )
    log_event("UPLOAD", kind + " file saved: " + name + " v" + info["version"])
    return "added"


def process_rule_uploads(kind, files):
    saved = 0
    for uploaded_file in files:
        if add_rule_file(kind, uploaded_file) == "added":
            saved += 1
    if saved:
        flash("OK", str(saved) + " rule/schema file(s) saved.")
    st.session_state.ui_version += 1
    st.session_state.reg_version += 1


def remove_rule_file(widget_key):
    rule_id = st.session_state.get(widget_key)
    if not rule_id:
        return
    for item in st.session_state.rule_files:
        if item["id"] == rule_id:
            st.session_state.rule_files.remove(item)
            log_event("REMOVE", item["kind"] + " file removed: " + item["name"])
            flash("OK", "Removed: " + item["name"])
            break
    st.session_state.reg_version += 1


# =====================================================================
# BACKEND: status and data frames
# =====================================================================
def ess_status():
    """Returns (label, badge kind, note)."""
    cat = st.session_state.catalogue
    status = cat["status"]
    if status == "PENDING":
        return ("Connection pending", "warn", "ESS site/catalogue not verified.")
    if status == "NOT_CHECKED":
        return ("Not checked", "info", "Catalogue configured; not checked yet.")
    if status == "CONNECTED":
        return ("Connected", "ok", cat["message"])
    if status == "UNREACHABLE":
        return ("Unreachable", "err", cat["message"])
    return ("Invalid catalogue", "err", cat["message"])


def extraction_progress():
    """Return (documents with saved extraction, total documents)."""
    documents = all_docs()
    if not documents:
        return 0, 0
    completed = 0
    for doc in documents:
        metadata, error = extractor.load_extraction(doc["id"])
        if error:
            continue
        if metadata and metadata.get("status") in (
            "completed",
            "completed_with_warnings",
        ):
            completed += 1
    return completed, len(documents)


QUALITY_STATUS_ORDER = (
    quality.STATUS_GOOD,
    quality.STATUS_NEEDS_REVIEW,
    quality.STATUS_POOR,
    quality.STATUS_NOT_ASSESSABLE,
)


def quality_progress():
    """Return saved quality-report progress and status counts."""
    documents = all_docs()
    counts = {status: 0 for status in QUALITY_STATUS_ORDER}
    assessed = 0
    errors = 0
    for doc in documents:
        report, error = quality.load_quality_report(doc["id"])
        if error:
            errors += 1
            continue
        if report is None:
            continue
        assessed += 1
        status = report.get("overall_status") or "Unknown"
        counts[status] = counts.get(status, 0) + 1
    return {
        "total": len(documents),
        "assessed": assessed,
        "counts": counts,
        "errors": errors,
    }


def quality_status_text(state):
    """Return a compact, human-readable quality-status mix."""
    parts = [
        status + ": " + str(state["counts"].get(status, 0))
        for status in QUALITY_STATUS_ORDER
        if state["counts"].get(status, 0)
    ]
    if state["errors"]:
        parts.append("Unreadable reports: " + str(state["errors"]))
    return " · ".join(parts) if parts else "No quality reports"


HARMONIZATION_STATUS_ORDER = (
    harmonizer.STATUS_HARMONIZED,
    harmonizer.STATUS_REVIEW,
    harmonizer.STATUS_NOT_HARMONIZED,
)


def harmonization_status_text(state):
    """Return a compact, human-readable harmonization-status mix."""
    parts = [
        status + ": " + str(state["counts"].get(status, 0))
        for status in HARMONIZATION_STATUS_ORDER
        if state["counts"].get(status, 0)
    ]
    if state["errors"]:
        parts.append("Unreadable reports: " + str(state["errors"]))
    return " · ".join(parts) if parts else "No harmonization reports"


def harmonization_progress():
    """Return saved harmonization-report progress and status counts."""
    documents = all_docs()
    counts = {status: 0 for status in HARMONIZATION_STATUS_ORDER}
    reported = 0
    errors = 0
    items = []
    for doc in documents:
        report, error = harmonizer.load_harmonization_report(doc["id"])
        if error:
            errors += 1
            continue
        if report is None:
            continue
        reported += 1
        status = report.get("overall_status") or "Unknown"
        counts[status] = counts.get(status, 0) + 1
        summary = report.get("summary", {})
        items.append({
            "doc_id": doc["id"],
            "filename": doc["name"],
            "dataset": doc.get("dataset", ""),
            "status": status,
            "mapping_version": report.get("mapping_config", {}).get(
                "mapping_version", ""
            ),
            "tables_matched": summary.get("tables_matched", 0),
            "tables_skipped": summary.get("tables_skipped", 0),
            "unmatched_cells": summary.get("unmatched_cells", 0),
            "review_cells": summary.get("review_cells", 0),
            "report": report,
        })
    return {
        "total": len(documents),
        "reported": reported,
        "counts": counts,
        "errors": errors,
        "items": items,
    }


def _harmonization_status_kind(status):
    return {
        harmonizer.STATUS_HARMONIZED: "ok",
        harmonizer.STATUS_REVIEW: "warn",
        harmonizer.STATUS_NOT_HARMONIZED: "err",
    }.get(status, "info")


def fusion_progress():
    """Return saved fusion configurations and fused-output status."""
    configs = fusion.discover_configs()
    reports = fusion.list_fusion_reports()
    fused = []
    failed = []
    errors = []
    for item in reports:
        report = item.get("report")
        if item.get("error"):
            errors.append(item["fusion_id"] + ": " + str(item["error"]))
            continue
        if not isinstance(report, dict):
            errors.append(item["fusion_id"] + ": missing fusion report")
            continue
        if report.get("status") == fusion.STATUS_FUSED:
            fused.append(item)
        else:
            failed.append(item)
    valid_configs = [item for item in configs if not item.get("errors")]
    return {
        "configs": configs,
        "valid_configs": valid_configs,
        "invalid_configs": [item for item in configs if item.get("errors")],
        "reports": reports,
        "fused": fused,
        "failed": failed,
        "errors": errors,
    }


def safe_fusion_validation(config, documents):
    """Run validation for the UI without allowing a crash to bypass the lock."""
    try:
        return validator.validate_fusion(config, documents)
    except Exception as exc:  # pragma: no cover - defensive UI guard
        return {
            "schema_version": validator.REPORT_SCHEMA_VERSION,
            "validator_version": validator.VALIDATOR_VERSION,
            "overall_status": validator.STATUS_INVALID,
            "config_validation": {"errors": [str(exc)], "warnings": []},
            "prerequisites": [],
            "sources": [],
            "schema_compatibility": {},
            "relationship_validation": {},
            "provenance_validation": {},
            "checks": [],
            "summary": {},
            "errors": ["Validation could not run: " + str(exc)],
            "warnings": [],
            "limitations": [],
        }


def fusion_selected_datasets(config):
    return sorted({
        str(source.get("dataset") or "")
        for source in (config or {}).get("sources", [])
        if source.get("dataset")
    })


def pipeline_stages():
    """Returns a list of (name, kind, label, note)."""
    docs = st.session_state.documents
    missing = [dataset for dataset in SURVEYS if not docs[dataset]]
    if not missing:
        note = str(len(all_docs())) + " document(s) stored"
        acquisition = ("Acquisition", "ok", "Ready", note)
    else:
        acquisition = (
            "Acquisition",
            "warn",
            "Incomplete",
            "Missing: " + ", ".join(missing),
        )

    extracted, total = extraction_progress()
    q_state = quality_progress()
    h_state = harmonization_progress()
    f_state = fusion_progress()
    if total == 0:
        quality_note = ""
    elif q_state["assessed"] == total:
        quality_note = " · all quality-assessed"
    elif q_state["assessed"]:
        quality_note = (
            " · quality assessed: "
            + str(q_state["assessed"])
            + "/"
            + str(total)
        )
    else:
        quality_note = " · quality not run"

    if total == 0:
        extraction = ("Extraction", "pend", "Pending", "No registered PDFs")
    elif extracted == total:
        extraction = (
            "Extraction",
            "ok",
            "Ready",
            str(extracted) + "/" + str(total) + " document(s) extracted" + quality_note,
        )
    elif extracted:
        extraction = (
            "Extraction",
            "warn",
            "In progress",
            str(extracted) + "/" + str(total) + " document(s) extracted" + quality_note,
        )
    else:
        extraction = (
            "Extraction",
            "pend",
            "Ready",
            "Text/table extraction available; not run yet" + quality_note,
        )

    if total == 0:
        harmonization = (
            "Harmonization", "pend", "Pending", "No registered PDFs"
        )
    elif h_state["reported"] == total and not h_state["counts"].get(
        harmonizer.STATUS_NOT_HARMONIZED, 0
    ):
        harmonization = (
            "Harmonization",
            "ok",
            "Ready",
            str(h_state["reported"])
            + "/"
            + str(total)
            + " document(s) have a report · "
            + harmonization_status_text(h_state),
        )
    elif h_state["reported"]:
        harmonization = (
            "Harmonization",
            "warn",
            "In progress",
            str(h_state["reported"])
            + "/"
            + str(total)
            + " document(s) have a report · "
            + harmonization_status_text(h_state),
        )
    else:
        harmonization = (
            "Harmonization",
            "pend",
            "Ready",
            "Mapping configurations available; not run yet",
        )

    validation_report = None
    if f_state["valid_configs"]:
        validation_report = safe_fusion_validation(
            f_state["valid_configs"][0]["config"], all_docs()
        )
    if not f_state["configs"]:
        validation = (
            "Validation",
            "pend",
            "Available",
            "Validator ready; no fusion configuration is present.",
        )
    elif validation_report is None:
        validation = (
            "Validation",
            "warn",
            "Review",
            str(len(f_state["invalid_configs"]))
            + " fusion configuration(s) need correction.",
        )
    elif validation_report.get("overall_status") == validator.STATUS_VALID:
        validation = (
            "Validation",
            "ok",
            "Ready",
            "The first configured fusion passed data validation.",
        )
    elif validation_report.get("overall_status") == validator.STATUS_VALID_WITH_WARNINGS:
        validation = (
            "Validation",
            "warn",
            "Review",
            "Validation passed with warnings; explicit review is required.",
        )
    else:
        validation = (
            "Validation",
            "warn",
            "Rejected",
            "Configured fusion failed validation; no dataset may be written.",
        )

    if f_state["fused"]:
        fusion_stage = (
            "Fusion",
            "ok",
            "Ready",
            str(len(f_state["fused"])) + " fused dataset(s) saved under data/fused/.",
        )
        export = (
            "Export",
            "ok",
            "Ready",
            "Fused CSV and reports are available on the Results screen.",
        )
    elif f_state["failed"] or f_state["errors"]:
        fusion_stage = (
            "Fusion",
            "warn",
            "Review",
            "Saved fusion output has an error or non-fused status.",
        )
        export = ("Export", "lock", "Locked", "Needs a successful fused dataset")
    elif validation_report is not None and validation_report.get(
        "overall_status"
    ) in (validator.STATUS_VALID, validator.STATUS_VALID_WITH_WARNINGS):
        fusion_stage = (
            "Fusion",
            "pend",
            "Pending",
            "Validated but not authorized by a reviewer.",
        )
        export = ("Export", "lock", "Locked", "Needs an authorized fused dataset")
    else:
        fusion_stage = (
            "Fusion",
            "lock",
            "Locked",
            "Needs a validated fusion configuration and human approval.",
        )
        export = ("Export", "lock", "Locked", "Needs a fused dataset")

    return [
        acquisition,
        extraction,
        harmonization,
        validation,
        fusion_stage,
        export,
    ]


def sort_key(doc):
    return (doc["year"] or 0, doc["sub"] or "", doc["name"])


def registry_frame(dataset):
    rows = []
    for doc in sorted(st.session_state.documents[dataset], key=sort_key):
        disk_path_val = doc.get("disk_path", "")
        on_disk = "Yes" if disk_path_val and os.path.isfile(disk_path_val) else "Missing"
        rows.append(
            {
                "File": doc["name"],
                "Period": period_display(doc),
                "Source": doc["method"],
                "PDF quality": doc["pdf_quality"],
                "Status": doc.get("status", "registered"),
                "Size": fmt_size(doc["size"]),
                "On disk": on_disk,
                "Stored at": doc["stored_at"],
                "SHA-256 (first 12)": doc["checksum"][:12],
                "Source URL": doc["source_url"] or "-",
                "Retrieved at": doc["retrieved_at"] or "-",
            }
        )
    return pd.DataFrame(rows)


def staged_frame(dataset, file_list):
    hashes = set(doc["checksum"] for doc in all_docs())
    names = set(doc["name"] for doc in st.session_state.documents[dataset])
    rows = []
    for uploaded in file_list:
        try:
            data = uploaded.getvalue()
        except Exception:
            rows.append(
                {
                    "File": uploaded.name,
                    "Size": "-",
                    "Validation": "Could not read file",
                    "Registry status": "Will be rejected",
                }
            )
            continue
        problem = validate_pdf(data)
        checksum = hashlib.sha256(data).hexdigest()
        if problem:
            validation = "Rejected: " + problem
            status = "Will be rejected"
        else:
            validation = "Valid PDF"
            if checksum in hashes:
                status = "Duplicate - will be skipped"
            elif uploaded.name in names:
                status = "Same name - needs replace option"
            else:
                status = "New"
        rows.append(
            {
                "File": uploaded.name,
                "Size": fmt_size(len(data)),
                "Validation": validation,
                "Registry status": status,
            }
        )
    return pd.DataFrame(rows)


def csv_safe_value(value):
    """Stop spreadsheet programs from running file names as formulas."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def manifest_frame():
    generated = now_str()
    rows = []
    for dataset in SURVEYS:
        for doc in sorted(st.session_state.documents[dataset], key=sort_key):
            rows.append(
                {
                    "record_type": "document",
                    "dataset": dataset,
                    "file": doc["name"],
                    "year": "" if doc["year"] is None else doc["year"],
                    "period": doc["sub"] or "",
                    "source": doc["method"],
                    "source_url": doc["source_url"],
                    "retrieved_at": doc["retrieved_at"],
                    "stored_at": doc["stored_at"],
                    "size_bytes": doc["size"],
                    "sha256": doc["checksum"],
                    "pdf_quality": doc["pdf_quality"],
                    "status": doc.get("status", "registered"),
                    "disk_path": doc.get("disk_path", ""),
                    "rule_kind": "",
                    "rule_name": "",
                    "rule_version": "",
                    "manifest_generated_at": generated,
                    "app_stage": APP_STAGE,
                }
            )
    for item in st.session_state.rule_files:
        rows.append(
            {
                "record_type": "rule_file",
                "dataset": "",
                "file": item["name"],
                "year": "",
                "period": "",
                "source": "Manual upload",
                "source_url": "",
                "retrieved_at": "",
                "stored_at": item["stored_at"],
                "size_bytes": item["size"],
                "sha256": item["checksum"],
                "pdf_quality": "",
                "status": "",
                "disk_path": "",
                "rule_kind": item["kind"],
                "rule_name": item["rule_name"],
                "rule_version": item["rule_version"],
                "manifest_generated_at": generated,
                "app_stage": APP_STAGE,
            }
        )
    frame = pd.DataFrame(rows)
    for column in frame.columns:
        frame[column] = frame[column].apply(csv_safe_value)
    return frame


# ---------- Navigation / method callbacks ----------
def go_to(label):
    st.session_state.nav_page = label


def set_method(method):
    st.session_state.acq_method = method


# =====================================================================
# SCREEN: DOCUMENTS
# =====================================================================
def render_period_tag_inputs(dataset, key_prefix):
    """Year + period inputs. Returns (year, sub, valid, message)."""
    cal = SURVEYS[dataset]["calendar"]
    c1, c2 = st.columns(2)
    year = c1.number_input(
        "Year",
        min_value=1900,
        max_value=2200,
        value=None,
        step=1,
        placeholder="e.g. a reporting year",
        key=key_prefix + "_year",
    )
    sub_in = None
    if cal["type"] == "annual":
        c2.caption("Annual dataset: only the year is needed.")
    elif cal["type"] == "irregular":
        sub_in = c2.text_input("Period label", key=key_prefix + "_sub")
    else:
        sub_in = c2.selectbox(
            "Period",
            period_options(cal),
            index=None,
            placeholder="Choose a period",
            key=key_prefix + "_sub",
        )
    if year is None:
        return None, None, False, "Enter the year."
    sub, error = normalize_sub(dataset, sub_in)
    if error:
        return None, None, False, "Choose the period."
    return int(year), sub, True, ""


def render_uploader(dataset, ver):
    cfg = SURVEYS[dataset]
    docs = st.session_state.documents[dataset]
    with card("up_" + dataset):
        card_title(
            dataset + " reports",
            cfg["full_name"] + " · " + calendar_text(cfg["calendar"]),
        )
        files = st.file_uploader(
            "Drag and drop " + dataset + " PDF(s) here",
            type="pdf",
            accept_multiple_files=True,
            key=dataset.lower() + "_up_" + ver,
        )
        file_list = list(files) if files else []
        if file_list:
            st.dataframe(staged_frame(dataset, file_list), hide_index=True)
            st.caption(
                str(len(file_list))
                + " file(s) selected but NOT saved yet. Stored files are "
                "never replaced unless you tick the box below."
            )

        tag = st.checkbox(
            "Tag these files with a reporting period (recommended)",
            key=dataset.lower() + "_tag_" + ver,
        )
        year = None
        sub = None
        tag_ok = True
        if tag:
            year, sub, tag_ok, message = render_period_tag_inputs(
                dataset, dataset.lower() + "_tagin_" + ver
            )
            if len(file_list) > 1:
                st.warning(
                    "All " + str(len(file_list)) + " selected files will get "
                    "the same period tag. Upload one period at a time, or "
                    "fix the tags afterwards in the registry."
                )
            if not tag_ok:
                st.caption(message + " Or untick the tag box.")
        else:
            st.caption(
                "Untagged files cannot be used for fusion later. You can "
                "tag them afterwards in the registry section."
            )

        replace = False
        if docs:
            replace = st.checkbox(
                "Allow replacing stored " + dataset + " files with the same name",
                key=dataset.lower() + "_rep_" + ver,
            )
        st.button(
            "Add selected " + dataset + " files",
            key=dataset.lower() + "_add_" + ver,
            type="primary",
            disabled=(not file_list) or (not tag_ok),
            on_click=process_uploads,
            args=(dataset, file_list, replace, year, sub),
        )


def render_option_a(ver):
    st.caption(
        "Limits: PDF only, up to "
        + str(MAX_FILE_MB)
        + " MB per file. Nothing is saved until you click an Add button."
    )
    names = list(SURVEYS)
    columns = st.columns(len(names))
    for column, dataset in zip(columns, names):
        with column:
            render_uploader(dataset, ver)


def render_option_b(ver):
    cat = st.session_state.catalogue
    status = cat["status"]
    label, kind_badge, note = ess_status()
    with card("optb"):
        card_title(
            "ESS public report retrieval",
            "Search the approved catalogue of public ESS reports.",
            badge(label, kind_badge),
        )
        if status == "PENDING":
            st.warning(
                "CONNECTION PENDING: the ESS website and its report catalogue "
                "have not been verified. You can set the controls, but no "
                "reports are listed, no availability is claimed, and nothing "
                "is downloaded."
            )
        elif status == "NOT_CHECKED":
            st.info("Catalogue configured. Click 'Check ESS report catalogue'.")
        elif status == "CONNECTED":
            st.success("ESS catalogue connected. " + cat["message"])
        else:
            st.error(status + ": " + cat["message"])

        c1, c2, c3 = st.columns(3)
        years = c1.selectbox(
            "Historical period (years)", [1, 2, 3, 4, 5], index=2, key="b_years"
        )
        latest = c2.number_input(
            "Most recent reporting year",
            min_value=1900,
            max_value=2200,
            value=datetime.now().year,
            step=1,
            key="b_latest",
        )
        datasets = c3.multiselect(
            "Datasets", list(SURVEYS), default=list(SURVEYS), key="b_datasets"
        )
        st.caption(
            "Use the same calendar (Gregorian or Ethiopian) that the ESS "
            "catalogue uses for its reporting years. Expected periods come "
            "from the calendar configuration, which is not yet verified "
            "against real ESS reports."
        )

        if not datasets:
            st.info("Select at least one dataset.")
            return

        years = int(years)
        latest = int(latest)
        expected, notes = expected_periods(datasets, latest, years)
        plan = []
        for dataset in datasets:
            count = len([p for p in expected if p[0] == dataset])
            plan.append(dataset + ": " + str(count))
        st.caption(
            "Retrieval PLAN (not availability): years "
            + str(latest - years + 1)
            + " to "
            + str(latest)
            + " | expected reports - "
            + ", ".join(plan)
        )
        for line in notes:
            st.caption(line)

        st.button(
            "Check ESS report catalogue",
            key="b_check",
            disabled=not connection_configured(),
            on_click=check_catalogue,
        )
        if not connection_configured():
            st.caption(
                "Disabled: set ESS_CATALOGUE_URL and ALLOWED_HOSTS at the top "
                "of app.py only after the ESS site and catalogue are verified."
            )

        if status != "CONNECTED":
            st.info(
                "Available and missing periods and the report list cannot be "
                "shown until the catalogue is connected. No reports are "
                "assumed to exist."
            )
            st.button(
                "Retrieve selected reports",
                key="b_retrieve_off",
                type="primary",
                disabled=True,
                help="Unavailable: ESS connection pending.",
            )
            return

        entries = cat["entries"]
        available = set((e["dataset"], e["year"], e["sub"]) for e in entries)
        missing = [p for p in expected if p not in available]
        n_available = len(expected) - len(missing)

        m1, m2, m3 = st.columns(3)
        m1.markdown(kpi_card("Expected", str(len(expected))), unsafe_allow_html=True)
        m2.markdown(
            kpi_card("Available", str(n_available), accent="green"),
            unsafe_allow_html=True,
        )
        m3.markdown(kpi_card("Missing", str(len(missing))), unsafe_allow_html=True)
        if missing:
            with st.expander("Missing reporting periods"):
                st.write(", ".join(period_label(d, y, s) for d, y, s in missing))

        expected_set = set(expected)
        visible = [
            e for e in entries if (e["dataset"], e["year"], e["sub"]) in expected_set
        ]
        visible.sort(key=lambda e: (e["dataset"], e["year"], e["sub"] or ""))
        if not visible:
            st.info("No catalogue entries match the selected period and datasets.")
            return

        stored_urls = set(doc["source_url"] for doc in all_docs() if doc["source_url"])
        rows = []
        for e in visible:
            rows.append(
                {
                    "Select": False,
                    "Dataset": e["dataset"],
                    "Year": e["year"],
                    "Period": e["sub"] or "-",
                    "Title": e["title"],
                    "Stored": "Yes" if e["url"] in stored_urls else "No",
                    "URL": e["url"],
                }
            )
        st.markdown("**Review the list, then tick the reports to retrieve:**")
        edited = st.data_editor(
            pd.DataFrame(rows),
            hide_index=True,
            disabled=["Dataset", "Year", "Period", "Title", "Stored", "URL"],
            key="b_editor_" + ver,
        )
        flags = edited["Select"].tolist()
        selected = []
        for index, entry in enumerate(visible):
            if flags[index] and entry["url"] not in stored_urls:
                selected.append(entry)
        st.caption(
            str(len(selected))
            + " report(s) selected (already-stored ones are skipped)."
        )
        if st.button(
            "Retrieve selected reports",
            key="b_retrieve",
            type="primary",
            disabled=not selected,
        ):
            retrieve_reports(selected)
            st.rerun()


def render_option_cards():
    method = st.session_state.acq_method
    label, kind_badge, note = ess_status()
    col_a, col_b = st.columns(2)
    with col_a:
        with card("opt_a"):
            card_title(
                "Option A · Manual upload",
                "Drag and drop PDFs from your computer.",
                badge("Available", "ok"),
            )
            st.button(
                "✓ Active" if method == "A" else "Use manual upload",
                key="pick_a",
                type="primary" if method == "A" else "secondary",
                on_click=set_method,
                args=("A",),
            )
    with col_b:
        with card("opt_b"):
            card_title(
                "Option B · ESS public report retrieval",
                "Select a 1 to 5 year period and fetch published reports.",
                badge(label, kind_badge),
            )
            st.button(
                "✓ Active" if method == "B" else "Use ESS retrieval",
                key="pick_b",
                type="primary" if method == "B" else "secondary",
                on_click=set_method,
                args=("B",),
            )


def render_registry():
    rver = str(st.session_state.reg_version)
    docs = st.session_state.documents
    st.markdown(
        '<div class="card-title" style="font-size:1.2rem;margin:8px 0 4px 0;">'
        "Document Registry</div>"
        '<div class="card-sub">Both acquisition methods feed this one registry. '
        "Total size limit: " + str(MAX_TOTAL_MB) + " MB.</div>",
        unsafe_allow_html=True,
    )
    for dataset, cfg in SURVEYS.items():
        count_text = str(len(docs[dataset])) + " of " + str(cfg["max_files"])
        with card("reg_" + dataset):
            card_title(dataset + " reports", cfg["full_name"], badge(count_text, "info"))
            if not docs[dataset]:
                st.markdown(
                    empty_state("📄", "No documents stored", "Nothing in this section yet."),
                    unsafe_allow_html=True,
                )
                continue
            st.dataframe(registry_frame(dataset), hide_index=True)
            ordered = sorted(docs[dataset], key=sort_key)
            with st.expander("Show full SHA-256 values"):
                full = [{"File": d["name"], "SHA-256": d["checksum"]} for d in ordered]
                st.dataframe(pd.DataFrame(full), hide_index=True)
            ids = [d["id"] for d in ordered]
            names = {d["id"]: d["name"] + " (" + period_display(d) + ")" for d in ordered}
            widget_key = "rm_sel_" + dataset + "_" + rver
            st.selectbox(
                "Remove a document",
                ids,
                index=None,
                format_func=lambda x, m=names: m.get(x, x),
                placeholder="Choose a document to remove",
                key=widget_key,
            )
            st.button(
                "Remove selected document",
                key="rm_btn_" + dataset + "_" + rver,
                on_click=remove_selected,
                args=(dataset, widget_key),
                disabled=st.session_state.get(widget_key) is None,
            )


def render_period_editor():
    rver = str(st.session_state.reg_version)
    documents = all_docs()
    with card("period_edit"):
        card_title(
            "Edit a document's period tag",
            "Period tags tell the platform which year and period a report covers.",
        )
        if not documents:
            st.caption("No documents stored yet.")
            return
        ids = [d["id"] for d in documents]
        names = {
            d["id"]: d["dataset"] + " · " + d["name"] + " (" + period_display(d) + ")"
            for d in documents
        }
        selected = st.selectbox(
            "Document",
            ids,
            index=None,
            format_func=lambda x, m=names: m.get(x, x),
            placeholder="Choose a document",
            key="pe_doc_" + rver,
        )
        if selected is None:
            return
        dataset = selected.split("_")[0]
        year, sub, ok, message = render_period_tag_inputs(dataset, "pe_" + rver)
        if not ok:
            st.caption(message)
        st.button(
            "Apply period tag",
            key="pe_apply_" + rver,
            type="primary",
            disabled=not ok,
            on_click=apply_period_edit,
            args=(selected, year, sub),
        )


def render_manifest_card(key):
    with card("manifest_" + key):
        card_title(
            "Registry manifest",
            "A CSV of every stored document and rule file with its SHA-256.",
            badge("Download to keep", "warn"),
        )
        st.warning(PERSISTENCE_NOTE)
        frame = manifest_frame()
        st.download_button(
            "Download manifest (CSV)",
            data=frame.to_csv(index=False),
            file_name="ess_registry_manifest.csv",
            mime="text/csv",
            key="dl_manifest_" + key,
            disabled=frame.empty,
        )
        if frame.empty:
            st.caption("Nothing to export yet.")


def page_documents():
    ver = str(st.session_state.ui_version)
    page_header(
        "Document Acquisition",
        "Choose how to bring official ESS reports into the registry.",
    )
    st.info(
        "Use official, published ESS digital PDFs only. "
        "Do not upload confidential microdata or unpublished drafts."
    )
    if st.session_state.get("registry_error"):
        st.error(
            "Persistent registry unavailable: "
            + st.session_state.registry_error
            + " The app is using the session cache; fix the database before "
            + "relying on restart persistence."
        )
    render_option_cards()
    if st.session_state.acq_method == "A":
        render_option_a(ver)
    else:
        render_option_b(ver)

    render_registry()
    render_period_editor()
    render_manifest_card("docs")

    has_docs = len(all_docs()) > 0
    with st.expander("Danger zone: clear all documents"):
        st.write(
            "Removes every stored report from the registry and deletes its "
            "saved PDF from disk."
        )
        confirm = st.checkbox(
            "I understand this cannot be undone.", key="clear_conf_" + ver
        )
        st.button(
            "Clear all documents",
            key="clear_btn_" + ver,
            disabled=not (confirm and has_docs),
            on_click=clear_all,
        )

    with st.expander("Full activity log"):
        entries = list(reversed(st.session_state.activity_log))
        st.dataframe(pd.DataFrame(entries), hide_index=True)


# =====================================================================
# SCREEN: DASHBOARD
# =====================================================================
def page_dashboard():
    docs = st.session_state.documents
    documents = all_docs()
    total = sum(d["size"] for d in documents)
    percent = round(100 * total / (MAX_TOTAL_MB * 1024 * 1024), 1)
    ess_label, ess_kind, ess_note = ess_status()

    page_header(
        "Executive Overview",
        "Document registry, ESS connection and pipeline status at a glance.",
    )

    columns = st.columns(len(SURVEYS) + 2)
    for index, (dataset, cfg) in enumerate(SURVEYS.items()):
        accent = "green" if index % 2 else "navy"
        columns[index].markdown(
            kpi_card(
                dataset + " reports",
                str(len(docs[dataset])),
                "limit " + str(cfg["max_files"]),
                accent,
            ),
            unsafe_allow_html=True,
        )
    columns[len(SURVEYS)].markdown(
        kpi_card(
            "Total storage",
            fmt_size(total),
            str(percent) + "% of limit · PDFs saved to disk",
        ),
        unsafe_allow_html=True,
    )
    columns[len(SURVEYS) + 1].markdown(
        kpi_card("ESS connection", ess_label, ess_note, "green", True),
        unsafe_allow_html=True,
    )

    stages = pipeline_stages()
    ready = len([s for s in stages if s[1] == "ok"])
    st.write("")
    with card("pipeline"):
        card_title(
            "Pipeline progress",
            "Six-stage workflow. Only genuinely completed stages count.",
            badge(str(ready) + " of 6 ready", "ok" if ready else "pend"),
        )
        st.markdown(stepper_html(stages), unsafe_allow_html=True)
        st.progress(ready / 6)
        st.caption(
            "Acquisition, PDF extraction, quality assessment, harmonization, "
            "validation and configuration-driven fusion are available. Fusion "
            "remains locked by default because no real compatible fusion "
            "configuration is currently supplied."
        )
        q_state = quality_progress()
        if q_state["total"]:
            st.caption(
                "Quality assessment: "
                + str(q_state["assessed"])
                + "/"
                + str(q_state["total"])
                + " document(s) assessed · "
                + quality_status_text(q_state)
            )
        else:
            st.caption(
                "Quality assessment becomes available after a PDF is registered "
                "and extracted."
            )
        h_state = harmonization_progress()
        if h_state["total"]:
            st.caption(
                "Harmonization: "
                + str(h_state["reported"])
                + "/"
                + str(h_state["total"])
                + " document(s) have a report · "
                + harmonization_status_text(h_state)
            )
        else:
            st.caption(
                "Harmonization becomes available after extraction and quality "
                "assessment. CPI and AgSS are processed separately."
            )
        f_state = fusion_progress()
        if f_state["fused"]:
            st.caption(
                "Fusion: "
                + str(len(f_state["fused"]))
                + " saved dataset(s) under data/fused/ · validation reports "
                "and source lineage are available on Results."
            )
        elif f_state["configs"]:
            st.caption(
                "Fusion: "
                + str(len(f_state["valid_configs"]))
                + "/"
                + str(len(f_state["configs"]))
                + " configuration(s) passed static validation. Data checks and "
                "human authorization are required before output."
            )
        else:
            st.caption(
                "Fusion: no configuration is present. The validator and engine "
                "are implemented, but no real CPI-AgSS bridge or safe real "
                "configuration is available, so authorization stays locked."
            )

    st.write("")
    left, right = st.columns([3, 2])
    with left:
        with card("composition"):
            card_title("Registry composition", "Documents by dataset and source.")
            rows = []
            for dataset in SURVEYS:
                items = docs[dataset]
                manual = len([d for d in items if d["method"] == "Manual upload"])
                tagged = len([d for d in items if d["year"] is not None])
                rows.append(
                    {
                        "Dataset": dataset,
                        "Documents": len(items),
                        "Period-tagged": tagged,
                        "Storage": fmt_size(sum(d["size"] for d in items)),
                        "Manual upload": manual,
                        "ESS retrieval": len(items) - manual,
                    }
                )
            st.dataframe(pd.DataFrame(rows), hide_index=True)
            st.button(
                "Manage documents →",
                key="dash_go_docs",
                type="primary",
                on_click=go_to,
                args=(NAV_ITEMS[1],),
            )
        st.write("")
        with card("modules"):
            card_title(
                "Dataset modules",
                "The shared registry is ready. Each dataset will probably "
                "need its own extraction, quality, validation and "
                "harmonization rules.",
            )
            rows = []
            for dataset, cfg in SURVEYS.items():
                rows.append(
                    {
                        "Dataset": dataset,
                        "Registry": "Active",
                        "Extraction": cfg["modules"]["extraction"],
                        "Quality": cfg["modules"].get(
                            "quality", "Not configured"
                        ),
                        "Validation": cfg["modules"]["validation"],
                        "Harmonization": cfg["modules"]["harmonization"],
                        "Fusion": cfg["modules"].get("fusion", "Configuration required"),
                    }
                )
            st.dataframe(pd.DataFrame(rows), hide_index=True)
    with right:
        with card("activity"):
            card_title("Recent activity")
            st.markdown(
                activity_html(st.session_state.activity_log[-8:]),
                unsafe_allow_html=True,
            )

    st.write("")
    with card("platform_status"):
        card_title(
            "Platform status",
            "What exists, what is a placeholder, and what is only planned.",
        )
        st.markdown(feature_table_html(FEATURES), unsafe_allow_html=True)
        st.caption(
            "Implemented means the code is written and checked. PDF storage, "
            "the SQLite registry, extraction, quality assessment and CPI "
            "harmonization were exercised with a real ESS CPI report. "
            "Validation and fusion were exercised with clearly labelled "
            "synthetic fixtures because no documented CPI-AgSS bridge exists "
            "and the March CPI tables contain month-only rows without complete "
            "period keys. No real fused dataset has been produced or claimed. "
            "Extraction and harmonized outputs have not been compared with "
            "official ESS tables."
        )


# =====================================================================
# SCREEN: EXTRACTION
# =====================================================================
EXTRACTION_STATUS_STYLE = {
    "completed": ("Complete", "ok"),
    "completed_with_warnings": ("Complete with warnings", "warn"),
    "failed": ("Failed", "err"),
}


def extraction_status_label(metadata):
    """Return (label, badge kind) for saved extraction metadata."""
    if metadata is None:
        return "Not started", "pend"
    status = str(metadata.get("status") or "")
    return EXTRACTION_STATUS_STYLE.get(status, (status or "Unknown", "info"))


def download_extraction_file(label, path, key, mime="application/octet-stream"):
    """Render a download button for an existing extraction output file."""
    path = str(path or "")
    if not path or not os.path.isfile(path):
        st.caption(label + ": not available.")
        return
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        st.caption(label + ": could not be read (" + str(exc) + ").")
        return
    st.download_button(
        label,
        data=data,
        file_name=os.path.basename(path),
        mime=mime,
        key=key,
    )


def extraction_table_frame(table):
    """Build a preview frame without inventing or renaming headers."""
    rows, error = extractor.read_table_rows(
        table.get("csv_path", ""), max_rows=51
    )
    if error:
        return None, error
    if not rows:
        return None, "The table CSV contains no rows."
    header = [
        "" if cell is None else str(cell)
        for cell in (table.get("header_original") or [])
    ]
    header_clean = [cell.strip() for cell in header]
    if (
        header_clean
        and all(header_clean)
        and len(set(header_clean)) == len(header_clean)
        and len(rows[0]) == len(header)
    ):
        return pd.DataFrame(rows[1:], columns=header), None
    return (
        pd.DataFrame(rows),
        "Header row is incomplete or duplicated; showing raw extracted rows "
        "without renaming headers.",
    )


def page_extraction():
    documents = all_docs()
    page_header(
        "PDF Extraction Workspace",
        "Extract and review real text and tables from registered ESS PDFs.",
    )

    if not documents:
        with card("ext_empty"):
            st.markdown(
                empty_state(
                    "📄",
                    "No registered documents",
                    "Add a PDF on the Documents screen before running extraction.",
                ),
                unsafe_allow_html=True,
            )
        return

    st.info(
        "Extraction uses pdfplumber and preserves the text and tables it "
        "finds. Outputs are saved under data/processed/<document_id>/. "
        "OCR is not implemented; scanned PDFs are reported, not guessed."
    )

    selected_table = None
    left, right = st.columns([1, 2])
    with left:
        with card("ext_src"):
            card_title(
                "1. Source PDF selection",
                "Choose one registered document.",
                badge("pdfplumber", "ok"),
            )
            names = {
                d["id"]: d["dataset"] + " · " + d["name"] for d in documents
            }
            selected_id = st.selectbox(
                "Source document",
                list(names),
                index=None,
                format_func=lambda x, m=names: m.get(x, x),
                placeholder="Choose a registered PDF",
                key="ext_src_sel",
            )
            selected_doc = next(
                (d for d in documents if d["id"] == selected_id), None
            )
            st.caption(str(len(documents)) + " document(s) in the registry.")

            existing = None
            metadata_error = None
            if selected_doc is not None:
                existing, metadata_error = extractor.load_extraction(
                    selected_doc["id"]
                )

            if selected_doc is not None:
                disk_path = selected_doc.get("disk_path", "")
                st.caption(
                    "Period: "
                    + period_display(selected_doc)
                    + " · PDF: "
                    + (disk_path or "missing path")
                )
                if not disk_path or not os.path.isfile(disk_path):
                    st.warning(
                        "The registered PDF path is missing or does not point "
                        "to an existing file. Extraction will report a failure."
                    )
                if metadata_error:
                    st.error(metadata_error)

                button_label = (
                    "Re-run extraction"
                    if existing is not None
                    else "Run extraction"
                )
                if st.button(
                    button_label,
                    key="ext_run_btn",
                    type="primary",
                    disabled=not selected_doc,
                ):
                    try:
                        with st.spinner(
                            "Extracting text and tables from "
                            + selected_doc["name"]
                            + "..."
                        ):
                            result = extractor.extract_document(selected_doc)
                    except Exception as exc:  # keep the UI alive on unexpected errors
                        result = {
                            "status": "failed",
                            "summary": {},
                            "warnings": [],
                            "errors": [
                                "Unexpected extraction error: " + str(exc)
                            ],
                        }

                    summary = result.get("summary", {})
                    detail = (
                        selected_doc["name"]
                        + ": "
                        + str(result.get("status", "unknown"))
                        + " ("
                        + str(summary.get("pages_processed", 0))
                        + " pages, "
                        + str(summary.get("table_count", 0))
                        + " tables, "
                        + str(len(result.get("warnings", [])))
                        + " warnings)"
                    )
                    if result.get("status") == "failed":
                        log_event("EXTRACT_ERROR", detail, "ERROR")
                        first_error = (
                            result.get("errors") or ["Unknown extraction error."]
                        )[0]
                        flash("ERROR", detail + ". " + str(first_error))
                    elif result.get("status") == "completed_with_warnings":
                        log_event("EXTRACT_WARN", detail, "WARN")
                        flash("WARN", detail + ".")
                    else:
                        log_event("EXTRACT", detail)
                        flash("OK", detail + ".")
                    st.rerun()
            else:
                st.caption(
                    "Select a document to inspect or run extraction."
                )

        st.write("")
        with card("ext_status"):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "4. Extraction status",
                "Saved output for the selected document.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.caption("No source document selected.")
            elif existing is None:
                st.caption(
                    "No extraction has been run for this document yet."
                )
            else:
                summary = existing.get("summary", {})
                c1, c2, c3 = st.columns(3)
                c1.metric(
                    "Pages", str(summary.get("pages_processed", 0))
                )
                c2.metric(
                    "Text pages", str(summary.get("pages_with_text", 0))
                )
                c3.metric("Tables", str(summary.get("table_count", 0)))
                st.caption(
                    "Finished: "
                    + str(existing.get("finished_at", "-"))
                    + " · Duration: "
                    + str(existing.get("duration_seconds", "-"))
                    + "s"
                )
                if summary.get("empty_pages"):
                    st.caption(
                        "Empty pages: "
                        + ", ".join(
                            str(n) for n in summary.get("empty_pages", [])
                        )
                    )
                if summary.get("image_only_pages"):
                    st.caption(
                        "Image-only pages: "
                        + ", ".join(
                            str(n)
                            for n in summary.get("image_only_pages", [])
                        )
                    )
                if summary.get("likely_scanned"):
                    st.warning(
                        "This PDF appears to be scanned/image-only. OCR is not "
                        "implemented, so no text was invented."
                    )
                warnings = existing.get("warnings", [])
                errors = existing.get("errors", [])
                if warnings:
                    with st.expander(
                        "Warnings (" + str(len(warnings)) + ")"
                    ):
                        for warning in warnings:
                            st.write("- " + str(warning))
                if errors:
                    with st.expander("Errors (" + str(len(errors)) + ")"):
                        for error in errors:
                            st.write("- " + str(error))

        st.write("")
        with card("ext_all"):
            card_title(
                "Extraction status by document",
                "Saved outputs are read from data/processed/.",
            )
            rows = []
            for doc in documents:
                metadata, error = extractor.load_extraction(doc["id"])
                label, _kind = extraction_status_label(metadata)
                if error:
                    label = "Error"
                rows.append(
                    {
                        "Dataset": doc["dataset"],
                        "File": doc["name"],
                        "Period": period_display(doc),
                        "PDF quality": doc["pdf_quality"],
                        "Extraction": label,
                        "Pages": (
                            "-"
                            if metadata is None
                            else metadata.get("summary", {}).get(
                                "pages_processed", 0
                            )
                        ),
                        "Tables": (
                            "-"
                            if metadata is None
                            else metadata.get("summary", {}).get(
                                "table_count", 0
                            )
                        ),
                    }
                )
            st.dataframe(pd.DataFrame(rows), hide_index=True)

    with right:
        with card("ext_prev"):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "2. Extracted text preview",
                "Page text exactly as extracted from the PDF.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.markdown(
                    placeholder("Select a document to preview its text."),
                    unsafe_allow_html=True,
                )
            elif existing is None:
                st.markdown(
                    placeholder("Run extraction to preview page text."),
                    unsafe_allow_html=True,
                )
            else:
                pages, text_error = extractor.load_text_pages(
                    selected_doc["id"]
                )
                if text_error:
                    st.error(text_error)
                elif not pages:
                    st.info("No page text was saved for this document.")
                else:
                    page_options = {
                        page["page_number"]: page for page in pages
                    }
                    selected_page = st.selectbox(
                        "Page",
                        list(page_options),
                        format_func=lambda number, p=page_options: (
                            "Page "
                            + str(number)
                            + " · "
                            + str(p[number].get("char_count", 0))
                            + " characters"
                        ),
                        key="ext_text_page_" + selected_doc["id"],
                    )
                    page = page_options[selected_page]
                    st.text_area(
                        "Extracted page text",
                        value=page.get("text", ""),
                        height=300,
                        disabled=True,
                        key=(
                            "ext_text_value_"
                            + selected_doc["id"]
                            + "_"
                            + str(selected_page)
                        ),
                    )
                    st.caption(
                        "Words: "
                        + str(page.get("word_count", 0))
                        + " · Lines: "
                        + str(page.get("line_count", 0))
                        + " · Tables on page: "
                        + str(page.get("table_count", 0))
                    )

        st.write("")
        with card("ext_tbl"):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "3. Extracted table preview",
                "Raw values and original header rows are preserved.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.markdown(
                    placeholder("Select a document to preview its tables."),
                    unsafe_allow_html=True,
                )
            elif existing is None:
                st.markdown(
                    placeholder("Run extraction to preview extracted tables."),
                    unsafe_allow_html=True,
                )
            elif not existing.get("tables"):
                st.info(
                    "No tables were detected in this PDF. Text extraction is "
                    "still available above."
                )
            else:
                table_options = {
                    table["global_table_number"]: table
                    for table in existing.get("tables", [])
                }
                selected_table_number = st.selectbox(
                    "Table",
                    list(table_options),
                    format_func=lambda number, t=table_options: (
                        "Page "
                        + str(t[number]["page_number"])
                        + " · Table "
                        + str(t[number]["table_number"])
                        + " · "
                        + str(t[number]["row_count"])
                        + " rows x "
                        + str(t[number]["column_count"])
                        + " columns"
                    ),
                    key="ext_table_sel_" + selected_doc["id"],
                )
                selected_table = table_options[selected_table_number]
                header = [
                    "" if cell is None else str(cell)
                    for cell in (selected_table.get("header_original") or [])
                ]
                st.markdown("**Original extracted header row**")
                st.code(
                    " | ".join(header) if any(cell.strip() for cell in header)
                    else "(empty header row)",
                    language="text",
                )
                frame, frame_note = extraction_table_frame(selected_table)
                if frame_note:
                    st.warning(frame_note)
                if frame is not None:
                    st.dataframe(frame.head(50), hide_index=True)
                    if len(frame) > 50:
                        st.caption(
                            "Showing the first 50 data rows. Download the CSV "
                            "for the complete table."
                        )
                if selected_table.get("warnings"):
                    st.warning(
                        "\n".join(
                            "- " + str(item)
                            for item in selected_table["warnings"]
                        )
                    )
                if not selected_table.get("csv_file"):
                    st.warning(
                        "No CSV was produced for this table; its raw rows are "
                        "preserved in extraction_metadata.json."
                    )

        st.write("")
        with card("ext_ref"):
            status_label, status_kind = extraction_status_label(existing)
            card_title(
                "5. Source page references and output files",
                "Every table keeps its page, table number and original cells.",
                badge(status_label, status_kind),
            )
            if selected_doc is None:
                st.markdown(
                    placeholder("Select a document to see its sources."),
                    unsafe_allow_html=True,
                )
            elif existing is None:
                st.markdown(
                    placeholder("Run extraction to generate output files."),
                    unsafe_allow_html=True,
                )
            else:
                table_rows = [
                    {
                        "Page": table.get("page_number"),
                        "Table": table.get("table_number"),
                        "Rows": table.get("row_count"),
                        "Columns": table.get("column_count"),
                        "Header present": (
                            "No" if table.get("header_is_empty") else "Yes"
                        ),
                        "Possible continuation": (
                            "Yes"
                            if table.get("potential_continuation")
                            else ""
                        ),
                        "CSV": table.get("csv_file") or "not produced",
                    }
                    for table in existing.get("tables", [])
                ]
                if table_rows:
                    st.dataframe(
                        pd.DataFrame(table_rows), hide_index=True
                    )
                else:
                    st.caption("No table references to display.")

                outputs = existing.get("outputs", {})
                st.caption(
                    "Output directory: "
                    + str(outputs.get("output_dir", "not available"))
                )
                download_extraction_file(
                    "Download summary (TXT)",
                    outputs.get("summary_txt", ""),
                    "dl_ext_summary_" + selected_doc["id"],
                    "text/plain",
                )
                download_extraction_file(
                    "Download metadata (JSON)",
                    outputs.get("metadata_json", ""),
                    "dl_ext_meta_" + selected_doc["id"],
                    "application/json",
                )
                download_extraction_file(
                    "Download page text (JSON)",
                    outputs.get("text_json", ""),
                    "dl_ext_text_" + selected_doc["id"],
                    "application/json",
                )
                download_extraction_file(
                    "Download table index (CSV)",
                    outputs.get("table_index_csv", ""),
                    "dl_ext_tidx_" + selected_doc["id"],
                    "text/csv",
                )
                if selected_table is not None:
                    download_extraction_file(
                        "Download selected table (CSV)",
                        selected_table.get("csv_path", ""),
                        "dl_ext_table_" + selected_doc["id"],
                        "text/csv",
                    )

    # ----------------------------------------------------------------
    # 6. Quality Assessment (full-width, below the two-column layout)
    # ----------------------------------------------------------------
    st.write("")
    _render_quality_section(selected_doc)


def _quality_status_kind(status: str) -> str:
    """Map quality overall_status to a badge kind."""
    return {
        "Good": "ok",
        "Needs Review": "warn",
        "Poor": "err",
        "Not Assessable": "pend",
    }.get(status, "info")


def _render_quality_section(selected_doc):
    """Render the quality assessment panel inside the Extraction screen."""
    with card("ext_quality"):
        card_title(
            "6. Data Quality Assessment",
            "Structural checks, completeness, duplicates and data-type "
            "consistency for extracted tables.",
            badge("quality.py", "ok"),
        )

        if selected_doc is None:
            st.markdown(
                placeholder("Select a document to run quality assessment."),
                unsafe_allow_html=True,
            )
            return

        doc_id = selected_doc["id"]

        # Load any existing report
        existing_report, load_err = quality.load_quality_report(doc_id)
        if load_err:
            st.error("Could not load existing quality report: " + load_err)

        # Check extraction state first
        existing_extraction, _ = extractor.load_extraction(doc_id)
        extraction_done = existing_extraction is not None

        col_btn, col_status = st.columns([2, 3])
        with col_btn:
            btn_label = (
                "Re-run quality assessment"
                if existing_report is not None
                else "Run quality assessment"
            )
            run_disabled = not extraction_done
            if st.button(
                btn_label,
                key="quality_run_btn_" + doc_id,
                type="primary",
                disabled=run_disabled,
                help=(
                    "Extraction must be completed before running quality "
                    "assessment."
                    if run_disabled
                    else "Assess quality of extracted tables."
                ),
            ):
                try:
                    with st.spinner(
                        "Assessing quality of " + selected_doc["name"] + "…"
                    ):
                        result = quality.assess_document(doc_id, selected_doc)
                    st.session_state["_quality_result_" + doc_id] = result
                    log_event(
                        "QUALITY",
                        selected_doc["name"]
                        + ": quality assessment complete — "
                        + result.get("overall_status", "unknown"),
                    )
                    flash(
                        "OK",
                        selected_doc["name"]
                        + " quality assessment: "
                        + result.get("overall_status", "unknown"),
                    )
                    st.rerun()
                except Exception as exc:
                    st.error("Quality assessment failed: " + str(exc))

            if not extraction_done:
                st.caption(
                    "⚠ Run extraction on this document first."
                )

        with col_status:
            report = st.session_state.get(
                "_quality_result_" + doc_id, existing_report
            )
            if report is not None:
                overall = report.get("overall_status", "Unknown")
                st.markdown(
                    "**Overall status:** "
                    + badge(overall, _quality_status_kind(overall)),
                    unsafe_allow_html=True,
                )
                qi = report.get("quality_indicators", {})
                comp = qi.get("completeness_pct")
                st.caption(
                    "Completeness: "
                    + (str(comp) + " %" if comp is not None else "N/A")
                    + "  ·  Duplicate rows: "
                    + str(qi.get("duplicate_row_count", 0))
                    + "  ·  Potential duplicates: "
                    + str(qi.get("potential_duplicate_count", 0))
                )
                st.caption(
                    "Structural consistency: "
                    + ("OK" if qi.get("structural_ok") else "Issues found")
                    + "  ·  Data-type issues: "
                    + str(qi.get("dtype_issue_count", 0))
                    + "  ·  Total issues: "
                    + str(qi.get("total_issue_count", 0))
                    + "  ·  Assessed at: "
                    + str(report.get("assessed_at", ""))
                )
                if report.get("write_error"):
                    st.warning(report["write_error"])
                with st.expander("How statuses are assigned"):
                    st.write(report.get("overall_status_formula", ""))
                    st.caption(
                        "Completeness is the total non-missing cell count across "
                        "all assessed tables. It is not an average of table "
                        "percentages and is not a weighted quality score."
                    )
            elif existing_report is None and extraction_done:
                st.caption("No quality report yet. Click 'Run quality assessment'.")
            elif not extraction_done:
                st.caption("Not available — extraction not yet run.")

        # --- Show details if a report is available ---------------------------
        report = st.session_state.get("_quality_result_" + doc_id, existing_report)
        if report is None:
            return

        st.write("")
        # Per-table quality table
        tbl_results = report.get("table_results", [])
        if tbl_results:
            tbl_rows = []
            for t in tbl_results:
                tbl_rows.append({
                    "Page": t.get("page_number", ""),
                    "Table": t.get("table_number", ""),
                    "Rows": t.get("data_row_count", ""),
                    "Cols": t.get("column_count", ""),
                    "Completeness": (
                        str(t.get("completeness_pct")) + " %"
                        if t.get("completeness_pct") is not None
                        else "N/A"
                    ),
                    "Struct OK": "Yes" if t.get("structural_ok") else "No",
                    "Dup rows": t.get("duplicate_row_count", 0),
                    "Potential dup": t.get("potential_duplicate_count", 0),
                    "Type issues": t.get("dtype_issue_count", 0),
                    "Issues": t.get("issue_count", 0),
                    "Status": t.get("overall_status", ""),
                })
            st.markdown("**Per-table quality results**")
            st.dataframe(pd.DataFrame(tbl_rows), hide_index=True)

        # Issue list with severity filter
        all_issues = []
        for t in tbl_results:
            all_issues.extend(t.get("issues", []))
        all_issues.extend(report.get("doc_issues", []))

        if all_issues:
            st.write("")
            st.markdown("**Quality issues**")
            severity_options = ["All", "error", "warning", "info"]
            sev_filter = st.selectbox(
                "Filter by severity",
                severity_options,
                key="quality_sev_filter_" + doc_id,
            )
            filtered = (
                all_issues
                if sev_filter == "All"
                else [i for i in all_issues if i.get("severity") == sev_filter]
            )
            if filtered:
                issue_rows = [
                    {
                        "Severity": iss.get("severity", ""),
                        "Page": (
                            ""
                            if iss.get("page_number") in (None, "")
                            else str(iss.get("page_number"))
                        ),
                        "Table": (
                            ""
                            if iss.get("table_number") in (None, "")
                            else str(iss.get("table_number"))
                        ),
                        "Row reference": iss.get("row_reference", ""),
                        "Column": iss.get("column", ""),
                        "Description": iss.get("description", ""),
                    }
                    for iss in filtered
                ]
                st.dataframe(pd.DataFrame(issue_rows), hide_index=True)
            else:
                st.caption("No issues matching the selected severity.")
        else:
            st.caption("No quality issues were recorded for this document.")

        # Read-only preview of the human-readable summary.
        outputs = report.get("outputs", {})
        summary_path = outputs.get("quality_summary_txt", "")
        if summary_path and os.path.isfile(summary_path):
            try:
                with open(summary_path, "r", encoding="utf-8") as handle:
                    summary_text = handle.read()
                with st.expander("Quality summary preview"):
                    st.text(summary_text)
            except OSError:
                pass

        # Download buttons
        st.write("")
        _download_quality_file(
            "Download quality report (JSON)",
            outputs.get("quality_report_json", ""),
            "dl_qrep_json_" + doc_id,
            "application/json",
        )
        _download_quality_file(
            "Download table quality (CSV)",
            outputs.get("table_quality_csv", ""),
            "dl_qrep_csv_" + doc_id,
            "text/csv",
        )
        _download_quality_file(
            "Download quality summary (TXT)",
            outputs.get("quality_summary_txt", ""),
            "dl_qrep_txt_" + doc_id,
            "text/plain",
        )


def _download_quality_file(label, path, key, mime):
    """Render a quality-report download button if the file exists."""
    if not path or not os.path.isfile(path):
        return
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        st.download_button(
            label,
            data=data,
            file_name=os.path.basename(path),
            mime=mime,
            key=key,
        )
    except OSError:
        pass


# =====================================================================
# SCREEN: HARMONIZATION
# =====================================================================
HARMONIZATION_WORKFLOW_STEPS = [
    ("1. Select source", "Only extracted and quality-assessed documents can run."),
    ("2. Review config", "Inspect column, value, period, unit and classification rules."),
    ("3. Run and review", "Inspect tables, unmatched values, review items and warnings."),
    ("4. Download outputs", "Report, mapping log, summary and per-table CSV files."),
]


def render_rule_files(ver, rver):
    rules = st.session_state.rule_files
    with card("rule_files"):
        card_title(
            "Rule and schema files",
            "Upload mapping rules, harmonization configurations or target schemas.",
            badge("Provisional format", "warn"),
        )
        st.warning(
            "The legacy rule/schema envelope is still provisional and is NOT "
            "an agreed ESS format. Excel was discussed earlier with the "
            "supervisor; JSON is used here only because it is easy to check. "
            "Mapping-rule uploads may instead use the harmonization format "
            "documented in config/harmonization/README.md. Those files are "
            "validated by src/harmonizer.py and can be selected on the "
            "Harmonization screen. Target schemas and legacy envelopes are "
            "only structure-checked; nothing uses them yet. Do not ask "
            "economists to prepare either format until it is agreed."
        )
        kind = st.selectbox("File type", RULE_KINDS, key="rule_kind_" + ver)
        files = st.file_uploader(
            "Select a rule or schema file (JSON)",
            type="json",
            accept_multiple_files=True,
            key="rule_up_" + ver,
        )
        file_list = list(files) if files else []
        st.button(
            "Add selected rule/schema files",
            key="rule_add_" + ver,
            type="primary",
            disabled=not file_list,
            on_click=process_rule_uploads,
            args=(kind, file_list),
        )
        if not rules:
            st.markdown(
                empty_state("🗂️", "No rule or schema files", "None stored yet."),
                unsafe_allow_html=True,
            )
            return
        rows = [
            {
                "Type": r["kind"],
                "File": r["name"],
                "Name": r["rule_name"],
                "Version": r["rule_version"],
                "Mapping v.": r.get("mapping_version", ""),
                "Dataset": r.get("dataset", ""),
                "Items / profiles": r.get("item_count", 0),
                "Stored at": r["stored_at"],
                "SHA-256 (first 12)": r["checksum"][:12],
            }
            for r in rules
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        harmonization_rules = [
            r for r in rules
            if r.get("harmonization") and r.get("payload")
        ]
        if harmonization_rules:
            st.caption(
                "Validated harmonization configurations are available on the "
                "Harmonization screen: "
                + ", ".join(
                    r["name"] + " (" + r.get("dataset", "") + ")"
                    for r in harmonization_rules
                )
                + "."
            )
        config_warnings = [
            (r["name"], warning)
            for r in harmonization_rules
            for warning in r.get("config_warnings", [])
        ]
        if config_warnings:
            with st.expander("Configuration warnings"):
                for rule_name, warning in config_warnings:
                    st.write("- " + rule_name + ": " + warning)
        names = {r["id"]: r["name"] + " (v" + r["rule_version"] + ")" for r in rules}
        widget_key = "rule_rm_sel_" + rver
        st.selectbox(
            "Remove a rule/schema file",
            list(names),
            index=None,
            format_func=lambda x, m=names: m.get(x, x),
            placeholder="Choose a file to remove",
            key=widget_key,
        )
        st.button(
            "Remove selected file",
            key="rule_rm_btn_" + rver,
            on_click=remove_rule_file,
            args=(widget_key,),
            disabled=st.session_state.get(widget_key) is None,
        )


def _harmonization_config_choices(dataset):
    """Return selectable shipped and session-uploaded configs for a dataset."""
    choices = []
    shipped_path = harmonizer.config_path_for_dataset(dataset)
    shipped_config, shipped_errors, shipped_warnings = harmonizer.load_config(
        dataset, shipped_path
    )
    if shipped_config:
        choices.append({
            "key": "shipped:" + str(shipped_path),
            "label": (
                "Shipped configuration · "
                + os.path.basename(str(shipped_path))
                + " · mapping v"
                + str(shipped_config.get("mapping_version", ""))
                + " · "
                + str(len(shipped_config.get("profiles", [])))
                + " profile(s)"
            ),
            "source": "Shipped configuration",
            "config": shipped_config,
            "path": str(shipped_path),
            "warnings": list(shipped_warnings),
        })

    for rule in st.session_state.rule_files:
        if rule.get("kind") != "Mapping rules" or not rule.get("payload"):
            continue
        payload = rule.get("payload") or {}
        if str(payload.get("dataset", "")).casefold() != str(dataset).casefold():
            continue
        choices.append({
            "key": "session:" + rule["id"],
            "label": (
                "Session upload · "
                + rule.get("name", "")
                + " · mapping v"
                + str(payload.get("mapping_version", ""))
                + " · "
                + str(len(payload.get("profiles", [])))
                + " profile(s)"
            ),
            "source": "Session-uploaded configuration",
            "config": payload,
            "path": "",
            "warnings": list(rule.get("config_warnings", [])),
        })
    return choices, shipped_config, shipped_errors, shipped_warnings


def _harmonization_document_state(doc):
    """Load extraction/quality state once for the document selector and panel."""
    extraction, extraction_error = extractor.load_extraction(doc["id"])
    quality_report, quality_error = quality.load_quality_report(doc["id"])
    extraction_label = extraction_status_label(extraction)[0]
    quality_label = (
        str(quality_report.get("overall_status") or "Unknown")
        if quality_report
        else "Not run"
    )
    return {
        "extraction": extraction,
        "extraction_error": extraction_error,
        "extraction_label": extraction_label,
        "quality_report": quality_report,
        "quality_error": quality_error,
        "quality_label": quality_label,
    }


def _harmonized_table_frame(path):
    """Read a harmonized CSV as text so original values are not coerced."""
    if not path or not os.path.isfile(path):
        return None, "The harmonized table CSV is not available."
    try:
        frame = pd.read_csv(
            path,
            dtype=str,
            keep_default_na=False,
            encoding="utf-8",
        )
    except Exception as exc:
        return None, "Could not read the harmonized table: " + str(exc)
    return frame, None


def _harmonization_config_review(config, chosen, doc_id):
    """Render a compact review of the selected mapping configuration."""
    profiles = config.get("profiles", [])
    c1, c2, c3 = st.columns(3)
    c1.metric("Mapping version", str(config.get("mapping_version", "")))
    c2.metric("Profiles", str(len(profiles)))
    c3.metric("Dataset", str(config.get("dataset", "")))
    st.caption(
        "Source: "
        + chosen["source"]
        + (
            " · " + chosen["path"]
            if chosen.get("path")
            else " · session-only upload"
        )
    )
    st.caption(
        "Unmatched values: "
        + str(config.get("unmatched_value_behavior", "blank"))
        + " (values are not invented or copied as equivalent)."
    )
    bridge = config.get("cross_dataset_bridge", {})
    if isinstance(bridge, dict) and bridge:
        if bridge.get("available"):
            st.warning(
                "This configuration declares a cross-dataset bridge. The "
                "harmonizer does not apply bridges automatically; review it "
                "manually before any later fusion step."
            )
        else:
            st.caption(
                "Cross-dataset bridge: not available. CPI and AgSS remain "
                "separate."
            )

    profile_rows = []
    for profile in profiles:
        source_columns = profile.get("source_schema", {}).get("columns", [])
        target_columns = [
            column.get("name", "")
            for column in profile.get("target_schema", {}).get("columns", [])
            if isinstance(column, dict)
        ]
        value_count = sum(
            len(group.get("values", []))
            for group in profile.get("value_mappings", [])
            if isinstance(group, dict)
        )
        profile_rows.append({
            "Profile": profile.get("id", ""),
            "Source columns": ", ".join(str(item) for item in source_columns),
            "Target columns": ", ".join(str(item) for item in target_columns),
            "Column mappings": len(profile.get("column_mappings", [])),
            "Value mappings": value_count,
            "Period rules": len(profile.get("period_rules", [])),
            "Unit rules": len(profile.get("unit_rules", [])),
        })
    if profile_rows:
        st.dataframe(pd.DataFrame(profile_rows), hide_index=True)
    else:
        st.warning(
            "This configuration has no verified table profiles. A run will "
            "leave every extracted table unmatched; no table is guessed."
        )

    warnings = list(chosen.get("warnings", []))
    if warnings:
        st.warning("\n".join("- " + str(item) for item in warnings))
    limitations = config.get("limitations", [])
    if limitations:
        with st.expander("Configuration limitations"):
            for item in limitations:
                st.write("- " + str(item))

    if chosen.get("path"):
        download_extraction_file(
            "Download mapping configuration (JSON)",
            chosen["path"],
            "dl_harm_cfg_" + doc_id,
            "application/json",
        )
    else:
        st.download_button(
            "Download mapping configuration (JSON)",
            data=json.dumps(config, indent=2, ensure_ascii=False).encode("utf-8"),
            file_name=(
                str(config.get("dataset", "dataset")).lower()
                + "_harmonization_config_v"
                + str(config.get("mapping_version", "unknown"))
                + ".json"
            ),
            mime="application/json",
            key="dl_harm_cfg_upload_" + doc_id,
        )


def _render_harmonization_report(report, doc_id):
    """Render saved harmonization outputs, mappings, review items and warnings."""
    status = str(report.get("overall_status") or "Unknown")
    summary = report.get("summary", {})
    outputs = report.get("outputs", {})
    with card("harm_report"):
        card_title(
            "Harmonization report",
            "Saved outputs for the selected document. Unmatched values stay "
            "blank and are listed for review.",
            badge(status, _harmonization_status_kind(status)),
        )
        if report.get("write_error"):
            st.error(report["write_error"])
        if report.get("errors"):
            st.error("\n".join("- " + str(item) for item in report["errors"]))
        if report.get("quality_assessment", {}).get("available") is False:
            st.warning(
                str(
                    report.get("quality_assessment", {}).get(
                        "note", "No quality report is linked."
                    )
                )
            )

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Tables matched", str(summary.get("tables_matched", 0)))
        c2.metric("Rows processed", str(summary.get("rows_processed", 0)))
        c3.metric("Mapped cells", str(summary.get("mapped_cells", 0)))
        c4.metric("Unmatched cells", str(summary.get("unmatched_cells", 0)))
        c5.metric("Review cells", str(summary.get("review_cells", 0)))

        mapping_config = report.get("mapping_config", {})
        st.caption(
            "Configuration: "
            + str(mapping_config.get("name", ""))
            + " · mapping version "
            + str(mapping_config.get("mapping_version", ""))
            + " · dataset "
            + str(report.get("dataset", ""))
        )
        st.caption("Output directory: " + str(outputs.get("output_dir", "")))

        download_cols = st.columns(3)
        with download_cols[0]:
            download_extraction_file(
                "Download report (JSON)",
                outputs.get("harmonization_report_json", ""),
                "dl_harm_report_" + doc_id,
                "application/json",
            )
        with download_cols[1]:
            download_extraction_file(
                "Download mapping log (CSV)",
                outputs.get("mapping_log_csv", ""),
                "dl_harm_log_" + doc_id,
                "text/csv",
            )
        with download_cols[2]:
            download_extraction_file(
                "Download summary (TXT)",
                outputs.get("harmonization_summary_txt", ""),
                "dl_harm_summary_" + doc_id,
                "text/plain",
            )

        table_results = report.get("table_results", [])
        st.write("")
        if table_results:
            table_names = {}
            for result in table_results:
                label = (
                    "Table "
                    + str(result.get("global_table_number", ""))
                    + " · page "
                    + str(result.get("page_number", ""))
                    + " · "
                    + str(result.get("profile_id", ""))
                    + " · "
                    + str(result.get("status", ""))
                )
                table_names[result.get("harmonized_csv", "")] = label
            selected_path = st.selectbox(
                "Harmonized table preview",
                list(table_names),
                format_func=lambda x, m=table_names: m.get(x, x),
                key="harm_table_sel_" + doc_id,
            )
            selected_result = next(
                (
                    result for result in table_results
                    if result.get("harmonized_csv") == selected_path
                ),
                None,
            )
            frame, frame_error = _harmonized_table_frame(selected_path)
            if frame_error:
                st.error(frame_error)
            elif frame is not None:
                st.caption(
                    "Showing the first 100 of "
                    + str(len(frame))
                    + " harmonized row(s). Original source columns are "
                    "prefixed 'original::' beside every standardized column."
                )
                st.dataframe(frame.head(100), hide_index=True)
                if selected_result and selected_result.get("warnings"):
                    st.warning(
                        "\n".join(
                            "- " + str(item)
                            for item in selected_result["warnings"]
                        )
                    )
                download_extraction_file(
                    "Download selected harmonized table (CSV)",
                    selected_path,
                    "dl_harm_table_" + doc_id,
                    "text/csv",
                )
        else:
            st.warning(
                "No table matched a configured profile. The extracted tables "
                "are unchanged and remain available on the Extraction screen."
            )

        st.write("")
        tabs = st.tabs(
            [
                "Mapping log",
                "Unmatched and review items",
                "Skipped tables",
                "Warnings",
                "Configuration and limitations",
            ]
        )
        with tabs[0]:
            log_path = outputs.get("mapping_log_csv", "")
            if not log_path or not os.path.isfile(log_path):
                st.caption("No mapping log was produced.")
            else:
                try:
                    log_frame = pd.read_csv(
                        log_path,
                        dtype=str,
                        keep_default_na=False,
                        encoding="utf-8",
                    )
                except Exception as exc:
                    st.error("Could not read the mapping log: " + str(exc))
                    log_frame = None
                if log_frame is not None:
                    if len(log_frame):
                        statuses = ["All"] + sorted(
                            {
                                str(value)
                                for value in log_frame.get(
                                    "transformation_status", []
                                )
                                if str(value)
                            }
                        )
                        status_filter = st.selectbox(
                            "Filter by transformation status",
                            statuses,
                            key="harm_log_filter_" + doc_id,
                        )
                        shown = log_frame
                        if status_filter != "All":
                            shown = log_frame[
                                log_frame["transformation_status"]
                                == status_filter
                            ]
                        st.caption(
                            str(len(shown))
                            + " mapping-log row(s) match; showing the first "
                            "200."
                        )
                        st.dataframe(shown.head(200), hide_index=True)
                    else:
                        st.caption("The mapping log contains no rows.")
                    download_extraction_file(
                        "Download mapping log (CSV)",
                        log_path,
                        "dl_harm_log_tab_" + doc_id,
                        "text/csv",
                    )

        with tabs[1]:
            unmatched = report.get("unmatched_values", [])
            if unmatched:
                st.markdown("**Unmatched values**")
                st.dataframe(pd.DataFrame(unmatched), hide_index=True)
            else:
                st.success("No unmatched values were recorded.")
            review_items = report.get("review_items", [])
            if review_items:
                st.markdown("**All review items**")
                st.caption(
                    "Review items include unmatched, missing, non-numeric and "
                    "period warnings. Every original value remains preserved "
                    "in its table CSV."
                )
                st.dataframe(
                    pd.DataFrame(review_items).head(200), hide_index=True
                )
            else:
                st.caption("No review items were recorded.")

        with tabs[2]:
            skipped = report.get("skipped_tables", [])
            if skipped:
                st.dataframe(pd.DataFrame(skipped), hide_index=True)
                st.caption(
                    "Skipped tables are left in the extraction output and are "
                    "not harmonized or guessed."
                )
            else:
                st.success("No extracted tables were skipped.")

        with tabs[3]:
            warnings = list(report.get("warnings", []))
            config_warnings = report.get("config_validation", {}).get(
                "warnings", []
            )
            if config_warnings:
                st.markdown("**Configuration warnings**")
                st.write("\n".join("- " + str(item) for item in config_warnings))
            if warnings:
                st.markdown("**Run warnings**")
                st.write("\n".join("- " + str(item) for item in warnings))
            if not warnings and not config_warnings:
                st.success("No warnings were recorded.")

        with tabs[4]:
            st.markdown("**Mapping configuration used**")
            st.json(mapping_config)
            config_validation = report.get("config_validation", {})
            if config_validation:
                st.markdown("**Configuration validation**")
                st.json(config_validation)
            limitations = report.get("limitations", [])
            if limitations:
                st.markdown("**Limitations**")
                for item in limitations:
                    st.write("- " + str(item))


def page_harmonization():
    ver = str(st.session_state.ui_version)
    rver = str(st.session_state.reg_version)
    page_header(
        "Data Harmonization Workspace",
        "Map CPI and AgSS extracted tables separately with documented, "
        "configurable rules.",
    )
    st.info(
        "Harmonization standardizes column names, configured values, explicit "
        "period labels and configured units while preserving every original "
        "value. CPI and AgSS are never joined, forced into one schema, or "
        "treated as equivalent. Unmatched records stay blank and are listed "
        "for review. Harmonized tables feed the later validation step; fusion "
        "is configuration-gated and is not authorized by default."
    )
    step_columns = st.columns(len(HARMONIZATION_WORKFLOW_STEPS))
    for index, (title, text) in enumerate(HARMONIZATION_WORKFLOW_STEPS):
        with step_columns[index]:
            st.markdown("**" + title + "**")
            st.caption(text)
    st.write("")

    documents = all_docs()
    if not documents:
        with card("harm_empty"):
            st.markdown(
                empty_state(
                    "🧩",
                    "No registered documents",
                    "Register and extract a PDF before running harmonization.",
                ),
                unsafe_allow_html=True,
            )
        st.write("")
        render_rule_files(ver, rver)
        return

    doc_states = {
        doc["id"]: _harmonization_document_state(doc) for doc in documents
    }
    selected_doc = None
    with card("harm_src"):
        card_title(
            "1. Source document",
            "Choose a document with extraction and a quality assessment.",
            badge("Separate datasets", "info"),
        )
        names = {}
        for doc in documents:
            state = doc_states[doc["id"]]
            names[doc["id"]] = (
                doc["dataset"]
                + " · "
                + doc["name"]
                + " · extraction: "
                + state["extraction_label"]
                + " · quality: "
                + state["quality_label"]
            )
        selected_id = st.selectbox(
            "Source document",
            list(names),
            index=None,
            format_func=lambda x, m=names: m.get(x, x),
            placeholder="Choose an extracted, quality-assessed document",
            key="harm_src_sel",
        )
        selected_doc = next(
            (doc for doc in documents if doc["id"] == selected_id), None
        )
        if selected_doc is None:
            st.markdown(
                placeholder(
                    "Select a document to review its harmonization prerequisites."
                ),
                unsafe_allow_html=True,
            )
        else:
            state = doc_states[selected_id]
            c1, c2, c3 = st.columns(3)
            c1.metric("Dataset", selected_doc["dataset"])
            c2.metric("Extraction", state["extraction_label"])
            c3.metric("Quality", state["quality_label"])
            st.caption(
                "File: "
                + selected_doc["name"]
                + " · Period: "
                + period_display(selected_doc)
                + " · Document ID: "
                + selected_doc["id"]
            )
            if state["extraction_error"]:
                st.error(state["extraction_error"])
            if state["quality_error"]:
                st.error(state["quality_error"])
            if state["extraction"] is None:
                st.warning(
                    "No extraction output exists. Run extraction on the "
                    "Extraction screen first."
                )
            elif state["extraction"].get("status") not in (
                "completed",
                "completed_with_warnings",
            ):
                st.error(
                    "Extraction status is '"
                    + str(state["extraction"].get("status", "unknown"))
                    + "'. Harmonization cannot run until extraction completes."
                )
            elif state["extraction"].get("status") == "completed_with_warnings":
                st.warning(
                    "Extraction completed with warnings. Review the Extraction "
                    "screen before harmonizing."
                )
            if state["quality_report"] is None:
                st.warning(
                    "No quality report exists. Run quality assessment on the "
                    "Extraction screen before harmonizing."
                )
            else:
                quality_status = str(
                    state["quality_report"].get("overall_status", "Unknown")
                )
                if quality_status in ("Poor", "Not Assessable"):
                    st.warning(
                        "Quality status is '"
                        + quality_status
                        + "'. Harmonization can run, but the source should be "
                        "reviewed before approval."
                    )
                elif quality_status == "Needs Review":
                    st.caption(
                        "Quality status is 'Needs Review'. The report remains "
                        "linked in the harmonization output."
                    )

    if selected_doc is None:
        st.write("")
        render_rule_files(ver, rver)
        return

    state = doc_states[selected_doc["id"]]
    extraction = state["extraction"]
    quality_report = state["quality_report"]
    st.write("")

    choices, _, shipped_errors, shipped_warnings = _harmonization_config_choices(
        selected_doc["dataset"]
    )
    chosen = None
    with card("harm_cfg"):
        card_title(
            "2. Review mapping configuration",
            "The selected file controls column, value, period, unit and "
            "classification mappings.",
            badge("Configuration-driven", "ok"),
        )
        if shipped_errors:
            st.error(
                "The shipped "
                + selected_doc["dataset"]
                + " configuration could not be validated: "
                + "; ".join(shipped_errors)
            )
        if shipped_warnings:
            st.warning("\n".join("- " + str(item) for item in shipped_warnings))
        if not choices:
            st.warning(
                "No validated mapping configuration is available for "
                + selected_doc["dataset"]
                + ". Upload a mapping configuration in the rule-file registry "
                "below, or add the shipped configuration."
            )
        else:
            labels = {choice["key"]: choice["label"] for choice in choices}
            chosen_key = st.selectbox(
                "Mapping configuration",
                list(labels),
                format_func=lambda x, m=labels: m.get(x, x),
                key="harm_cfg_sel_" + selected_doc["id"],
            )
            chosen = next(
                (choice for choice in choices if choice["key"] == chosen_key),
                None,
            )
            if chosen is not None:
                _harmonization_config_review(
                    chosen["config"], chosen, selected_doc["id"]
                )

    st.write("")
    existing_report, existing_report_error = (
        harmonizer.load_harmonization_report(selected_doc["id"])
    )
    if existing_report_error:
        st.error(existing_report_error)
    with card("harm_run"):
        card_title(
            "3. Run harmonization",
            "The extraction files are read-only inputs; a completed run "
            "replaces only the document's harmonized/ output directory.",
            badge("Safe re-run", "info"),
        )
        blockers = []
        if extraction is None:
            blockers.append("Run extraction first.")
        elif extraction.get("status") not in (
            "completed",
            "completed_with_warnings",
        ):
            blockers.append("Extraction must complete successfully first.")
        if quality_report is None:
            blockers.append("Run the quality assessment first.")
        if chosen is None:
            blockers.append("Select a validated mapping configuration.")
        if state["extraction_error"]:
            blockers.append("The extraction metadata could not be read.")
        if state["quality_error"]:
            blockers.append("The quality report could not be read.")
        if blockers:
            st.warning("\n".join("- " + item for item in blockers))
        if chosen is not None and not chosen["config"].get("profiles"):
            st.warning(
                "This configuration has no verified profiles. The run will "
                "produce a report with every table unmatched; no values will "
                "be guessed."
            )
        button_label = (
            "Re-run harmonization"
            if existing_report is not None
            else "Run harmonization"
        )
        can_run = not blockers and chosen is not None
        if st.button(
            button_label,
            key="harm_run_btn_" + selected_doc["id"],
            type="primary",
            disabled=not can_run,
        ):
            try:
                with st.spinner(
                    "Harmonizing "
                    + selected_doc["name"]
                    + " with "
                    + str(chosen["config"].get("name", "the selected config"))
                    + "..."
                ):
                    report = harmonizer.harmonize_document(
                        selected_doc["id"],
                        selected_doc,
                        config=chosen["config"],
                        config_path=chosen["path"] or None,
                    )
            except Exception as exc:
                report = None
                log_event(
                    "HARMONIZE_ERROR",
                    selected_doc["name"] + ": unexpected error: " + str(exc),
                    "ERROR",
                )
                st.error("Unexpected harmonization error: " + str(exc))
            if report is not None:
                st.session_state[
                    "_harmonization_result_" + selected_doc["id"]
                ] = report
                summary = report.get("summary", {})
                status = str(report.get("overall_status", "unknown"))
                detail = (
                    selected_doc["name"]
                    + ": "
                    + status
                    + " ("
                    + str(summary.get("tables_matched", 0))
                    + " table(s) matched, "
                    + str(summary.get("tables_skipped", 0))
                    + " skipped, "
                    + str(summary.get("unmatched_cells", 0))
                    + " unmatched cell(s))"
                )
                if status == harmonizer.STATUS_NOT_HARMONIZED and report.get(
                    "errors"
                ):
                    log_event("HARMONIZE_ERROR", detail, "ERROR")
                    flash("ERROR", detail + ". " + str(report["errors"][0]))
                elif status in (
                    harmonizer.STATUS_NOT_HARMONIZED,
                    harmonizer.STATUS_REVIEW,
                ):
                    log_event("HARMONIZE_WARN", detail, "WARN")
                    flash("WARN", detail + ".")
                else:
                    log_event("HARMONIZE", detail)
                    flash("OK", detail + ".")
                if report.get("write_error"):
                    log_event(
                        "HARMONIZE_ERROR",
                        selected_doc["name"] + ": " + report["write_error"],
                        "ERROR",
                    )
                    flash("ERROR", report["write_error"])
                st.rerun()

    st.write("")
    saved_report, report_load_error = harmonizer.load_harmonization_report(
        selected_doc["id"]
    )
    if report_load_error:
        st.error(report_load_error)
    report = saved_report or st.session_state.get(
        "_harmonization_result_" + selected_doc["id"]
    )
    if report is None:
        with card("harm_report_empty"):
            st.markdown(
                empty_state(
                    "🧾",
                    "No harmonization report yet",
                    "Review the configuration, then run harmonization for this "
                    "document. Outputs will appear here and under "
                    "data/processed/<document_id>/harmonized/.",
                ),
                unsafe_allow_html=True,
            )
    else:
        _render_harmonization_report(report, selected_doc["id"])

    st.write("")
    with card("calendars"):
        card_title(
            "Reporting calendars",
            "How each dataset's periods are modelled in this app. These are "
            "not used to convert calendar dates.",
            badge("Unverified", "warn"),
        )
        rows = []
        for dataset, cfg in SURVEYS.items():
            cal = cfg["calendar"]
            options = period_options(cal)
            rows.append(
                {
                    "Dataset": dataset,
                    "Calendar type": cal["type"],
                    "Periods within a year": ", ".join(options) if options else "-",
                    "Verified against ESS reports": "Yes" if cal["verified"] else "No",
                }
            )
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.caption(
            "These are working assumptions. Season names are labels only; no "
            "month ranges are configured. Period harmonization uses only "
            "explicit labels in the selected mapping configuration. Edit "
            "SURVEYS at the top of app.py once the real calendars are confirmed."
        )
    st.write("")
    render_rule_files(ver, rver)


# =====================================================================
# SCREEN: APPROVAL
# =====================================================================
def page_approval():
    documents = all_docs()
    n_manual = len([d for d in documents if d["method"] == "Manual upload"])
    n_untagged = len([d for d in documents if d["year"] is None])
    extracted, total = extraction_progress()
    page_header(
        "Human Review and Authorization",
        "Every fusion must be reviewed and approved by an economist.",
    )
    f_state = fusion_progress()
    selected_descriptor = None
    selected_config = None
    validation = None
    with card("app_fusion"):
        if not f_state["configs"]:
            card_title(
                "Fusion configuration and validation",
                "No fusion can be validated or authorized until a configuration "
                "is supplied.",
                badge("Locked", "lock"),
            )
            st.info(
                "No fusion configuration is present in config/fusion/. The "
                "validation and fusion engines are implemented, but this "
                "installation does not contain a compatible real fusion."
            )
            st.caption(
                "The March EFY2017 CPI publication has harmonized tables, but "
                "AgSS has no verified extraction or documented "
                "classification/unit/geography/period bridge. Several March CPI "
                "rows also have month-only periods with blank period keys. A real "
                "CPI-AgSS fusion is therefore not authorized."
            )
            st.caption(
                "A future documented configuration can be reviewed using "
                "config/fusion/README.md. It must name its sources, tables, join "
                "keys, join type, expected cardinality and output schema."
            )
        else:
            labels = []
            for index, item in enumerate(f_state["configs"]):
                label = item.get("filename") or ("config_" + str(index + 1) + ".json")
                if item.get("errors"):
                    label += " (invalid)"
                labels.append(label)
            selected_index = st.selectbox(
                "Fusion configuration",
                list(range(len(f_state["configs"]))),
                format_func=lambda index: labels[index],
                key="fusion_config_select",
                help=(
                    "Configurations are read from config/fusion/. The engine "
                    "never infers join keys from matching column names."
                ),
            )
            selected_descriptor = f_state["configs"][selected_index]
            selected_config = selected_descriptor.get("config")
            if selected_config is not None:
                validation = safe_fusion_validation(selected_config, documents)
            status = (
                validation.get("overall_status", validator.STATUS_INVALID)
                if validation is not None
                else validator.STATUS_INVALID
            )
            status_kind = {
                validator.STATUS_VALID: "ok",
                validator.STATUS_VALID_WITH_WARNINGS: "warn",
                validator.STATUS_INVALID: "err",
            }.get(status, "err")
            card_title(
                "Fusion configuration and validation",
                str(selected_descriptor.get("name") or "Unnamed configuration")
                + " · "
                + str(selected_descriptor.get("operation") or "unknown operation")
                + " · version "
                + str(selected_descriptor.get("version") or "unknown"),
                badge(status, status_kind),
            )
            if selected_descriptor.get("errors"):
                st.error("The configuration file is not valid.")
                for message in selected_descriptor["errors"]:
                    st.write("• " + str(message))
            if validation is not None:
                summary = validation.get("summary", {})
                m1, m2, m3, m4, m5 = st.columns(5)
                m1.metric("Sources", summary.get("sources", 0))
                m2.metric("Source rows", summary.get("source_rows", 0))
                m3.metric("Expected output rows", summary.get("expected_output_rows", 0))
                m4.metric("Errors", summary.get("errors", 0))
                m5.metric("Warnings", summary.get("warnings", 0))
                if validation.get("prerequisites"):
                    prereq_rows = []
                    for item in validation["prerequisites"]:
                        prereq_rows.append({
                            "Source": item.get("source_id", ""),
                            "Document": item.get("document_id", ""),
                            "Extraction": "Yes" if item.get("extraction") else "No",
                            "Quality": "Yes" if item.get("quality") else "No",
                            "Harmonization": "Yes" if item.get("harmonization") else "No",
                            "Harmonized table": "Yes" if item.get("harmonized_table") else "No",
                        })
                    st.dataframe(pd.DataFrame(prereq_rows), hide_index=True)
                source_rows = []
                for item in validation.get("sources", []):
                    source_rows.append({
                        "Source": item.get("source_id", ""),
                        "File": item.get("filename", ""),
                        "Dataset": item.get("dataset", ""),
                        "Table profile": item.get("table_profile", ""),
                        "Rows": item.get("row_count", 0),
                        "Quality": item.get("quality_status", ""),
                        "Harmonization": item.get("harmonization_status", ""),
                        "Schema/key status": item.get("status", ""),
                    })
                if source_rows:
                    st.dataframe(pd.DataFrame(source_rows), hide_index=True)
                relationship = validation.get("relationship_validation", {})
                if selected_config.get("operation") == "join":
                    keys = [
                        str(key.get("name")) + " (" + str(key.get("left"))
                        + " = " + str(key.get("right")) + ")"
                        for key in selected_config.get("join_keys", [])
                    ]
                    compatibility_rows = [{
                        "Operation": "join",
                        "Join type": relationship.get("join_type", selected_config.get("join_type", "")),
                        "Join keys": ", ".join(keys) or "not configured",
                        "Expected cardinality": relationship.get(
                            "expected_cardinality",
                            selected_config.get("expected_cardinality", ""),
                        ),
                        "Expected rows": relationship.get("expected_output_rows", ""),
                        "Unmatched left": relationship.get("unmatched_left", ""),
                        "Unmatched right": relationship.get("unmatched_right", ""),
                        "Row multiplication": relationship.get("row_multiplication", ""),
                    }]
                else:
                    compatibility_rows = [{
                        "Operation": "append",
                        "Join type": "not applicable",
                        "Join keys": "not used",
                        "Expected cardinality": "append",
                        "Expected rows": relationship.get("expected_output_rows", ""),
                        "Unmatched left": "not applicable",
                        "Unmatched right": "not applicable",
                        "Row multiplication": "not applicable",
                    }]
                st.dataframe(pd.DataFrame(compatibility_rows), hide_index=True)
                datasets = fusion_selected_datasets(selected_config)
                bridge = selected_config.get("compatibility", {}).get(
                    "cross_dataset_bridge", {}
                )
                if len(datasets) > 1:
                    if isinstance(bridge, dict) and bridge.get("available"):
                        st.warning(
                            "Cross-dataset bridge declared but not statistically "
                            "proven by this validator: "
                            + str(bridge.get("bridge_id", "missing id"))
                            + ". An economist must review it."
                        )
                    else:
                        st.error(
                            "Cross-dataset fusion is rejected: sources use "
                            + ", ".join(datasets)
                            + " and no documented bridge is declared. CPI and "
                            "AgSS are not joined merely because they share "
                            "years, commodities or regions."
                        )
                else:
                    st.caption(
                        "Source compatibility: same dataset ("
                        + (datasets[0] if datasets else "unknown")
                        + "); cross-dataset bridge not required."
                    )
                checks = validation.get("checks", [])
                if checks:
                    with st.expander("All validation checks (" + str(len(checks)) + ")"):
                        check_rows = [{
                            "Severity": item.get("severity", ""),
                            "Category": item.get("category", ""),
                            "Source": item.get("source_id", ""),
                            "Column": item.get("column", ""),
                            "Message": item.get("message", ""),
                        } for item in checks]
                        st.dataframe(pd.DataFrame(check_rows), hide_index=True)
                if validation.get("errors"):
                    st.error(
                        "Validation rejected this fusion. Authorization is "
                        "disabled until every error is resolved."
                    )
                    for message in validation["errors"][:12]:
                        st.write("• " + str(message))
                elif validation.get("warnings"):
                    st.warning(
                        "Validation passed with warnings. Review them before "
                        "authorizing."
                    )
                    for message in validation["warnings"][:12]:
                        st.write("• " + str(message))
                else:
                    st.success(
                        "All configured prerequisite, schema, key, cardinality, "
                        "unmatched-record and provenance checks passed."
                    )
            elif selected_descriptor.get("errors"):
                st.caption("Fix the configuration errors above before validation can run.")
    left, right = st.columns(2)
    with left:
        with card("app_src"):
            card_title("Source document summary")
            c1, c2 = st.columns(2)
            c1.metric("Documents", len(documents))
            c2.metric("Manual / ESS", str(n_manual) + " / " + str(len(documents) - n_manual))
            st.caption(
                ", ".join(
                    d + ": " + str(len(st.session_state.documents[d])) for d in SURVEYS
                )
            )
        st.write("")
        with card("app_check"):
            card_title("Validation checklist")
            has_docs = len(documents) > 0
            tagged = has_docs and n_untagged == 0
            if total == 0:
                extraction_check = "No documents"
            elif extracted == total:
                extraction_check = "Done"
            elif extracted:
                extraction_check = "Partial (" + str(extracted) + "/" + str(total) + ")"
            else:
                extraction_check = "Not run"
            # Saved quality and harmonization reports are loaded once for the
            # whole checklist.
            q_state = quality_progress()
            h_state = harmonization_progress()
            docs_with_quality = q_state["assessed"]
            if not has_docs:
                quality_check = "No documents"
            elif docs_with_quality == 0:
                quality_check = "Not run"
            elif docs_with_quality == len(documents):
                quality_check = "Done"
            else:
                quality_check = (
                    "Partial ("
                    + str(docs_with_quality)
                    + "/"
                    + str(len(documents))
                    + ")"
                )
            if not has_docs:
                harmonization_check = "No documents"
            elif h_state["reported"] == 0:
                harmonization_check = "Not run"
            elif h_state["counts"].get(
                harmonizer.STATUS_NOT_HARMONIZED, 0
            ):
                harmonization_check = (
                    "Review ("
                    + str(h_state["reported"])
                    + "/"
                    + str(len(documents))
                    + " reports)"
                )
            elif h_state["reported"] == len(documents):
                harmonization_check = "Done"
            else:
                harmonization_check = (
                    "Partial ("
                    + str(h_state["reported"])
                    + "/"
                    + str(len(documents))
                    + ")"
                )
            if not h_state["items"]:
                mapping_check = "Not run"
            elif any(
                item["status"] != harmonizer.STATUS_HARMONIZED
                or item.get("unmatched_cells", 0)
                or item.get("review_cells", 0)
                for item in h_state["items"]
            ):
                mapping_check = "Review items"
            else:
                mapping_check = "Done"
            if validation is None:
                validation_check = "Not configured" if not f_state["configs"] else "Not run"
                period_check = "Not run"
            elif validation.get("overall_status") == validator.STATUS_INVALID:
                validation_check = "Failed"
                period_check = "Failed"
            elif validation.get("overall_status") == validator.STATUS_VALID_WITH_WARNINGS:
                validation_check = "Warnings"
                period_check = "Warnings"
            else:
                validation_check = "Passed"
                period_check = "Passed"
            saved_fusion = None
            if selected_config is not None:
                saved_fusion, _ = fusion.load_fusion_report(
                    selected_config.get("fusion_id", "")
                )
            if saved_fusion and saved_fusion.get("status") == fusion.STATUS_FUSED:
                fusion_check = "Saved"
            elif validation is not None and validation.get("overall_status") in (
                validator.STATUS_VALID,
                validator.STATUS_VALID_WITH_WARNINGS,
            ):
                fusion_check = "Ready for authorization"
            elif selected_config is not None:
                fusion_check = "Blocked by validation"
            else:
                fusion_check = "Not authorized"
            selected_datasets = fusion_selected_datasets(selected_config)
            if len(selected_datasets) > 1:
                bridge_info = (selected_config or {}).get("compatibility", {}).get(
                    "cross_dataset_bridge", {}
                )
                bridge_check = (
                    "Declared (review required)"
                    if isinstance(bridge_info, dict) and bridge_info.get("available")
                    else "Rejected: no documented bridge"
                )
            elif selected_datasets:
                bridge_check = "Not required (same dataset)"
            else:
                bridge_check = "Not applicable"
            rows = [
                {"Check": "Source PDFs registered", "Status": "Done" if has_docs else "Incomplete"},
                {"Check": "SHA-256 recorded for each file", "Status": "Done" if has_docs else "Incomplete"},
                {"Check": "Every document has a period tag", "Status": "Done" if tagged else "Incomplete"},
                {"Check": "PDF quality assessed", "Status": quality_check},
                {"Check": "Quality report status", "Status": quality_status_text(q_state)},
                {"Check": "PDF text/tables extracted", "Status": extraction_check},
                {"Check": "Harmonization report", "Status": harmonization_check},
                {"Check": "Mapping reviewed", "Status": mapping_check},
                {"Check": "Fusion validation", "Status": validation_check},
                {"Check": "Fusion authorization/output", "Status": fusion_check},
                {"Check": "CPI-AgSS bridge documented", "Status": bridge_check},
                {"Check": "Regions and periods compatible", "Status": period_check},
            ]
            st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.write("")
        with card("app_map"):
            if not h_state["items"]:
                mapping_badge = badge("Not run", "pend")
            elif mapping_check == "Review items":
                mapping_badge = badge("Review items", "warn")
            else:
                mapping_badge = badge("Ready", "ok")
            card_title(
                "Mapping review",
                "Saved harmonization reports and their mapping versions.",
                mapping_badge,
            )
            if not h_state["items"]:
                st.markdown(
                    placeholder(
                        "No harmonization reports exist yet. Run harmonization "
                        "on the Harmonization screen."
                    ),
                    unsafe_allow_html=True,
                )
            else:
                mapping_rows = [
                    {
                        "File": item["filename"],
                        "Dataset": item["dataset"],
                        "Status": item["status"],
                        "Tables matched": item["tables_matched"],
                        "Tables skipped": item["tables_skipped"],
                        "Unmatched cells": item["unmatched_cells"],
                        "Review cells": item["review_cells"],
                        "Mapping v.": item["mapping_version"],
                    }
                    for item in h_state["items"]
                ]
                st.dataframe(pd.DataFrame(mapping_rows), hide_index=True)
                if mapping_check == "Review items":
                    st.warning(
                        "Review the Harmonization screen for unmatched values, "
                        "review items and warnings before approval."
                    )
                else:
                    st.success(
                        "Saved mappings processed without unmatched values or "
                        "review items. Validation is still required."
                    )
    with right:
        with card("app_unm"):
            unmatched_total = sum(
                item["unmatched_cells"] for item in h_state["items"]
            )
            review_total = sum(
                item["review_cells"] for item in h_state["items"]
            )
            if not h_state["items"]:
                unmatched_badge = badge("Not run", "pend")
            elif unmatched_total or review_total:
                unmatched_badge = badge("Review items", "warn")
            else:
                unmatched_badge = badge("Clear", "ok")
            card_title(
                "Unmatched records summary",
                "Counts are taken from saved harmonization reports.",
                unmatched_badge,
            )
            if not h_state["items"]:
                st.markdown(
                    empty_state(
                        "🔎",
                        "No harmonization reports",
                        "Run harmonization on the Harmonization screen to see "
                        "unmatched values. Extraction alone cannot answer which "
                        "records match.",
                    ),
                    unsafe_allow_html=True,
                )
            elif not unmatched_total and not review_total:
                st.success(
                    "No unmatched values or review items are recorded in the "
                    "saved harmonization reports."
                )
            else:
                unmatched_rows = [
                    {
                        "File": item["filename"],
                        "Dataset": item["dataset"],
                        "Unmatched cells": item["unmatched_cells"],
                        "Review cells": item["review_cells"],
                        "Status": item["status"],
                    }
                    for item in h_state["items"]
                    if item["unmatched_cells"] or item["review_cells"]
                ]
                st.dataframe(pd.DataFrame(unmatched_rows), hide_index=True)
                st.caption(
                    "Unmatched values remain blank and are never copied as "
                    "equivalent or guessed. Open the Harmonization screen to "
                    "inspect each value and its mapping rule."
                )
            if validation is not None:
                summary = validation.get("summary", {})
                st.caption(
                    "Fusion validation unmatched records: left="
                    + str(summary.get("unmatched_left", 0))
                    + ", right="
                    + str(summary.get("unmatched_right", 0))
                    + ". These are checked again before any output is written."
                )
        st.write("")
        with card("app_prov"):
            card_title("Provenance information")
            if documents:
                frames = [registry_frame(d) for d in SURVEYS if st.session_state.documents[d]]
                frame = pd.concat(frames, ignore_index=True)
                st.dataframe(
                    frame[["File", "Period", "Source", "Source URL", "Retrieved at", "SHA-256 (first 12)"]],
                    hide_index=True,
                )
            else:
                st.caption("No documents registered yet.")
        st.write("")
        with card("app_status"):
            can_authorize = bool(
                selected_config is not None
                and validation is not None
                and validation.get("overall_status") in (
                    validator.STATUS_VALID,
                    validator.STATUS_VALID_WITH_WARNINGS,
                )
            )
            if not f_state["configs"]:
                card_title("Approval status", "", badge("Locked", "lock"))
                st.caption(
                    "Authorization remains disabled because no fusion "
                    "configuration is present. Validation cannot invent a "
                    "statistical relationship or a CPI-AgSS bridge."
                )
                reviewed = False
                justified = False
            elif not can_authorize:
                card_title("Approval status", "", badge("Blocked", "err"))
                st.caption(
                    "Authorization is disabled because validation found errors "
                    "or no source tables could be resolved. Resolve the errors "
                    "shown above; warnings alone still require explicit review."
                )
                reviewed = False
                justified = False
            else:
                status_label = validation.get("overall_status", "")
                card_title(
                    "Approval status",
                    "Checks passed. An economist must still confirm the "
                    "statistical justification.",
                    badge(status_label, "warn" if validation.get("warnings") else "ok"),
                )
                reviewed = st.checkbox(
                    "I reviewed the prerequisites, source compatibility and "
                    "validation report.",
                    key="approval_reviewed_" + str(selected_config.get("fusion_id", "")),
                )
                justified = st.checkbox(
                    "I confirm that the configured join/append is statistically "
                    "justified for the stated purpose.",
                    key="approval_justified_" + str(selected_config.get("fusion_id", "")),
                )
                st.caption(
                    "The fused output will be written only on authorization. "
                    "A rejected operation writes no dataset."
                )
            authorize_disabled = not can_authorize or not reviewed or not justified
            authorize_help = (
                "Stays disabled until validation passes, the fusion is "
                "statistically justified, and an economist confirms the review."
            )
            if st.button(
                "Authorize Fusion",
                key="authorize_fusion",
                type="primary",
                disabled=authorize_disabled,
                help=authorize_help,
            ):
                try:
                    result = fusion.fuse(
                        selected_config,
                        documents,
                        config_path=selected_descriptor.get("path"),
                    )
                except Exception as exc:  # pragma: no cover - defensive UI guard
                    log_event("FUSION_ERROR", str(exc), "ERROR")
                    flash("ERROR", "Fusion could not run: " + str(exc))
                    st.rerun()
                if result.get("status") == fusion.STATUS_FUSED:
                    log_event(
                        "FUSION",
                        "Authorized and wrote fused output "
                        + str(result.get("fusion_id"))
                        + " ("
                        + str(result.get("summary", {}).get("output_rows", 0))
                        + " rows).",
                    )
                    flash(
                        "OK",
                        "Fusion authorized and saved under data/fused/"
                        + str(result.get("fusion_id")) + "/.",
                    )
                    st.rerun()
                else:
                    details = result.get("errors") or [
                        "Fusion was rejected without a dataset."
                    ]
                    log_event(
                        "FUSION_REJECTED",
                        " ".join(str(item) for item in details[:2]),
                        "ERROR",
                    )
                    flash("ERROR", details[0])
                    st.rerun()
            if selected_config is not None:
                saved, saved_error = fusion.load_fusion_report(
                    selected_config.get("fusion_id", "")
                )
                if saved_error:
                    st.caption("Saved fusion report error: " + str(saved_error))
                elif saved and saved.get("status") == fusion.STATUS_FUSED:
                    st.caption(
                        "Saved fused dataset: "
                        + str(saved.get("summary", {}).get("output_rows", 0))
                        + " row(s); open Results for the preview and downloads."
                    )


# =====================================================================
# SCREEN: RESULTS
# =====================================================================
def page_results():
    page_header(
        "Results and Export",
        "Only actual saved fusion outputs are listed here. Nothing here is "
        "official ESS data.",
    )
    f_state = fusion_progress()
    reports = f_state["fused"]
    if not reports:
        if f_state["failed"] or f_state["errors"]:
            st.warning(
                "Some saved fusion report directories are unreadable or did "
                "not complete successfully. They are not shown as fused "
                "datasets."
            )
        with card("res_empty"):
            card_title(
                "Fused datasets",
                "The Results screen only displays real datasets saved under "
                "data/fused/.",
                badge("No outputs", "lock"),
            )
            st.markdown(
                empty_state(
                    "📭",
                    "No fused dataset exists",
                    "No fusion configuration has been validated and authorized, "
                    "so there is nothing to preview or download. The earlier "
                    "demonstration table has been removed to avoid presenting "
                    "fabricated data as a result.",
                ),
                unsafe_allow_html=True,
            )
            st.caption(
                "Current real-data limitation: AgSS has no verified extraction "
                "or documented CPI-AgSS mapping, and the March CPI harmonized "
                "tables contain month-only rows with blank period keys. No real "
                "fusion is authorized or claimed. Technical fusion tests use "
                "clearly labelled synthetic fixtures only."
            )
            st.caption(
                "A future configuration must be placed in config/fusion/ and "
                "reviewed on the Approval screen."
            )
    else:
        labels = []
        for item in reports:
            report = item.get("report") or {}
            status = report.get("status") or ("Unreadable" if item.get("error") else "Unknown")
            labels.append(str(item.get("fusion_id")) + " · " + str(status))
        selected_index = st.selectbox(
            "Saved fused dataset",
            list(range(len(reports))),
            format_func=lambda index: labels[index],
            key="fusion_result_select",
        )
        selected = reports[selected_index]
        report = selected.get("report")
        if selected.get("error"):
            st.error("Could not read saved fusion report: " + str(selected["error"]))
        elif not isinstance(report, dict):
            st.error("The saved fusion report is missing or unreadable.")
        else:
            status = report.get("status", "")
            status_kind = "ok" if status == fusion.STATUS_FUSED else "err"
            summary = report.get("summary", {})
            config = report.get("config", {})
            with card("res_summary"):
                card_title(
                    "Fusion summary",
                    str(config.get("name") or report.get("fusion_id") or ""),
                    badge(status, status_kind),
                )
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Output rows", summary.get("output_rows", 0))
                m2.metric("Source rows", summary.get("source_rows", 0))
                m3.metric("Lineage rows", summary.get("lineage_rows", 0))
                m4.metric(
                    "Unmatched (L/R)",
                    str(summary.get("unmatched_left", 0))
                    + " / "
                    + str(summary.get("unmatched_right", 0)),
                )
                st.caption(
                    "Operation: "
                    + str(report.get("operation", ""))
                    + " · Config version: "
                    + str(config.get("version", ""))
                    + " · Engine version: "
                    + str(report.get("fusion_version", ""))
                    + " · Output SHA-256: "
                    + str(report.get("output_sha256", ""))[:16]
                )
                st.caption(
                    "Configuration: "
                    + str(config.get("path", ""))
                    + " · Config SHA-256: "
                    + str(config.get("sha256", ""))[:16]
                )
                if summary.get("row_multiplication"):
                    st.error(
                        "The saved report flags row multiplication. Do not use "
                        "this output without investigation."
                    )

            outputs = report.get("outputs", {})
            dataset_path = outputs.get("fused_dataset_csv", "")
            if dataset_path and os.path.isfile(dataset_path):
                with card("res_preview"):
                    card_title(
                        "Fused dataset preview",
                        "First 100 rows, read directly from the saved CSV.",
                        badge("Saved CSV", "ok"),
                    )
                    try:
                        frame = pd.read_csv(dataset_path, dtype=str, nrows=100)
                        st.dataframe(frame, hide_index=True)
                        st.caption(
                            "Preview rows: "
                            + str(len(frame))
                            + " · Columns: "
                            + str(len(frame.columns))
                            + ". Use the download button below for the full file."
                        )
                    except (OSError, ValueError, pd.errors.ParserError) as exc:
                        st.error("Could not preview fused_dataset.csv: " + str(exc))
            else:
                st.warning("The saved fused_dataset.csv is missing; no preview is available.")

            st.write("")
            left, right = st.columns([3, 2])
            with left:
                with card("res_lineage"):
                    card_title(
                        "Source lineage",
                        "One row per contributing source record, including "
                        "unmatched-side markers.",
                        badge("Lineage", "info"),
                    )
                    lineage_path = outputs.get("source_lineage_csv", "")
                    if lineage_path and os.path.isfile(lineage_path):
                        try:
                            lineage = pd.read_csv(lineage_path, dtype=str)
                            st.dataframe(lineage, hide_index=True)
                            st.caption(
                                "Lineage rows: " + str(len(lineage))
                                + " · Columns: " + str(len(lineage.columns))
                            )
                        except (OSError, ValueError, pd.errors.ParserError) as exc:
                            st.error("Could not preview source_lineage.csv: " + str(exc))
                    else:
                        st.warning("source_lineage.csv is missing.")
                st.write("")
                with card("res_sources"):
                    card_title("Source documents and hashes")
                    source_rows = []
                    for item in report.get("source_hashes", []):
                        source_rows.append({
                            "Source": item.get("source_id", ""),
                            "Document": item.get("document_id", ""),
                            "Table profile": item.get("table_profile", ""),
                            "Mapping version": item.get("mapping_version", ""),
                            "Harmonized CSV SHA-256": str(item.get("sha256", ""))[:16],
                        })
                    if source_rows:
                        st.dataframe(pd.DataFrame(source_rows), hide_index=True)
                    else:
                        st.caption("No source hash records are present.")
            with right:
                with card("res_validation"):
                    card_title(
                        "Validation summary",
                        "The validation report was written with this fusion.",
                        badge(
                            str(report.get("validation_summary", {}).get(
                                "overall_status", "Unknown"
                            )),
                            "ok"
                            if report.get("validation_summary", {}).get(
                                "overall_status"
                            ) == validator.STATUS_VALID
                            else "warn",
                        ),
                    )
                    validation_path = outputs.get("validation_report_json", "")
                    validation_payload = report.get("validation")
                    if validation_path and os.path.isfile(validation_path):
                        try:
                            validation_payload = json.loads(
                                pathlib.Path(validation_path).read_text(encoding="utf-8")
                            )
                        except (OSError, ValueError) as exc:
                            st.warning("Could not read validation_report.json: " + str(exc))
                    if isinstance(validation_payload, dict):
                        v_summary = validation_payload.get("summary", {})
                        st.metric("Errors", v_summary.get("errors", 0))
                        st.metric("Warnings", v_summary.get("warnings", 0))
                        for message in validation_payload.get("errors", [])[:8]:
                            st.error(str(message))
                        for message in validation_payload.get("warnings", [])[:8]:
                            st.warning(str(message))
                        checks = validation_payload.get("checks", [])
                        if checks:
                            with st.expander(
                                "Validation checks (" + str(len(checks)) + ")"
                            ):
                                check_rows = [{
                                    "Severity": item.get("severity", ""),
                                    "Category": item.get("category", ""),
                                    "Source": item.get("source_id", ""),
                                    "Column": item.get("column", ""),
                                    "Message": item.get("message", ""),
                                } for item in checks]
                                st.dataframe(pd.DataFrame(check_rows), hide_index=True)
                    else:
                        st.caption("No validation details are available.")

            st.write("")
            with card("res_downloads"):
                card_title(
                    "Downloads",
                    "Actual files from this saved fusion only.",
                    badge("Saved files", "ok"),
                )
                download_cols = st.columns(3)
                with download_cols[0]:
                    download_extraction_file(
                        "Download fused_dataset.csv",
                        outputs.get("fused_dataset_csv", ""),
                        "dl_fused_dataset_" + str(selected.get("fusion_id")),
                        "text/csv",
                    )
                    download_extraction_file(
                        "Download source_lineage.csv",
                        outputs.get("source_lineage_csv", ""),
                        "dl_lineage_" + str(selected.get("fusion_id")),
                        "text/csv",
                    )
                with download_cols[1]:
                    download_extraction_file(
                        "Download fusion_report.json",
                        outputs.get("fusion_report_json", ""),
                        "dl_fusion_report_" + str(selected.get("fusion_id")),
                        "application/json",
                    )
                    download_extraction_file(
                        "Download validation_report.json",
                        outputs.get("validation_report_json", ""),
                        "dl_validation_report_" + str(selected.get("fusion_id")),
                        "application/json",
                    )
                with download_cols[2]:
                    download_extraction_file(
                        "Download fusion_summary.txt",
                        outputs.get("fusion_summary_txt", ""),
                        "dl_fusion_summary_" + str(selected.get("fusion_id")),
                        "text/plain",
                    )

    st.write("")
    with card("res_plog"):
        card_title(
            "Processing log",
            "Session activity log. Fused outputs are stored on disk, not only "
            "in this log.",
            badge("Session log", "info"),
        )
        log_frame = pd.DataFrame(st.session_state.activity_log)
        st.download_button(
            "Download session log (CSV)",
            data=log_frame.to_csv(index=False),
            file_name="ess_session_activity_log.csv",
            mime="text/csv",
            key="dl_log",
        )

    st.write("")
    render_manifest_card("results")


# =====================================================================
# MAIN
# =====================================================================
init_state()
st.markdown(CSS, unsafe_allow_html=True)
render_header()

with st.container(key="nav"):
    page = st.radio(
        "Navigation",
        NAV_ITEMS,
        horizontal=True,
        label_visibility="collapsed",
        key="nav_page",
    )

show_flash()

PAGE_FUNCTIONS = {
    NAV_ITEMS[0]: page_dashboard,
    NAV_ITEMS[1]: page_documents,
    NAV_ITEMS[2]: page_extraction,
    NAV_ITEMS[3]: page_harmonization,
    NAV_ITEMS[4]: page_approval,
    NAV_ITEMS[5]: page_results,
}
PAGE_FUNCTIONS[page]()

st.caption("ESS Data Fusion Prototype | " + APP_STAGE + " | Not official ESS statistics")