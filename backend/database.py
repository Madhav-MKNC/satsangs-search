import os
import sqlite3
import threading

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "database", "fingerprints.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY,
    relative_path TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    extension TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    modified_time REAL NOT NULL,
    duration REAL,
    indexed_at TEXT,
    fingerprint_status TEXT NOT NULL DEFAULT 'pending',
    content_hash TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS fingerprints (
    fingerprint_hash INTEGER NOT NULL,
    recording_id INTEGER NOT NULL,
    timestamp REAL NOT NULL,
    PRIMARY KEY (fingerprint_hash, recording_id, timestamp)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_fingerprints_recording ON fingerprints(recording_id);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect(fast=False):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=" + ("OFF" if fast else "NORMAL"))
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-64000")
    conn.execute("PRAGMA mmap_size=1073741824")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = connect()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


def reset_files():
    """Delete the index database files.

    Used when the fingerprint algorithm changes. Returns True on success;
    False if a file is locked (another connection holds the database).
    """
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(DB_PATH + suffix)
        except FileNotFoundError:
            continue
        except OSError:
            return False
    return True


def get_meta(conn, key):
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return row["value"] if row else None


def set_meta(conn, key, value):
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def stats(conn):
    row = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN fingerprint_status = 'indexed' THEN 1 ELSE 0 END) AS indexed, "
        "SUM(CASE WHEN fingerprint_status = 'failed' THEN 1 ELSE 0 END) AS failed, "
        "COALESCE(SUM(CASE WHEN fingerprint_status = 'indexed' THEN duration ELSE 0 END), 0) AS duration "
        "FROM recordings"
    ).fetchone()
    fp = fingerprint_count(conn)
    return {
        "total": row["total"],
        "indexed": row["indexed"] or 0,
        "failed": row["failed"] or 0,
        "duration": row["duration"] or 0,
        "fingerprints": fp,
    }


FP_COUNT_KEY = "fingerprint_count"
_count_lock = threading.Lock()


def fingerprint_count(conn):
    value = get_meta(conn, FP_COUNT_KEY)
    if value is not None:
        try:
            return int(value)
        except ValueError:
            pass
    # Only one request pays for the initial full count; the rest wait for it.
    with _count_lock:
        value = get_meta(conn, FP_COUNT_KEY)
        if value is not None:
            try:
                return int(value)
            except ValueError:
                pass
        count = conn.execute("SELECT COUNT(*) FROM fingerprints").fetchone()[0]
        with conn:
            set_meta(conn, FP_COUNT_KEY, count)
        return count


def ensure_fingerprint_count(conn):
    """Populate the counter once so later stats calls stay O(1)."""
    if get_meta(conn, FP_COUNT_KEY) is not None:
        return
    has_any = conn.execute("SELECT 1 FROM fingerprints LIMIT 1").fetchone() is not None
    count = 0
    if has_any:
        count = conn.execute("SELECT COUNT(*) FROM fingerprints").fetchone()[0]
    with conn:
        set_meta(conn, FP_COUNT_KEY, count)


def adjust_fingerprint_count(conn, delta):
    """Call inside the caller's transaction after inserts/deletes."""
    if delta == 0:
        return
    value = get_meta(conn, FP_COUNT_KEY)
    if value is None:
        return
    try:
        current = int(value)
    except ValueError:
        return
    set_meta(conn, FP_COUNT_KEY, max(0, current + delta))
