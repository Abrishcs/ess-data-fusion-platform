"""
src/registry.py
---------------
Persistent document-metadata registry for the ESS Data Fusion platform.

The SQLite database is the authoritative source of document metadata.  The
Streamlit session state is only a UI cache that is loaded from this module at
session start and updated after successful database writes.

Database
--------
Default location: ``<project>/data/ess_registry.db``

The path can be overridden for tests with the ``ESS_REGISTRY_DB`` environment
variable.  The override is read when the module is imported.

Design notes
------------
- Plain stdlib (``sqlite3``); no Streamlit dependency.
- Every statement uses parameter binding.
- Each operation opens and closes its own connection, so Streamlit reruns
  cannot leak connections or share a connection across threads.
- Mutations run inside a transaction and return ``(value, error)`` tuples;
  no SQLite exception is raised into the UI.
- PDF binaries stay in :mod:`pdf_store`; this module stores metadata and the
  PDF's filesystem path only.
"""

import os
import pathlib
import sqlite3
from datetime import datetime

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
_DEFAULT_DB_PATH = _PROJECT_ROOT / "data" / "ess_registry.db"

# Test override: set ESS_REGISTRY_DB to an absolute temporary path.
_DB_PATH = pathlib.Path(
    os.environ.get("ESS_REGISTRY_DB", str(_DEFAULT_DB_PATH))
).expanduser()

SCHEMA_VERSION = 1
STATUS_REGISTERED = "registered"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id        TEXT PRIMARY KEY,
    dataset       TEXT NOT NULL,
    filename      TEXT NOT NULL,
    year          INTEGER,
    period        TEXT,
    checksum      TEXT NOT NULL UNIQUE,
    disk_path     TEXT NOT NULL DEFAULT '',
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    source        TEXT NOT NULL DEFAULT '',
    source_url    TEXT NOT NULL DEFAULT '',
    retrieved_at  TEXT NOT NULL DEFAULT '',
    pdf_quality   TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'registered',
    registered_at TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_documents_dataset
    ON documents (dataset);
"""


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _connect():
    """Open a new SQLite connection with a row factory and busy timeout."""
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(_DB_PATH), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def _close(connection):
    if connection is not None:
        try:
            connection.close()
        except sqlite3.Error:
            pass


def _error(prefix, exc):
    return prefix + ": " + str(exc)


def _document_params(doc, now):
    """Validate an app-style document dict and return SQL parameter tuple."""
    doc_id = str(doc.get("id") or "").strip()
    dataset = str(doc.get("dataset") or "").strip()
    filename = str(doc.get("name") or "").strip()
    checksum = str(doc.get("checksum") or "").strip().lower()
    source = str(doc.get("method") or "").strip()

    if not doc_id:
        raise ValueError("missing document id")
    if not dataset:
        raise ValueError("missing dataset")
    if not filename:
        raise ValueError("missing original filename")
    if not source:
        raise ValueError("missing source")
    if len(checksum) != 64 or any(c not in "0123456789abcdef" for c in checksum):
        raise ValueError("checksum must be a 64-character lowercase SHA-256 hash")

    try:
        size_bytes = int(doc.get("size", 0))
    except (TypeError, ValueError):
        raise ValueError("file size must be an integer")
    if size_bytes < 0:
        raise ValueError("file size cannot be negative")

    year = doc.get("year")
    if year is not None:
        try:
            year = int(year)
        except (TypeError, ValueError):
            raise ValueError("reporting year must be an integer or empty")

    period = doc.get("sub")
    period = None if period is None else str(period)

    status = str(doc.get("status") or STATUS_REGISTERED).strip()
    if not status:
        status = STATUS_REGISTERED

    return (
        doc_id,
        dataset,
        filename,
        year,
        period,
        checksum,
        str(doc.get("disk_path") or ""),
        size_bytes,
        source,
        str(doc.get("source_url") or ""),
        str(doc.get("retrieved_at") or ""),
        str(doc.get("pdf_quality") or ""),
        status,
        str(doc.get("stored_at") or now),
        now,
    )


def _row_to_document(row):
    """Map a SQLite row back to the dict shape used by app.py."""
    return {
        "id": row["doc_id"],
        "dataset": row["dataset"],
        "name": row["filename"],
        "year": row["year"],
        "sub": row["period"],
        "checksum": row["checksum"],
        "disk_path": row["disk_path"],
        "size": row["size_bytes"],
        "method": row["source"],
        "source_url": row["source_url"],
        "retrieved_at": row["retrieved_at"],
        "pdf_quality": row["pdf_quality"],
        "status": row["status"],
        "stored_at": row["registered_at"],
        "updated_at": row["updated_at"],
    }


_INSERT_SQL = """
INSERT INTO documents (
    doc_id, dataset, filename, year, period, checksum, disk_path,
    size_bytes, source, source_url, retrieved_at, pdf_quality, status,
    registered_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def db_path():
    """Return the configured SQLite database path."""
    return _DB_PATH


def init_db():
    """
    Create the database directory, table and indexes if needed.

    Returns None on success, or a human-readable error string.
    """
    connection = None
    try:
        connection = _connect()
        with connection:
            connection.executescript(_SCHEMA)
            connection.execute("PRAGMA user_version = " + str(SCHEMA_VERSION))
        return None
    except (sqlite3.Error, OSError) as exc:
        return _error("Could not initialize registry database", exc)
    finally:
        _close(connection)


def load_documents():
    """
    Return (documents, error).

    ``documents`` is a list of app-style dicts ordered by dataset, period,
    and filename.  The caller should treat it as the authoritative snapshot.
    """
    connection = None
    try:
        connection = _connect()
        rows = connection.execute(
            """
            SELECT * FROM documents
            ORDER BY dataset,
                     CASE WHEN year IS NULL THEN 0 ELSE year END,
                     COALESCE(period, ''),
                     filename
            """
        ).fetchall()
        return [_row_to_document(row) for row in rows], None
    except sqlite3.Error as exc:
        return [], _error("Could not load document registry", exc)
    finally:
        _close(connection)


def find_by_checksum(checksum):
    """Return (document_or_None, error) for a SHA-256 checksum."""
    checksum = str(checksum or "").strip().lower()
    connection = None
    try:
        connection = _connect()
        row = connection.execute(
            "SELECT * FROM documents WHERE checksum = ?", (checksum,)
        ).fetchone()
        return (_row_to_document(row) if row is not None else None), None
    except sqlite3.Error as exc:
        return None, _error("Could not check the SHA-256 registry", exc)
    finally:
        _close(connection)


def find_by_name(dataset, filename):
    """Return (document_or_None, error) for a dataset/filename pair."""
    connection = None
    try:
        connection = _connect()
        row = connection.execute(
            "SELECT * FROM documents WHERE dataset = ? AND filename = ?",
            (str(dataset), str(filename)),
        ).fetchone()
        return (_row_to_document(row) if row is not None else None), None
    except sqlite3.Error as exc:
        return None, _error("Could not check the filename registry", exc)
    finally:
        _close(connection)


def register_document(doc):
    """
    Insert one document.

    Returns ``(status, error)`` where status is:
      "added"     - inserted
      "duplicate" - another row already has this SHA-256
      "error"     - invalid metadata or database failure
    """
    now = _now()
    try:
        params = _document_params(doc, now)
    except ValueError as exc:
        return "error", _error("Invalid document metadata", exc)

    connection = None
    try:
        connection = _connect()
        with connection:
            connection.execute(_INSERT_SQL, params)
        return "added", None
    except sqlite3.IntegrityError as exc:
        message = str(exc).lower()
        if "unique" in message and "checksum" in message:
            return "duplicate", None
        return "error", _error("Registry constraint rejected the document", exc)
    except sqlite3.Error as exc:
        return "error", _error("Could not register the document", exc)
    finally:
        _close(connection)


def replace_document(old_doc_id, doc):
    """
    Replace one registry row with new metadata inside one transaction.

    The old row's primary key may change because document IDs are derived from
    the SHA-256.  If the old row is absent, the new row is still inserted, so a
    session cache that predates the database can be repaired safely.

    Returns (success, error).
    """
    if not old_doc_id:
        return False, "Cannot replace a document without its old id."

    now = _now()
    try:
        params = _document_params(doc, now)
    except ValueError as exc:
        return False, _error("Invalid replacement metadata", exc)

    connection = None
    try:
        connection = _connect()
        with connection:
            connection.execute("DELETE FROM documents WHERE doc_id = ?", (old_doc_id,))
            connection.execute(_INSERT_SQL, params)
        return True, None
    except sqlite3.IntegrityError as exc:
        return False, _error("Registry constraint rejected the replacement", exc)
    except sqlite3.Error as exc:
        return False, _error("Could not replace the document", exc)
    finally:
        _close(connection)


def update_period(doc_id, year, period):
    """Update only a document's reporting period. Returns (success, error)."""
    if year is not None:
        try:
            year = int(year)
        except (TypeError, ValueError):
            return False, "Reporting year must be an integer or empty."
    period = None if period is None else str(period)

    connection = None
    try:
        connection = _connect()
        with connection:
            cursor = connection.execute(
                "UPDATE documents SET year = ?, period = ?, updated_at = ? "
                "WHERE doc_id = ?",
                (year, period, _now(), doc_id),
            )
            if cursor.rowcount == 0:
                return False, "Document not found in the registry."
        return True, None
    except sqlite3.Error as exc:
        return False, _error("Could not update the document period", exc)
    finally:
        _close(connection)


def delete_document(doc_id):
    """Delete one registry row. Returns (success, error)."""
    connection = None
    try:
        connection = _connect()
        with connection:
            cursor = connection.execute(
                "DELETE FROM documents WHERE doc_id = ?", (doc_id,)
            )
            if cursor.rowcount == 0:
                return False, "Document not found in the registry."
        return True, None
    except sqlite3.Error as exc:
        return False, _error("Could not delete the document", exc)
    finally:
        _close(connection)


def delete_all_documents():
    """Delete every registry row. Returns (deleted_count, error)."""
    connection = None
    try:
        connection = _connect()
        with connection:
            cursor = connection.execute("DELETE FROM documents")
            count = cursor.rowcount
        return count, None
    except sqlite3.Error as exc:
        return 0, _error("Could not clear the document registry", exc)
    finally:
        _close(connection)


def sync_documents(docs):
    """
    Insert session documents that are not already in the database.

    Used once at session start to import documents created by older versions
    of the app (or by the previous Task 01 session) into the authoritative
    registry.  Existing database rows are never overwritten.

    Returns (inserted_count, errors).
    """
    now = _now()
    inserted = 0
    errors = []
    connection = None
    try:
        connection = _connect()
        with connection:
            for doc in docs:
                name = str(doc.get("name") or "unnamed document")
                try:
                    params = _document_params(doc, now)
                except ValueError as exc:
                    errors.append(name + ": " + str(exc))
                    continue
                try:
                    cursor = connection.execute(
                        "INSERT OR IGNORE INTO documents ("
                        "doc_id, dataset, filename, year, period, checksum, "
                        "disk_path, size_bytes, source, source_url, "
                        "retrieved_at, pdf_quality, status, registered_at, "
                        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        params,
                    )
                    inserted += cursor.rowcount
                except sqlite3.Error as exc:
                    errors.append(name + ": " + str(exc))
        return inserted, errors
    except sqlite3.Error as exc:
        return inserted, errors + ["Could not sync documents: " + str(exc)]
    finally:
        _close(connection)


def count_documents():
    """Return (count, error)."""
    connection = None
    try:
        connection = _connect()
        row = connection.execute("SELECT COUNT(*) AS n FROM documents").fetchone()
        return int(row["n"]), None
    except sqlite3.Error as exc:
        return 0, _error("Could not count registry documents", exc)
    finally:
        _close(connection)
