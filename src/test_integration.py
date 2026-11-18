"""
Integration test: simulates the full app.py document lifecycle
without needing a real Streamlit session.

Covers:
  0. Legacy registry entries holding raw "data" bytes are migrated to disk
     and imported into the SQLite registry
  1. Upload valid PDF -> saved to disk, SQLite row created
  2. Session state does NOT contain raw 'data' bytes
  3. Upload same PDF again -> duplicate detected
  4. Upload a second distinct PDF -> stored independently
  5. Simulated restart -> both documents reloaded from SQLite
  6. Replace a same-named PDF -> old disk file removed, new one kept,
     SQLite row updated atomically
  7. Period-tag edit -> persisted to SQLite
  8. Delete a document -> SQLite row and file removed, other files untouched
  9. Manifest frame includes disk_path, status and correct data
 10. Clear all -> SQLite emptied and saved PDFs deleted
 11. A failed database operation neither creates a row nor leaves a PDF

Run from the project root with:
    python src/test_integration.py
    (.venv/Scripts/python.exe works once the venv has the requirements)

The test overrides pdf_store._STORE_ROOT and registry._DB_PATH with a
temporary directory, so it can never delete real PDFs or the real registry.
"""
import hashlib
import os
import pathlib
import shutil
import sys
import tempfile
import types

# ---- Minimal Streamlit mock so app.py can be imported in a test context ---
st_mock = types.ModuleType("streamlit")
_session_state = {}


class _SessionState:
    def __getattr__(self, key):
        try:
            return _session_state[key]
        except KeyError:
            raise AttributeError(key)

    def __setattr__(self, key, val):
        _session_state[key] = val

    def __contains__(self, key):
        return key in _session_state

    def get(self, key, default=None):
        return _session_state.get(key, default)


st_mock.session_state = _SessionState()
st_mock.set_page_config = lambda **kw: None
st_mock.markdown = lambda *a, **kw: None
st_mock.radio = lambda *a, **kw: None
st_mock.caption = lambda *a, **kw: None
st_mock.error = lambda *a, **kw: None
st_mock.warning = lambda *a, **kw: None
st_mock.success = lambda *a, **kw: None
st_mock.info = lambda *a, **kw: None
st_mock.progress = lambda *a, **kw: None

sys.modules["streamlit"] = st_mock

# Pandas is real
import pandas as pd  # noqa: E402

# Add src/ and the project root to path
_project = pathlib.Path(__file__).parent.parent.resolve()
sys.path.insert(0, str(_project / "src"))
sys.path.insert(0, str(_project))

import pdf_store  # noqa: E402
import registry  # noqa: E402

# Isolate storage for this test run.
_ORIGINAL_STORE_ROOT = pdf_store._STORE_ROOT
_ORIGINAL_DB_PATH = registry._DB_PATH
_TEMP_ROOT = pathlib.Path(tempfile.mkdtemp(prefix="ess_pdf_store_it_"))
pdf_store._STORE_ROOT = _TEMP_ROOT / "raw"
registry._DB_PATH = _TEMP_ROOT / "ess_registry.db"

# Load app.py definitions without executing the navigation / page code.
app_src = (_project / "app.py").read_text(encoding="utf-8")
split_marker = "\ninit_state()"
parts = app_src.split(split_marker, 1)
if len(parts) != 2:
    raise RuntimeError("Could not locate the main init_state() call in app.py.")

app_ns = {
    "__name__": "__test__",
    "__file__": str(_project / "app.py"),
}
exec(compile(parts[0], "app.py", "exec"), app_ns)

# Extract the functions we need
init_state = app_ns["init_state"]
migrate_legacy_documents = app_ns["migrate_legacy_documents"]
load_registry_state = app_ns["load_registry_state"]
add_to_registry = app_ns["add_to_registry"]
make_doc = app_ns["make_doc"]
new_meta = app_ns["new_meta"]
all_docs = app_ns["all_docs"]
manifest_frame = app_ns["manifest_frame"]
remove_selected = app_ns["remove_selected"]
apply_period_edit = app_ns["apply_period_edit"]
clear_all = app_ns["clear_all"]
SURVEYS = app_ns["SURVEYS"]

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
_results = []


def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    _results.append((label, condition))


def cleanup():
    shutil.rmtree(_TEMP_ROOT, ignore_errors=True)


def run_tests():
    init_state()
    dataset = "AgSS"
    docs = st_mock.session_state.documents[dataset]

    # --- T0: legacy in-memory document is migrated to disk ---
    print("T0: Migrate a legacy document that still contains raw bytes")
    legacy_data = b"%PDF-1.4 legacy in-memory integration test"
    legacy_meta = new_meta("Manual upload", "", 2023, "Meher")
    legacy_doc = make_doc(dataset, "legacy_report.pdf", legacy_data, legacy_meta)
    legacy_doc["data"] = legacy_data          # simulate the old schema
    legacy_doc.pop("disk_path", None)
    docs.append(legacy_doc)

    migrate_legacy_documents()
    legacy_path = legacy_doc.get("disk_path", "")
    check("'data' removed after migration", "data" not in legacy_doc)
    check("disk_path set after migration", bool(legacy_path))
    check("legacy file exists on disk", os.path.isfile(legacy_path))
    check(
        "legacy file content matches",
        bool(legacy_path) and pathlib.Path(legacy_path).read_bytes() == legacy_data,
    )
    check(
        "migration logged",
        any(e["action"] == "MIGRATE" for e in st_mock.session_state.activity_log),
    )

    # Import the migrated session document into the authoritative database.
    load_registry_state()
    legacy_db, legacy_db_error = registry.find_by_checksum(legacy_doc["checksum"])
    check(
        "legacy document persisted to SQLite",
        legacy_db is not None and legacy_db_error is None,
        str(legacy_db_error),
    )
    check(
        "legacy status persisted",
        legacy_db is not None and legacy_db.get("status") == "registered",
    )

    clear_all()
    check("clear_all emptied the registry", len(all_docs()) == 0)
    check("clear_all deleted the legacy file", not os.path.isfile(legacy_path))
    legacy_count, _ = registry.count_documents()
    check("clear_all emptied SQLite", legacy_count == 0)

    docs = st_mock.session_state.documents[dataset]

    # --- T1: upload a valid PDF ---
    print("\nT1: Upload and register a valid PDF")
    fake_a = b"%PDF-1.4 integration test document A"
    checksum_a = hashlib.sha256(fake_a).hexdigest()
    meta_a = new_meta("Manual upload", "", 2024, "Meher")
    result = add_to_registry(dataset, "report_A.pdf", fake_a, meta_a, False)
    check("add_to_registry returns 'added'", result == "added", result)
    check("One document in registry", len(docs) == 1)
    doc_a = docs[0]
    disk_a = doc_a.get("disk_path", "")
    check("disk_path is set in document metadata", bool(disk_a))
    check("File exists on disk", os.path.isfile(disk_a))
    check("Stored bytes match the upload", pathlib.Path(disk_a).read_bytes() == fake_a)
    check("Checksum preserved", doc_a["checksum"] == checksum_a)
    check("'data' key NOT in document metadata", "data" not in doc_a)

    db_a, db_a_error = registry.find_by_checksum(checksum_a)
    check("SQLite row created", db_a is not None and db_a_error is None, str(db_a_error))
    check("SQLite stores the PDF path", db_a is not None and db_a["disk_path"] == disk_a)
    check("SQLite stores the default status", db_a is not None and db_a["status"] == "registered")

    # --- T2: duplicate detection ---
    print("\nT2: Upload same PDF again (duplicate detection)")
    result_dup = add_to_registry(
        dataset, "report_A_copy.pdf", fake_a, meta_a, False
    )
    check("Duplicate returns 'duplicate'", result_dup == "duplicate", result_dup)
    check("Registry still has exactly 1 document", len(docs) == 1)
    db_count, _ = registry.count_documents()
    check("SQLite still has exactly 1 document", db_count == 1)

    # --- T3: second distinct PDF ---
    print("\nT3: Upload a second distinct PDF")
    fake_b = b"%PDF-1.4 integration test document B"
    checksum_b = hashlib.sha256(fake_b).hexdigest()
    meta_b = new_meta("Manual upload", "", 2024, "Belg")
    result_b = add_to_registry(dataset, "report_B.pdf", fake_b, meta_b, False)
    check("add_to_registry returns 'added'", result_b == "added", result_b)
    check("Registry now has 2 documents", len(docs) == 2)
    doc_b = next(d for d in docs if d["name"] == "report_B.pdf")
    disk_b = doc_b.get("disk_path", "")
    check("Second file on disk", os.path.isfile(disk_b))
    check("Two distinct disk files", disk_a != disk_b)
    db_b, db_b_error = registry.find_by_checksum(checksum_b)
    check("Second SQLite row created", db_b is not None and db_b_error is None, str(db_b_error))
    check("Second SQLite row stores its period", db_b is not None and db_b["sub"] == "Belg")

    # --- T3.5: simulated application restart ---
    print("\nT3.5: Reload the registry after a simulated restart")
    # Throw away the session cache exactly as a new Streamlit process would,
    # then rerun init_state().  The documents must come back from SQLite.
    st_mock.session_state.documents = {name: [] for name in SURVEYS}
    st_mock.session_state.registry_loaded = False
    init_state()
    docs = st_mock.session_state.documents[dataset]
    check("Two documents reloaded from SQLite", len(docs) == 2)
    reloaded_a = next(d for d in docs if d["name"] == "report_A.pdf")
    reloaded_b = next(d for d in docs if d["name"] == "report_B.pdf")
    check("Reloaded checksum matches", reloaded_a["checksum"] == checksum_a)
    check("Reloaded period matches", reloaded_b["sub"] == "Belg")
    check("Reloaded PDF path still exists", os.path.isfile(reloaded_a["disk_path"]))
    check("Reload did not create a new disk copy", reloaded_a["disk_path"] == disk_a)

    # --- T4: replacement removes the old disk file ---
    print("\nT4: Replace report_A.pdf with different content")
    fake_a2 = b"%PDF-1.4 replacement content for report A"
    result_repl = add_to_registry(dataset, "report_A.pdf", fake_a2, meta_a, True)
    check("Replacement returns 'replaced'", result_repl == "replaced", result_repl)
    check("Registry still has 2 documents", len(docs) == 2)
    doc_a2 = next(d for d in docs if d["name"] == "report_A.pdf")
    disk_a2 = doc_a2.get("disk_path", "")
    check("New checksum recorded", doc_a2["checksum"] != checksum_a)
    check("New file exists on disk", os.path.isfile(disk_a2))
    check("New file content is correct", pathlib.Path(disk_a2).read_bytes() == fake_a2)
    check("Old replaced file removed from disk", not os.path.isfile(disk_a))

    old_row, _ = registry.find_by_checksum(checksum_a)
    check("Old checksum removed from SQLite", old_row is None)
    new_row, new_row_error = registry.find_by_checksum(doc_a2["checksum"])
    check(
        "Replacement row present in SQLite",
        new_row is not None and new_row_error is None,
        str(new_row_error),
    )
    check(
        "SQLite replacement kept the filename",
        new_row is not None and new_row["name"] == "report_A.pdf",
    )

    # --- T4.5: period-tag edit is persisted ---
    print("\nT4.5: Update the reporting period and reload it")
    apply_period_edit(doc_a2["id"], 2025, "Belg")
    period_row, period_error = registry.find_by_checksum(doc_a2["checksum"])
    check(
        "Period update persisted to SQLite",
        period_row is not None
        and period_error is None
        and period_row["year"] == 2025
        and period_row["sub"] == "Belg",
        str(period_error),
    )
    check(
        "Session cache reflects the period update",
        doc_a2["year"] == 2025 and doc_a2["sub"] == "Belg",
    )

    # --- T5: deletion removes only the selected file ---
    print("\nT5: Remove the replaced report_A.pdf")
    checksum_a2 = doc_a2["checksum"]
    widget_key = "test_rm"
    _session_state[widget_key] = doc_a2["id"]
    remove_selected(dataset, widget_key)
    check("Registry now has 1 document after removal", len(docs) == 1)
    check("Removed file gone from disk", not os.path.isfile(disk_a2))
    check("Second file still on disk", os.path.isfile(disk_b))
    removed_row, removed_error = registry.find_by_checksum(checksum_a2)
    check(
        "Removed row gone from SQLite",
        removed_row is None and removed_error is None,
        str(removed_error),
    )
    remaining_count, _ = registry.count_documents()
    check("SQLite has 1 document after removal", remaining_count == 1)

    # --- T6: manifest export ---
    print("\nT6: Manifest CSV export")
    frame = manifest_frame()
    check("manifest_frame returns a DataFrame", hasattr(frame, "columns"))
    check("'disk_path' column present in manifest", "disk_path" in frame.columns)
    check("'sha256' column present", "sha256" in frame.columns)
    check("'status' column present in manifest", "status" in frame.columns)
    document_rows = frame[frame["record_type"] == "document"]
    check("One document row in manifest", len(document_rows) == 1)
    disk_in_manifest = document_rows["disk_path"].iloc[0]
    check("disk_path in manifest matches actual file", os.path.isfile(disk_in_manifest))
    check(
        "Manifest document status is registered",
        document_rows["status"].iloc[0] == "registered",
    )

    # --- T7: clear all deletes remaining files ---
    print("\nT7: Clear all documents and delete their PDFs")
    clear_all()
    check("Registry empty after clear_all", len(all_docs()) == 0)
    check("Remaining file deleted from disk", not os.path.isfile(disk_b))
    check("No registry entry contains raw bytes", all("data" not in d for d in all_docs()))
    final_count, _ = registry.count_documents()
    check("SQLite empty after clear_all", final_count == 0)

    # --- T8: a failed database write leaves no PDF behind ---
    print("\nT8: Failed database operation does not leave a PDF")
    original_db_path = registry._DB_PATH
    bad_db_dir = _TEMP_ROOT / "db_is_a_directory"
    bad_db_dir.mkdir()
    registry._DB_PATH = bad_db_dir
    fake_fail = b"%PDF-1.4 database failure test"
    checksum_fail = hashlib.sha256(fake_fail).hexdigest()
    result_fail = add_to_registry(
        dataset,
        "db_fail.pdf",
        fake_fail,
        new_meta("Manual upload", "", 2024, "Meher"),
        False,
    )
    check("Database failure rejects the upload", result_fail == "rejected", result_fail)
    expected_fail_path = pdf_store.disk_path(dataset, checksum_fail)
    check(
        "Failed database operation did not write a PDF",
        not os.path.isfile(expected_fail_path),
    )
    registry._DB_PATH = original_db_path


def main():
    print("\n=== Integration test suite ===\n")
    try:
        run_tests()
    finally:
        cleanup()
        pdf_store._STORE_ROOT = _ORIGINAL_STORE_ROOT
        registry._DB_PATH = _ORIGINAL_DB_PATH

    total = len(_results)
    passed = sum(1 for _, ok in _results if ok)
    print(f"\n=== Results: {passed}/{total} passed ===")
    failed = [name for name, ok in _results if not ok]
    if failed:
        print("FAILED:")
        for name in failed:
            print("  - " + name)
        sys.exit(1)
    print("All integration tests passed.")


if __name__ == "__main__":
    main()
