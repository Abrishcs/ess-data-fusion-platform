"""
Focused tests for src/registry.py (persistent SQLite document registry).

Run from the project root with:
    python src/test_registry.py

The test database lives in a temporary directory and is removed afterwards,
so the real data/ess_registry.db is never touched.
"""
import hashlib
import pathlib
import shutil
import sqlite3
import sys
import tempfile

_SRC_DIR = pathlib.Path(__file__).parent.resolve()
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import registry

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
_results = []

_ORIGINAL_DB_PATH = registry._DB_PATH
_TEMP_ROOT = pathlib.Path(tempfile.mkdtemp(prefix="ess_registry_test_"))
registry._DB_PATH = _TEMP_ROOT / "ess_registry.db"


def check(label, condition, detail=""):
    status = PASS if condition else FAIL
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    _results.append((label, condition))


def cleanup():
    shutil.rmtree(_TEMP_ROOT, ignore_errors=True)


def make_doc(name, seed, dataset="AgSS", year=2024, sub="Meher", status="registered"):
    data = ("%PDF-1.4 " + seed).encode("utf-8")
    checksum = hashlib.sha256(data).hexdigest()
    return {
        "id": dataset + "_" + checksum[:12],
        "dataset": dataset,
        "name": name,
        "size": len(data),
        "checksum": checksum,
        "stored_at": "2026-11-16 18:00:00",
        "method": "Manual upload",
        "source_url": "",
        "retrieved_at": "",
        "year": year,
        "sub": sub,
        "pdf_quality": "Not assessed",
        "status": status,
        "disk_path": str(_TEMP_ROOT / "raw" / dataset / (checksum + ".pdf")),
    }


def run_tests():
    # --- T0: default path and initialisation ---------------------------
    print("T0: Initialize the SQLite database")
    expected_default = pathlib.Path(__file__).parent.parent.resolve() / "data" / "ess_registry.db"
    check(
        "default DB path is <project>/data/ess_registry.db",
        registry._DEFAULT_DB_PATH.resolve() == expected_default,
        str(registry._DEFAULT_DB_PATH),
    )
    init_error = registry.init_db()
    check("init_db returns no error", init_error is None, str(init_error))
    check("database file created", registry.db_path().is_file())
    count, count_error = registry.count_documents()
    check("new database is empty", count == 0 and count_error is None, str(count_error))

    columns = set()
    try:
        connection = sqlite3.connect(str(registry.db_path()))
        columns = {row[1] for row in connection.execute("PRAGMA table_info(documents)")}
        connection.close()
    except sqlite3.Error as exc:
        print("  schema inspection error:", exc)
    required_columns = {
        "doc_id",
        "dataset",
        "filename",
        "year",
        "period",
        "checksum",
        "disk_path",
        "size_bytes",
        "source",
        "source_url",
        "retrieved_at",
        "pdf_quality",
        "status",
        "registered_at",
        "updated_at",
    }
    check("schema contains every required metadata column", required_columns <= columns)
    check("schema has document status", "status" in columns)

    # --- T1: register and load ----------------------------------------
    print("\nT1: Register a document and load it back")
    doc_a = make_doc("report_A.pdf", "document A")
    status, error = registry.register_document(doc_a)
    check("register_document returns 'added'", status == "added", str(error))
    loaded, load_error = registry.load_documents()
    check("load_documents returns no error", load_error is None, str(load_error))
    check("one document loaded", len(loaded) == 1)
    loaded_a = loaded[0] if loaded else {}
    check("unique id persisted", loaded_a.get("id") == doc_a["id"])
    check("filename persisted", loaded_a.get("name") == "report_A.pdf")
    check("dataset persisted", loaded_a.get("dataset") == "AgSS")
    check("period persisted", loaded_a.get("year") == 2024 and loaded_a.get("sub") == "Meher")
    check("checksum persisted", loaded_a.get("checksum") == doc_a["checksum"])
    check("PDF path persisted", loaded_a.get("disk_path") == doc_a["disk_path"])
    check("size persisted", loaded_a.get("size") == doc_a["size"])
    check("source persisted", loaded_a.get("method") == "Manual upload")
    check("registration timestamp persisted", loaded_a.get("stored_at") == "2026-11-16 18:00:00")
    check("status persisted", loaded_a.get("status") == "registered")

    # --- T2: duplicate prevention -------------------------------------
    print("\nT2: Prevent duplicate SHA-256 registration")
    duplicate = make_doc("renamed_copy.pdf", "document A")
    status_dup, error_dup = registry.register_document(duplicate)
    check("duplicate returns 'duplicate'", status_dup == "duplicate", str(error_dup))
    count, _ = registry.count_documents()
    check("duplicate did not create a row", count == 1)

    found, find_error = registry.find_by_checksum(doc_a["checksum"])
    check("find_by_checksum finds the document", found is not None and find_error is None)
    found_name, _ = registry.find_by_name("AgSS", "report_A.pdf")
    check("find_by_name finds the document", found_name is not None)

    # --- T3: load after simulated restart -----------------------------
    print("\nT3: Load after a simulated application restart")
    # Every registry call opens a fresh SQLite connection.  Calling init_db
    # again and reloading therefore exercises the same path a new Streamlit
    # process uses on startup.
    check("second init_db succeeds", registry.init_db() is None)
    restarted, restart_error = registry.load_documents()
    check("documents survive re-initialisation", len(restarted) == 1 and restart_error is None)

    # --- T4: period-tag update ----------------------------------------
    print("\nT4: Update reporting-period metadata")
    updated, update_error = registry.update_period(doc_a["id"], 2025, "Belg")
    check("update_period succeeds", updated and update_error is None, str(update_error))
    reloaded, _ = registry.load_documents()
    check(
        "new period is persisted",
        reloaded[0]["year"] == 2025 and reloaded[0]["sub"] == "Belg",
    )
    missing_update, missing_error = registry.update_period("does_not_exist", 2025, "Belg")
    check(
        "updating a missing document fails cleanly",
        not missing_update and missing_error is not None,
    )

    # --- T5: replacement metadata -------------------------------------
    print("\nT5: Replace a document's metadata")
    doc_a2 = make_doc("report_A.pdf", "replacement A", year=2025, sub="Belg")
    replaced, replace_error = registry.replace_document(doc_a["id"], doc_a2)
    check("replace_document succeeds", replaced and replace_error is None, str(replace_error))
    old_row, _ = registry.find_by_checksum(doc_a["checksum"])
    check("old checksum is gone", old_row is None)
    new_row, _ = registry.find_by_checksum(doc_a2["checksum"])
    check("new checksum is present", new_row is not None)
    count, _ = registry.count_documents()
    check("replacement did not add a row", count == 1)
    check("replacement kept the filename", new_row["name"] == "report_A.pdf")

    # --- T6: replacement conflict and deletion ------------------------
    print("\nT6: Constraint failure leaves the registry intact")
    doc_b = make_doc("report_B.pdf", "document B")
    status_b, _ = registry.register_document(doc_b)
    check("second document registered", status_b == "added")
    conflict, conflict_error = registry.replace_document(doc_a2["id"], doc_b)
    check(
        "replacing with an existing checksum is rejected",
        not conflict and conflict_error is not None,
    )
    still_a, _ = registry.find_by_checksum(doc_a2["checksum"])
    check("original row survives the failed transaction", still_a is not None)
    count, _ = registry.count_documents()
    check("failed replacement did not change the row count", count == 2)

    print("\nT7: Delete one document")
    deleted, delete_error = registry.delete_document(doc_b["id"])
    check("delete_document succeeds", deleted and delete_error is None, str(delete_error))
    gone, _ = registry.find_by_checksum(doc_b["checksum"])
    check("deleted checksum is gone", gone is None)
    missing_delete, missing_delete_error = registry.delete_document(doc_b["id"])
    check(
        "deleting a missing document fails cleanly",
        not missing_delete and missing_delete_error is not None,
    )
    count, _ = registry.count_documents()
    check("one document remains", count == 1)

    # --- T8: sync legacy session documents ----------------------------
    print("\nT8: Sync legacy session documents without overwriting")
    # Simulate a document from an older session plus a duplicate.
    inserted, sync_errors = registry.sync_documents([doc_b, doc_a2, doc_b])
    check("sync inserted only missing rows", inserted == 1, str(sync_errors))
    check("sync reported no errors", not sync_errors, str(sync_errors))
    count, _ = registry.count_documents()
    check("sync produced the expected row count", count == 2)

    # --- T9: invalid metadata and database failure --------------------
    print("\nT9: Failed operations are reported safely")
    bad_doc = make_doc("bad.pdf", "bad")
    bad_doc["checksum"] = "not-a-checksum"
    status_bad, error_bad = registry.register_document(bad_doc)
    check("invalid checksum is rejected", status_bad == "error" and error_bad is not None)
    count, _ = registry.count_documents()
    check("invalid document did not create a row", count == 2)

    original_path = registry._DB_PATH
    bad_path = _TEMP_ROOT / "db_is_a_directory"
    bad_path.mkdir()
    registry._DB_PATH = bad_path
    init_bad = registry.init_db()
    check("unusable database path returns an error", init_bad is not None, str(init_bad))
    registry._DB_PATH = original_path

    # --- T10: clear all -----------------------------------------------
    print("\nT10: Clear the registry")
    cleared, clear_error = registry.delete_all_documents()
    check("delete_all_documents succeeds", cleared == 2 and clear_error is None, str(clear_error))
    count, _ = registry.count_documents()
    check("registry is empty after clear", count == 0)

    # --- T11: SQLite integrity ----------------------------------------
    print("\nT11: SQLite integrity check")
    try:
        connection = sqlite3.connect(str(registry.db_path()))
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        connection.close()
    except sqlite3.Error as exc:
        integrity = str(exc)
    check("SQLite integrity_check is 'ok'", integrity == "ok", str(integrity))


def main():
    print("\n=== registry.py test suite ===\n")
    try:
        run_tests()
    finally:
        cleanup()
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
    print("All registry tests passed.")


if __name__ == "__main__":
    main()
