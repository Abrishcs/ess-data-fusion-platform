"""
Automated tests for src/pdf_store.py

Run from the project root with:
    .venv/Scripts/python.exe src/test_pdf_store.py

All tests are self-contained: they write to data/raw/TEST_DS/ and clean up
after themselves, leaving no side effects.
"""
import hashlib
import os
import pathlib
import shutil
import sys
import tempfile

# Ensure src/ is on the path when run from project root
_SRC_DIR = pathlib.Path(__file__).parent.resolve()
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import pdf_store

# Isolate all writes in a temporary directory so tests never touch real PDFs.
_ORIGINAL_STORE_ROOT = pdf_store._STORE_ROOT
_TEMP_ROOT = pathlib.Path(tempfile.mkdtemp(prefix="ess_pdf_store_unit_"))
pdf_store._STORE_ROOT = _TEMP_ROOT / "raw"

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
_results = []


def check(label: str, condition: bool, detail: str = ""):
    status = PASS if condition else FAIL
    suffix = f"  ({detail})" if detail else ""
    print(f"  [{status}] {label}{suffix}")
    _results.append((label, condition))


# ---------------------------------------------------------------------------
# Minimal valid PDF stub (contains the magic header %PDF)
# ---------------------------------------------------------------------------
FAKE_PDF = b"%PDF-1.4 fake pdf content for testing only"
FAKE_PDF2 = b"%PDF-1.4 second distinct fake pdf content"
TEST_DATASET = "TEST_DS"
TEST_DIR = pdf_store._STORE_ROOT / TEST_DATASET


def cleanup():
    """Remove the temporary storage tree to leave no test files behind."""
    shutil.rmtree(_TEMP_ROOT, ignore_errors=True)


def run_tests():
    cleanup()  # fresh start

    print("\n=== pdf_store.py test suite ===\n")

    # --- T0: storage root is anchored to the project, not the CWD ---
    print("T0: Storage root is anchored to the project directory")
    expected_root = pathlib.Path(__file__).parent.parent.resolve() / "data" / "raw"
    check(
        "storage_root() is <project>/data/raw",
        _ORIGINAL_STORE_ROOT.resolve() == expected_root,
        str(_ORIGINAL_STORE_ROOT),
    )

    # --- T1: Save a new PDF ---
    print("T1: Save a new PDF to disk")
    checksum_a = hashlib.sha256(FAKE_PDF).hexdigest()
    path_str, err = pdf_store.save_pdf(TEST_DATASET, checksum_a, FAKE_PDF)
    check("No error returned", err is None, str(err))
    check("Path string is non-empty", bool(path_str))
    expected_path = pdf_store.disk_path(TEST_DATASET, checksum_a)
    check("File exists on disk", expected_path.exists())
    check("File content is correct", expected_path.read_bytes() == FAKE_PDF)
    check("already_on_disk() returns True", pdf_store.already_on_disk(TEST_DATASET, checksum_a))

    # --- T2: Save same PDF again (idempotent, no re-write) ---
    print("\nT2: Re-saving the same PDF (idempotent)")
    mtime_before = expected_path.stat().st_mtime
    path_str2, err2 = pdf_store.save_pdf(TEST_DATASET, checksum_a, FAKE_PDF)
    check("No error on re-save", err2 is None, str(err2))
    check("Returns same path", path_str == path_str2)
    mtime_after = expected_path.stat().st_mtime
    check("File NOT overwritten (mtime unchanged)", mtime_before == mtime_after)

    # --- T3: Save a second distinct PDF ---
    print("\nT3: Save a second distinct PDF")
    checksum_b = hashlib.sha256(FAKE_PDF2).hexdigest()
    path_b, err_b = pdf_store.save_pdf(TEST_DATASET, checksum_b, FAKE_PDF2)
    check("No error", err_b is None, str(err_b))
    check("Second file exists on disk", pathlib.Path(path_b).exists())
    check("Two files in dataset dir (independent)", len(list(TEST_DIR.glob("*.pdf"))) == 2)

    # --- T4: Read back the first PDF ---
    print("\nT4: Read back PDF from disk")
    data_read, read_err = pdf_store.read_pdf(TEST_DATASET, checksum_a)
    check("No read error", read_err is None, str(read_err))
    check("Read content matches original", data_read == FAKE_PDF)

    # --- T5: Disk path is inside expected directory ---
    print("\nT5: Path safety checks")
    resolved_a = pdf_store.disk_path(TEST_DATASET, checksum_a).resolve()
    allowed = (pdf_store._STORE_ROOT / TEST_DATASET).resolve()
    check("Path stays inside dataset dir", str(resolved_a).startswith(str(allowed)))

    # --- T6: Reject invalid checksum in save_pdf ---
    print("\nT6: Reject unsafe checksum")
    try:
        pdf_store.save_pdf(TEST_DATASET, "../../../etc/passwd", FAKE_PDF)
        check("ValueError raised for path-traversal checksum", False, "no exception raised")
    except ValueError as exc:
        check("ValueError raised for path-traversal checksum", True, str(exc))

    # --- T7: Delete the first PDF ---
    print("\nT7: Delete first PDF")
    del_err = pdf_store.delete_pdf(TEST_DATASET, checksum_a)
    check("No delete error", del_err is None, str(del_err))
    check("File removed from disk", not expected_path.exists())
    check("Second file still exists", pathlib.Path(path_b).exists())

    # --- T8: Delete already-gone file (idempotent) ---
    print("\nT8: Delete already-gone file (idempotent)")
    del_err2 = pdf_store.delete_pdf(TEST_DATASET, checksum_a)
    check("No error when file already gone", del_err2 is None, str(del_err2))

    # --- T9: storage_root() is an absolute path ---
    print("\nT9: storage_root() is absolute")
    root = pdf_store.storage_root()
    check("storage_root() returns absolute path", root.is_absolute())

    # --- T10: Save with empty data returns error ---
    print("\nT10: Empty data rejected")
    _, empty_err = pdf_store.save_pdf(TEST_DATASET, checksum_a, b"")
    check("Empty bytes produce an error", empty_err is not None, str(empty_err))

    # --- T11: Invalid checksum on delete is handled, not raised ---
    print("\nT11: Invalid checksum on delete is handled")
    invalid_del = pdf_store.delete_pdf(TEST_DATASET, "")
    check("Invalid checksum returns an error", invalid_del is not None, str(invalid_del))

    # Cleanup
    cleanup()
    pdf_store._STORE_ROOT = _ORIGINAL_STORE_ROOT

    # Summary
    total = len(_results)
    passed = sum(1 for _, ok in _results if ok)
    print(f"\n=== Results: {passed}/{total} passed ===")
    if passed < total:
        print("FAILED tests:")
        for name, ok in _results:
            if not ok:
                print(f"  - {name}")
        sys.exit(1)
    else:
        print("All tests passed.")


if __name__ == "__main__":
    run_tests()

