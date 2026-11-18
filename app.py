import hashlib
import html as html_lib
import json
import os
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

# =====================================================================
# SETTINGS
# =====================================================================
MAX_FILE_MB = 25
MAX_TOTAL_MB = 500
MAX_RULE_FILE_MB = 2
MAX_LOG_ENTRIES = 300
DOWNLOAD_TIMEOUT_SEC = 30
APP_STAGE = "Stage 1 - platform foundation"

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
            "validation": "Not implemented",
            "harmonization": "Not implemented",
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
            "validation": "Not implemented",
            "harmonization": "Not implemented",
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
    ("PDF quality assessment", "placeholder",
     "Field exists and shows 'Not assessed'. No detection yet."),
    ("PDF text and table extraction", "implemented",
     "Real pdfplumber extraction. Text and table artefacts are saved under "
     "data/processed/<document_id>/. No OCR."),
    ("Harmonization", "placeholder", "Screen only."),
    ("Human approval workflow", "placeholder",
     "The Authorize button is disabled."),
    ("Validation checks", "planned", "Not started."),
    ("Same-domain and cross-domain fusion", "planned", "Not started."),
    ("Fused dataset, data dictionary and validation report", "planned",
     "Not started."),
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
    "under data/processed/<document_id>/. All three survive a page refresh or "
    "server restart. The activity log and rule-file registry remain "
    "session-only. The manifest is a portable provenance export, not a backup "
    "of the SQLite database."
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
        '</div><div class="stage-pill">STAGE 1 · PROTOTYPE · INTERNAL REVIEW</div></div>',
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
    """PLACEHOLDER. Real digital/scanned/mixed detection is not built yet."""
    return "Not assessed"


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
def validate_rule_file(data):
    """Returns (info, error). info has name, version, count."""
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
    info, error = validate_rule_file(data)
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
    if total == 0:
        extraction = ("Extraction", "pend", "Pending", "No registered PDFs")
    elif extracted == total:
        extraction = (
            "Extraction",
            "ok",
            "Ready",
            str(extracted) + "/" + str(total) + " document(s) extracted",
        )
    elif extracted:
        extraction = (
            "Extraction",
            "warn",
            "In progress",
            str(extracted) + "/" + str(total) + " document(s) extracted",
        )
    else:
        extraction = (
            "Extraction",
            "pend",
            "Ready",
            "Text/table extraction available; not run yet",
        )

    return [
        acquisition,
        extraction,
        ("Harmonization", "pend", "Pending", "Not implemented yet"),
        ("Validation", "pend", "Pending", "Not implemented yet"),
        ("Fusion", "lock", "Locked", "Needs approved validation"),
        ("Export", "lock", "Locked", "Needs a fused dataset"),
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
            "Acquisition and PDF extraction are available. Harmonization, "
            "validation and fusion are not implemented."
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
                "need its own extraction, validation and harmonization rules.",
            )
            rows = []
            for dataset, cfg in SURVEYS.items():
                rows.append(
                    {
                        "Dataset": dataset,
                        "Registry": "Active",
                        "Extraction": cfg["modules"]["extraction"],
                        "Validation": cfg["modules"]["validation"],
                        "Harmonization": cfg["modules"]["harmonization"],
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
            "Implemented means the code is written and checked on synthetic "
            "test data, except PDF storage, the SQLite registry, and a "
            "read-only extraction smoke check which were also exercised with "
            "real ESS CPI reports. Extraction outputs have not been compared "
            "with the official ESS tables, and analytical features remain "
            "unimplemented."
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


# =====================================================================
# SCREEN: HARMONIZATION
# =====================================================================
HARMONIZATION_ITEMS = [
    ("Variable mapping", "Map item names to a common classification."),
    ("Geographic harmonization", "Standardize region names across reports."),
    ("Reporting-period alignment", "Align periods between datasets."),
    ("Unit compatibility", "Check that units and scales are comparable."),
    ("Matching-key validation", "Check which dimensions two datasets share."),
    ("Compatibility results", "Overlap checks between the sources."),
]


def render_rule_files(ver, rver):
    rules = st.session_state.rule_files
    with card("rule_files"):
        card_title(
            "Rule and schema files",
            "Upload mapping-rule or target-schema files for later stages.",
            badge("Provisional format", "warn"),
        )
        st.warning(
            "The file format is NOT agreed. Excel was discussed earlier with "
            "the supervisor; JSON is used here only because it is easy to "
            "check. This screen checks the file structure only. It does not "
            "check what the rules mean, and nothing uses these files yet. "
            "Economists should not be asked to prepare these files until the "
            "format is agreed. Expected structure: a JSON object with a text "
            "'name', a text 'version' and a list 'items'."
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
                "Items": r["item_count"],
                "Stored at": r["stored_at"],
                "SHA-256 (first 12)": r["checksum"][:12],
            }
            for r in rules
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True)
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


def page_harmonization():
    ver = str(st.session_state.ui_version)
    rver = str(st.session_state.reg_version)
    page_header(
        "Data Compatibility Workspace",
        "Prepare datasets so they can be combined safely.",
    )
    st.warning(
        "Placeholder: the six harmonization sections below are not "
        "implemented. Only the calendar table and the rule-file registry "
        "further down are real."
    )
    for row_start in (0, 3):
        columns = st.columns(3)
        for offset in range(3):
            index = row_start + offset
            title, text = HARMONIZATION_ITEMS[index]
            with columns[offset]:
                with card("harm_" + str(index)):
                    card_title(title, text, badge("Placeholder", "pend"))
                    st.markdown(placeholder("Not available yet"), unsafe_allow_html=True)
        st.write("")

    with card("calendars"):
        card_title(
            "Reporting calendars",
            "How each dataset's periods are modelled in this app.",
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
            "month ranges are configured. Edit SURVEYS at the top of app.py "
            "once the real calendars are confirmed."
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
            rows = [
                {"Check": "Source PDFs registered", "Status": "Done" if has_docs else "Incomplete"},
                {"Check": "SHA-256 recorded for each file", "Status": "Done" if has_docs else "Incomplete"},
                {"Check": "Every document has a period tag", "Status": "Done" if tagged else "Incomplete"},
                {"Check": "PDF quality assessed", "Status": "Not run"},
                {"Check": "PDF text/tables extracted", "Status": extraction_check},
                {"Check": "Regions and periods compatible", "Status": "Not run"},
                {"Check": "Mapping reviewed", "Status": "Not run"},
            ]
            st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.write("")
        with card("app_map"):
            card_title("Mapping review", "", badge("Placeholder", "pend"))
            st.markdown(placeholder("No mappings exist yet."), unsafe_allow_html=True)
    with right:
        with card("app_unm"):
            card_title("Unmatched records summary", "", badge("Placeholder", "pend"))
            st.markdown(
                empty_state(
                    "🔎",
                    "Nothing to compare",
                    "Extraction is available on the Extraction screen; "
                    "harmonization and validation are not implemented.",
                ),
                unsafe_allow_html=True,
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
            card_title("Approval status", "", badge("Locked", "lock"))
            st.caption(
                "Authorization stays disabled until harmonization is implemented "
                "and validation is complete."
            )
            st.button(
                "Authorize Fusion",
                key="authorize_fusion",
                type="primary",
                disabled=True,
                help=(
                    "Stays disabled until harmonization is implemented and "
                    "validation is complete."
                ),
            )


# =====================================================================
# SCREEN: RESULTS
# =====================================================================
def page_results():
    page_header(
        "Results and Export",
        "Outputs of the pipeline. Nothing here is official ESS data.",
    )
    st.warning("No real fused dataset exists in Stage 1.")
    items = [
        ("fused", "Fused dataset", "Combined data from the registered reports."),
        ("dict", "Data dictionary", "Definition of every column."),
        ("vrep", "Validation report", "Results of all checks."),
        ("csv", "CSV export", "Power BI ready file."),
    ]
    columns = st.columns(3)
    for index, (key, title, text) in enumerate(items):
        with columns[index % 3]:
            with card("res_" + key):
                card_title(title, text, badge("Planned", "lock"))
                st.button("Not available yet", key="res_btn_" + key, disabled=True)
    with columns[1]:
        with card("res_plog"):
            card_title(
                "Processing log",
                "Session activity log (Stage 1 only).",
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

    st.write("")
    with card("res_demo"):
        card_title("Output layout preview", "", badge("DEMONSTRATION ONLY", "err"))
        st.error(
            "DEMONSTRATION DATA ONLY: placeholder values to show a possible "
            "layout. These are NOT real ESS figures, regions, periods or "
            "classifications."
        )
        demo = pd.DataFrame(
            [
                {
                    "Data_Status": "DEMONSTRATION",
                    "Period": "DEMO-PERIOD-1",
                    "Region": "DEMO-REGION-1",
                    "Item": "DEMO-ITEM-1",
                    "Item_Code": "DEMO-CODE",
                    "Value_A": 111,
                    "Value_B": 100.0,
                    "Rules_Version": "DEMO",
                },
                {
                    "Data_Status": "DEMONSTRATION",
                    "Period": "DEMO-PERIOD-2",
                    "Region": "DEMO-REGION-2",
                    "Item": "DEMO-ITEM-2",
                    "Item_Code": "DEMO-CODE",
                    "Value_A": 222,
                    "Value_B": 105.0,
                    "Rules_Version": "DEMO",
                },
            ]
        )
        st.dataframe(pd.DataFrame(rows_demo := demo), hide_index=True)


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