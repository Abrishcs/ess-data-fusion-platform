"""
src/pdf_store.py
----------------
Persistent on-disk PDF storage helper for the ESS Data Fusion platform.

Responsibilities
----------------
- Ensure the directory tree data/raw/{dataset}/ exists.
- Write a PDF to disk using a safe, deterministic filename: {sha256}.pdf
  (the full 64-char SHA-256 hex digest is the filename, so collisions are
  impossible and the same file is never written twice).
- Use an atomic write (temp file + rename) so a failed write never leaves a
  partial file at the final path.
- Delete a file on document removal, with a safety check confirming the file
  to be deleted really does belong to the expected dataset sub-directory.
- Return typed results; never raise into the caller — errors are returned as
  strings so the caller can log and handle them without try/except noise.

This module has NO Streamlit dependency.  It is plain stdlib + pathlib only.
"""

import os
import pathlib
import tempfile

# Root of persistent storage, anchored to the project root (the parent of
# src/), NOT the process working directory.  Streamlit can be launched from
# any directory; a relative path would silently scatter PDFs elsewhere.
_PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
_STORE_ROOT = _PROJECT_ROOT / "data" / "raw"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _dataset_dir(dataset: str) -> pathlib.Path:
    """Return (and create) the directory for a specific dataset."""
    directory = _STORE_ROOT / dataset
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _safe_filename(checksum: str) -> str:
    """
    Build a safe filename from the SHA-256 checksum.

    The checksum is 64 hex chars [0-9a-f] — no path separators, no spaces,
    no special characters.  Appending '.pdf' produces a filesystem-safe name.
    """
    # Defensive: allow only hex characters in the checksum.
    if not checksum or not all(c in "0123456789abcdef" for c in checksum):
        raise ValueError("Checksum must be a lowercase hex string.")
    return checksum + ".pdf"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def disk_path(dataset: str, checksum: str) -> pathlib.Path:
    """
    Return the absolute Path where a document with this checksum would live.
    Does NOT create the file or directory.
    """
    directory = _STORE_ROOT / dataset
    return (directory / _safe_filename(checksum)).resolve()


def already_on_disk(dataset: str, checksum: str) -> bool:
    """True if the file already exists on disk (duplicate avoidance)."""
    return disk_path(dataset, checksum).exists()


def save_pdf(dataset: str, checksum: str, data: bytes) -> tuple[str, str | None]:
    """
    Write *data* to data/raw/{dataset}/{checksum}.pdf using an atomic rename.

    Returns
    -------
    (path_str, error)
        path_str : absolute path string of the saved file, or "" on failure.
        error    : human-readable error message, or None on success.
    """
    if not data:
        return "", "Cannot save an empty byte string."

    target = disk_path(dataset, checksum)

    # Already on disk — idempotent, no re-write needed.
    if target.exists():
        return str(target), None

    # Ensure directory exists.
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return "", "Could not create storage directory: " + str(exc)

    # Atomic write: write to a temp file in the same directory, then rename.
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            # fd still open — close it before we try to unlink.
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.replace(tmp_path, target)   # atomic on POSIX; best-effort on Windows
        tmp_path = None                # rename succeeded; don't unlink
        return str(target), None
    except OSError as exc:
        return "", "Disk write failed: " + str(exc)
    finally:
        # Clean up temp file if rename never happened.
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def delete_pdf(dataset: str, checksum: str) -> str | None:
    """
    Delete the stored PDF for *dataset* / *checksum*.

    Returns None on success (including "file already gone"), or an error
    message string on failure.

    Safety
    ------
    The resolved path must still sit inside _STORE_ROOT / dataset to prevent
    any path-traversal from a crafted checksum.
    """
    try:
        target = disk_path(dataset, checksum)
    except ValueError as exc:
        return "Invalid checksum: " + str(exc)
    allowed_root = (_STORE_ROOT / dataset).resolve()

    # Path-traversal guard.
    try:
        target.relative_to(allowed_root)
    except ValueError:
        return "Refused to delete: path escapes the dataset directory."

    if not target.exists():
        return None   # Already gone — treat as success.

    try:
        target.unlink()
        return None
    except OSError as exc:
        return "Could not delete file: " + str(exc)


def read_pdf(dataset: str, checksum: str) -> tuple[bytes, str | None]:
    """
    Read and return the PDF bytes for *dataset* / *checksum*.

    Returns (data, None) on success, (b"", error_str) on failure.
    Useful for future extraction steps that need the raw bytes.
    """
    target = disk_path(dataset, checksum)
    if not target.exists():
        return b"", "File not found on disk: " + str(target)
    try:
        return target.read_bytes(), None
    except OSError as exc:
        return b"", "Could not read file: " + str(exc)


def storage_root() -> pathlib.Path:
    """Return the resolved absolute path of the storage root directory."""
    return _STORE_ROOT.resolve()

