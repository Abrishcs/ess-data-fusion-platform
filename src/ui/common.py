import hashlib
import html as html_lib
import json
import os
import pathlib
import re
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
_SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import pdf_store  # noqa: E402  (import after path manipulation)
import registry  # noqa: E402  (SQLite metadata registry)
import extractor  # noqa: E402  (PDF text/table extraction)
import agss_normalizer  # noqa: E402  (separate AgSS layout-aware normalization)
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
ESS_CATALOGUE_URL = "https://ess.gov.et"
ALLOWED_HOSTS = ("ess.gov.et", "www.ess.gov.et")
ESS_SOURCE_PAGES = (
    ("CPI", "https://ess.gov.et/price/"),
    ("AgSS", "https://ess.gov.et/agriculture/"),
)
ESS_MAX_PAGES_PER_SURVEY = 5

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

# STYLE
# =====================================================================
CSS = """
<style>
:root { --navy:#2659AC; --green:#099E42; --bronze:#BB9271; --bg:#F7F9FC; --surface:#FFFFFF; --line:#E2E8F0; --ink:#142033; --muted:#526075; }
.stApp { background: var(--bg); }
html, body, [class*="css"] { font-family: 'Segoe UI','Nyala',Roboto,'Helvetica Neue',Arial,sans-serif; font-size: 16px; color: var(--ink); }
.block-container { padding-top: 1.2rem; padding-bottom: 3rem; max-width: 1280px; }
footer { visibility: hidden; }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p { color: var(--muted); font-size: 0.92rem; line-height: 1.45; }
.hero { background: var(--navy); color: #fff; padding: 18px 24px; border-radius: 8px; border-bottom: 4px solid var(--green); display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; margin-bottom: 14px; }
.hero h1 { font-size: 1.55rem; font-weight: 700; margin: 0; color: #fff; padding: 0; letter-spacing: -0.01em; }
.hero .sub { opacity: .92; font-size: .92rem; margin-top: 4px; }
.stage-pill { background: rgba(255,255,255,.14); border: 1px solid var(--bronze); padding: 5px 12px; border-radius: 6px; font-size: .78rem; font-weight: 700; letter-spacing: .04em; color: #fff; }
.st-key-nav div[role="radiogroup"] { display: flex; flex-wrap: wrap; gap: 6px; background: var(--surface); border: 1px solid var(--line); border-radius: 8px; padding: 6px; margin-bottom: 18px; }
.st-key-nav label { flex: 1 1 140px; justify-content: center; margin: 0 !important; padding: 9px 14px; border-radius: 6px; cursor: pointer; }
.st-key-nav label > div:first-child { display: none; }
.st-key-nav label p { margin: 0; font-weight: 600; color: var(--navy); font-size: .96rem; text-align: center; }
.st-key-nav label:hover { background: #EEF3FB; }
.st-key-nav label:has(input:checked) { background: var(--navy); }
.st-key-nav label:has(input:checked) p { color: #fff; }
[class*="st-key-card_"] { background: var(--surface); border: 1px solid var(--line); border-radius: 8px; padding: 16px 18px; }
.page-head h2 { color: var(--navy); font-size: 1.45rem; font-weight: 700; letter-spacing: -0.01em; margin: 6px 0 0 0; padding: 0; }
.page-head p { color: var(--muted); margin: 2px 0 16px 0; font-size: .98rem; }
.card-title { color: var(--navy); font-weight: 700; font-size: 1.06rem; margin-bottom: 2px; }
.card-sub { color: var(--muted); font-size: .93rem; margin-bottom: 8px; line-height: 1.45; }
.kpi { background: var(--surface); border: 1px solid var(--line); border-top: 3px solid var(--navy); border-radius: 8px; padding: 14px 18px; height: 100%; }
.kpi-green { border-top-color: var(--green); }
.kpi-label { color: var(--muted); font-size: .78rem; font-weight: 700; text-transform: uppercase; letter-spacing: .05em; }
.kpi-value { color: var(--navy); font-size: 1.8rem; font-weight: 700; line-height: 1.25; margin-top: 4px; font-variant-numeric: tabular-nums; }
.kpi-value-sm { font-size: 1.2rem; padding-top: 8px; padding-bottom: 4px; }
.kpi-sub { color: var(--muted); font-size: .86rem; margin-top: 2px; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 6px; font-size: .78rem; font-weight: 700; letter-spacing: .02em; white-space: nowrap; }
.badge-ok { background: #E6F6EC; color: #097A33; border: 1px solid #BCE5CB; }
.badge-warn { background: #F8F1EA; color: #7C5638; border: 1px solid #E3C9B2; }
.badge-err { background: #FDECEC; color: #9B1C12; border: 1px solid #F5C2C0; }
.badge-pend { background: #F1F5F9; color: #334155; border: 1px solid var(--line); }
.badge-lock { background: #EAF0FA; color: #2659AC; border: 1px solid #C5D6F2; }
.badge-info { background: #EAF0FA; color: #2659AC; border: 1px solid #C5D6F2; }
.stepper { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin-bottom: 10px; }
@media (max-width: 900px) { .stepper { grid-template-columns: repeat(2, 1fr); } }
.step { background: var(--surface); border: 1px solid var(--line); border-radius: 8px; padding: 12px; text-align: center; }
.step-num { width: 30px; height: 30px; line-height: 30px; border-radius: 50%; margin: 0 auto 8px auto; font-weight: 700; background: #EEF2F7; color: #334155; font-variant-numeric: tabular-nums; }
.step-ok .step-num { background: var(--green); color: #fff; }
.step-warn .step-num { background: var(--bronze); color: #fff; }
.step-lock .step-num { background: #64748B; color: #fff; }
.step-name { font-weight: 700; color: var(--navy); margin-bottom: 6px; }
.step-note { color: var(--muted); font-size: .84rem; margin-top: 6px; }
.act { display: flex; gap: 10px; align-items: flex-start; padding: 8px 0; border-bottom: 1px solid var(--line); font-size: .92rem; }
.act:last-child { border-bottom: none; }
.act-time { color: var(--muted); min-width: 140px; font-variant-numeric: tabular-nums; }
.act-text { color: var(--ink); word-break: break-word; }
.tbl { width: 100%; border-collapse: collapse; font-size: .94rem; }
.tbl th { text-align: left; color: var(--muted); font-size: .8rem; text-transform: uppercase; letter-spacing: .04em; padding: 8px 10px; border-bottom: 2px solid var(--line); }
.tbl td { padding: 9px 10px; border-bottom: 1px solid var(--line); vertical-align: top; color: var(--ink); font-variant-numeric: tabular-nums; }
.empty { text-align: center; padding: 26px 16px; color: var(--muted); }
.empty-icon { font-size: 2rem; }
.empty h4 { color: var(--navy); margin: 6px 0; padding: 0; }
.ph { border: 1px dashed #CBD5E1; border-radius: 8px; padding: 30px 12px; text-align: center; color: var(--muted); font-size: .92rem; background: var(--surface); }
[data-testid="stFileUploaderDropzone"] { border: 1px dashed var(--navy); background: var(--surface); border-radius: 8px; }
[data-testid="stBaseButton-primary"], button[kind="primary"] { background: var(--navy) !important; border-color: var(--navy) !important; color: #fff !important; font-weight: 600; border-radius: 6px; }
[data-testid="stBaseButton-primary"] p, button[kind="primary"] p { color: #fff !important; }
[data-testid="stBaseButton-secondary"], button[kind="secondary"] { background: var(--surface) !important; border: 1px solid var(--line) !important; color: var(--navy) !important; font-weight: 600; border-radius: 6px; }
[data-testid="stBaseButton-secondary"]:hover, button[kind="secondary"]:hover { border-color: var(--navy) !important; background: #F8FAFC !important; }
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




def card(name):
    return st.container(key="card_" + name)


def render_sidebar_stepper(current_page):
    """Render a compact pipeline progress stepper and next-step hint in the sidebar."""
    stages = pipeline_stages()
    nav_map = {
        "Acquisition": NAV_ITEMS[1],
        "Extraction": NAV_ITEMS[2],
        "Harmonization": NAV_ITEMS[3],
        "Validation": NAV_ITEMS[4],
        "Approval": NAV_ITEMS[4],
        "Results": NAV_ITEMS[5],
    }
    next_stage = None
    with st.sidebar:
        st.markdown(
            '<div class="card-title" style="margin-bottom:6px;">Pipeline Progress</div>',
            unsafe_allow_html=True,
        )
        for idx, (name, kind, label, note) in enumerate(stages, start=1):
            target_nav = nav_map.get(name, NAV_ITEMS[0])
            is_cur = target_nav == current_page
            marker = "▶ " if is_cur else ""
            st.markdown(
                f'<div style="display:flex;justify-content:space-between;align-items:center;'
                f'padding:5px 8px;margin-bottom:4px;border-radius:6px;'
                f'background:{"#EAF0FA" if is_cur else "#FFFFFF"};'
                f'border:1px solid {"#2659AC" if is_cur else "#E2E8F0"};font-size:0.86rem;">'
                f'<span style="font-weight:600;color:#142033;">{marker}{idx}. {esc(name)}</span>'
                f'{badge(label, kind)}</div>',
                unsafe_allow_html=True,
            )
            if next_stage is None and kind != "ok":
                next_stage = (name, note, target_nav)
        st.write("")
        if next_stage is not None:
            st.info(f"**Next:** {next_stage[0]} — {next_stage[1]}")
            if next_stage[2] != current_page:
                st.button(
                    f"Go to {next_stage[0]}",
                    key="sb_go_next",
                    on_click=go_to,
                    args=(next_stage[2],),
                    use_container_width=True,
                )
        else:
            st.success("All pipeline stages are complete.")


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
    if "workflow_mode" not in state:
        state.workflow_mode = "All"
    if "workflow_survey" not in state:
        state.workflow_survey = "CPI"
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


def active_datasets():
    """Return datasets active under the selected workflow mode."""
    if st.session_state.get("workflow_mode") == "Same-Survey":
        chosen = st.session_state.get("workflow_survey", "CPI")
        if chosen in SURVEYS:
            return [chosen]
    return list(SURVEYS)


def filtered_docs():
    """Return registered documents matching the active workflow mode."""
    allowed = set(active_datasets())
    return [doc for doc in all_docs() if doc.get("dataset") in allowed]


def workflow_focus_label():
    mode = st.session_state.get("workflow_mode", "All")
    if mode == "Same-Survey":
        return "Same-Survey -> " + st.session_state.get("workflow_survey", "CPI")
    if mode == "Cross-Survey":
        return "Cross-Survey (AgSS + CPI)"
    return "All Surveys"


def config_datasets(descriptor):
    cfg = (descriptor or {}).get("config") or {}
    ds = {
        str(src.get("dataset") or "").strip()
        for src in (cfg.get("sources") or [])
        if isinstance(src, dict) and str(src.get("dataset") or "").strip()
    }
    if not ds:
        for item in (descriptor or {}).get("source_hashes") or []:
            if isinstance(item, dict):
                doc_id = str(item.get("document_id") or "").strip()
                prefix = doc_id.split("_")[0] if "_" in doc_id else ""
                if prefix in SURVEYS:
                    ds.add(prefix)
    return sorted(ds)


def config_matches_workflow(descriptor):
    mode = st.session_state.get("workflow_mode", "All")
    ds_list = config_datasets(descriptor)
    if mode == "Same-Survey":
        target = st.session_state.get("workflow_survey", "CPI")
        return len(ds_list) == 1 and ds_list[0] == target
    if mode == "Cross-Survey":
        return len(ds_list) > 1
    return True


def render_workflow_selector():
    """Render the Workflow Mode selector (Same-Survey [CPI/AgSS] vs Cross-Survey)."""
    with card("workflow_mode_card"):
        card_title(
            "Workflow Focus",
            "Choose whether to focus the whole process on one survey (CPI or AgSS) or Cross-Survey Fusion.",
            badge(workflow_focus_label(), "info"),
        )
        c1, c2 = st.columns([2, 1])
        with c1:
            mode_options = ["All", "Same-Survey", "Cross-Survey"]
            cur_mode = st.session_state.get("workflow_mode", "All")
            idx = mode_options.index(cur_mode) if cur_mode in mode_options else 0
            chosen_mode = st.radio(
                "Process mode",
                mode_options,
                index=idx,
                horizontal=True,
                key="ui_workflow_mode_radio",
            )
            st.session_state.workflow_mode = chosen_mode
        with c2:
            if st.session_state.workflow_mode == "Same-Survey":
                survey_options = list(SURVEYS)
                cur_survey = st.session_state.get("workflow_survey", "CPI")
                s_idx = survey_options.index(cur_survey) if cur_survey in survey_options else 0
                chosen_survey = st.radio(
                    "Focus survey",
                    survey_options,
                    index=s_idx,
                    horizontal=True,
                    key="ui_workflow_survey_radio",
                )
                st.session_state.workflow_survey = chosen_survey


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


_ESS_MONTH_ALIASES = (
    ("january", "01"),
    ("february", "02"),
    ("march", "03"),
    ("april", "04"),
    ("may", "05"),
    ("june", "06"),
    ("july", "07"),
    ("august", "08"),
    ("september", "09"),
    ("septmber", "09"),
    ("october", "10"),
    ("november", "11"),
    ("december", "12"),
    ("jan", "01"),
    ("feb", "02"),
    ("mar", "03"),
    ("apr", "04"),
    ("jun", "06"),
    ("jul", "07"),
    ("aug", "08"),
    ("sep", "09"),
    ("oct", "10"),
    ("nov", "11"),
    ("dec", "12"),
)


def _parse_ess_year_and_period(dataset, title, url):
    """Extract (year, period) from an ESS report title and URL."""
    combined = (title + " " + url).lower()
    year = None
    # Prefer explicit Gregorian 4-digit years >= 2018 (e.g. 2021/22 -> 2022, 2026 -> 2026)
    slash_match = re.search(r"\b(20\d{2})\s*/\s*(\d{2})\b", combined)
    if slash_match:
        start_y = int(slash_match.group(1))
        end_suffix = int(slash_match.group(2))
        if start_y >= 2018:
            year = (start_y // 100) * 100 + end_suffix
        else:
            year = start_y + 8
    if year is None:
        years_found = [int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", combined)]
        greg = [y for y in years_found if y >= 2018]
        if greg:
            year = greg[0]
        elif years_found:
            # Ethiopian Calendar year (e.g. 2013 E.C., 2014 E.C., EFY 2018)
            year = years_found[0] + 8
    if year is None:
        return None, None

    if dataset == "CPI":
        period = None
        for token, month_num in _ESS_MONTH_ALIASES:
            if re.search(r"(?:^|[^a-z])" + token + r"(?:[^a-z]|$|\d)", combined):
                period = month_num
                break
        if period is None:
            return None, None
        return year, period

    if dataset == "AgSS":
        period = "Belg" if "belg" in combined else "Meher"
        return year, period

    return year, None


def _parse_ess_page_entries(dataset, html_text):
    """Parse WPDM download cards and direct PDF links from an ESS HTML page."""
    entries = []
    seen_urls = set()

    for match in re.finditer(r'data-downloadurl=["\']([^"\']+)["\']', html_text, re.I):
        raw_url = html_lib.unescape(match.group(1)).strip()
        clean_url = raw_url.split("&refresh=")[0].split("&amp;refresh=")[0]
        if not clean_url or clean_url in seen_urls:
            continue
        window = html_text[max(0, match.start() - 1800) : match.start()]
        title_matches = re.findall(
            r'<h3[^>]*class=["\'][^"\']*package-title[^"\']*["\'][^>]*>(.*?)</h3>',
            window,
            re.I | re.S,
        )
        title = ""
        if title_matches:
            title = re.sub(r"<[^>]+>", " ", title_matches[-1])
            title = re.sub(r"\s+", " ", html_lib.unescape(title)).strip()
        if not title:
            slug = urlparse(clean_url).path.rstrip("/").split("/")[-1]
            title = slug.replace("-", " ").replace("_", " ").strip().title()
        year, period = _parse_ess_year_and_period(dataset, title, clean_url)
        if year is None:
            continue
        seen_urls.add(clean_url)
        entries.append(
            {
                "dataset": dataset,
                "year": year,
                "period": period,
                "title": title,
                "url": clean_url,
            }
        )

    for pdf_url in re.findall(
        r'https?://ess\.gov\.et/wp-content/uploads/[^"\'\s<>]+\.pdf',
        html_text,
        re.I,
    ):
        clean_url = html_lib.unescape(pdf_url).strip()
        if clean_url in seen_urls:
            continue
        slug = urlparse(clean_url).path.rstrip("/").split("/")[-1].rsplit(".", 1)[0]
        title = slug.replace("-", " ").replace("_", " ").strip()
        year, period = _parse_ess_year_and_period(dataset, title, clean_url)
        if year is None:
            continue
        seen_urls.add(clean_url)
        entries.append(
            {
                "dataset": dataset,
                "year": year,
                "period": period,
                "title": title,
                "url": clean_url,
            }
        )
    return entries


def fetch_catalogue():
    state = {
        "status": "UNREACHABLE",
        "entries": [],
        "message": "",
        "checked_at": now_str(),
    }
    if ESS_CATALOGUE_URL.lower().endswith(".json"):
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
    else:
        raw = []
        seen_urls = set()
        errors = []
        for dataset, base_url in ESS_SOURCE_PAGES:
            for page_num in range(1, ESS_MAX_PAGES_PER_SURVEY + 1):
                page_url = base_url if page_num == 1 else base_url + "?cp=" + str(page_num)
                data, error = http_get(page_url, 2 * 1024 * 1024)
                if error:
                    if page_num == 1:
                        errors.append(dataset + ": " + error)
                    break
                html_text = data.decode("utf-8", "ignore")
                parsed = _parse_ess_page_entries(dataset, html_text)
                added_here = 0
                for item in parsed:
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        raw.append(item)
                        added_here += 1
                if added_here == 0:
                    break
        if not raw and errors:
            state["message"] = "; ".join(errors)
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


def process_uploads(dataset, files, allow_replace, year, sub, per_file_tags=None):
    """Button callback: save the selected files, then reset the uploaders."""
    saved = 0
    for idx, uploaded_file in enumerate(files):
        f_year, f_sub = (
            per_file_tags[idx]
            if per_file_tags and idx < len(per_file_tags)
            else (year, sub)
        )
        status = add_uploaded_file(dataset, uploaded_file, allow_replace, f_year, f_sub)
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


def remove_multiple(dataset, doc_ids):
    """Delete one or more checked documents from registry, session, and disk."""
    if not doc_ids:
        return
    docs = st.session_state.documents[dataset]
    removed = 0
    for doc_id in list(doc_ids):
        for doc in list(docs):
            if doc["id"] == doc_id:
                deleted, db_error = registry.delete_document(doc_id)
                if not deleted:
                    log_event(
                        "REGISTRY_ERROR", "Deletion failed: " + str(db_error), "ERROR"
                    )
                    flash("ERROR", doc["name"] + " was not removed: " + str(db_error))
                    continue
                docs.remove(doc)
                removed += 1
                log_event("REMOVE", SURVEYS[dataset]["short"] + " removed: " + doc["name"])
                disk_err = pdf_store.delete_pdf(dataset, doc.get("checksum", ""))
                if disk_err:
                    log_event("DISK_WARN", "File not deleted from disk: " + disk_err, "WARN")
                    flash("WARN", "Registry entry removed but disk file could not be deleted: " + disk_err)
                break
    if removed:
        flash("OK", "Removed " + str(removed) + " " + dataset + " document(s).")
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


def apply_period_edits_batch(changes):
    """Save inline Year/Period edits for multiple documents."""
    saved = 0
    for doc_id, new_year, new_sub in changes:
        for dataset in SURVEYS:
            for doc in st.session_state.documents[dataset]:
                if doc["id"] == doc_id:
                    old = period_display(doc)
                    updated, db_error = registry.update_period(doc_id, new_year, new_sub)
                    if not updated:
                        log_event("REGISTRY_ERROR", "Period update failed: " + str(db_error), "ERROR")
                        flash("ERROR", doc["name"] + " period was not updated: " + str(db_error))
                        continue
                    doc["year"] = new_year
                    doc["sub"] = new_sub
                    log_event("TAG", doc["name"] + ": " + old + " -> " + period_display(doc))
                    saved += 1
                    break
    if saved:
        flash("OK", "Updated period tag for " + str(saved) + " document(s).")
        st.session_state.reg_version += 1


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


def harmonization_progress(docs=None):
    """Return saved harmonization-report progress and status counts."""
    documents = all_docs() if docs is None else docs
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
