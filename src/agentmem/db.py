import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_DIR = ".agentmem"
DB_NAME = "project.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS project (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    name         TEXT,
    summary      TEXT,
    tech_stack   TEXT,
    entry_points TEXT,
    updated_at   TEXT
);

CREATE TABLE IF NOT EXISTS files (
    path          TEXT PRIMARY KEY,
    hash          TEXT NOT NULL,
    language      TEXT,
    size          INTEGER,
    summary       TEXT,
    summary_hash  TEXT,
    last_analyzed TEXT
);

CREATE TABLE IF NOT EXISTS modules (
    name    TEXT PRIMARY KEY,
    summary TEXT,
    files   TEXT
);

CREATE TABLE IF NOT EXISTS changes (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    file    TEXT NOT NULL,
    summary TEXT NOT NULL,
    reason  TEXT,
    session TEXT,
    time    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    event  TEXT NOT NULL,
    detail TEXT,
    time   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE INDEX IF NOT EXISTS idx_changes_session ON changes(session);
CREATE INDEX IF NOT EXISTS idx_changes_file ON changes(file);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(root: str) -> sqlite3.Connection:
    """Open (or create) the memory DB inside <root>/.agentmem/."""
    db_dir = Path(root) / DB_DIR
    db_dir.mkdir(exist_ok=True)
    conn = sqlite3.connect(db_dir / DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


# ---------- files ----------

def get_all_hashes(conn) -> dict[str, str]:
    """{path: hash} for every file we already know."""
    rows = conn.execute("SELECT path, hash FROM files").fetchall()
    return {r["path"]: r["hash"] for r in rows}


def upsert_file(conn, path, file_hash, language, size):
    """Insert a new file or update its hash. Keeps the old summary
    (it becomes 'stale' because summary_hash no longer matches hash)."""
    conn.execute(
        """
        INSERT INTO files (path, hash, language, size)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            hash = excluded.hash,
            language = excluded.language,
            size = excluded.size
        """,
        (path, file_hash, language, size),
    )
    conn.commit()


def delete_missing(conn, existing_paths: set[str]) -> int:
    """Remove rows for files that no longer exist on disk."""
    known = set(get_all_hashes(conn))
    gone = known - existing_paths
    for p in gone:
        conn.execute("DELETE FROM files WHERE path = ?", (p,))
    conn.commit()
    return len(gone)


def get_stale_files(conn) -> list[sqlite3.Row]:
    """Files with no summary, or whose summary was written for an older hash."""
    return conn.execute(
        """
        SELECT path, language FROM files
        WHERE summary IS NULL OR summary_hash IS NOT hash
        """
    ).fetchall()


def set_summary(conn, path, summary):
    """Store a summary and mark it as matching the file's current hash."""
    conn.execute(
        """
        UPDATE files
        SET summary = ?, summary_hash = hash, last_analyzed = ?
        WHERE path = ?
        """,
        (summary, now(), path),
    )
    conn.commit()


def get_file(conn, path):
    return conn.execute("SELECT * FROM files WHERE path = ?", (path,)).fetchone()


# ---------- changes (written by the AI through record_change) ----------

def add_change(conn, file, summary, reason, session):
    conn.execute(
        "INSERT INTO changes (file, summary, reason, session, time) VALUES (?,?,?,?,?)",
        (file, summary, reason, session, now()),
    )
    conn.commit()


def get_changes_since(conn, since_time: str):
    return conn.execute(
        "SELECT * FROM changes WHERE time > ? ORDER BY time", (since_time,)
    ).fetchall()


# ---------- metrics (for your benchmark) ----------

def log_metric(conn, event, detail=""):
    conn.execute(
        "INSERT INTO metrics (event, detail, time) VALUES (?,?,?)",
        (event, detail, now()),
    )
    conn.commit()
# ---------- project brief ----------

def get_meta(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn, key, value):
    conn.execute(
        """
        INSERT INTO meta (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )
    conn.commit()


def get_project(conn):
    return conn.execute("SELECT * FROM project WHERE id = 1").fetchone()


def set_project(conn, name, summary):
    conn.execute(
        """
        INSERT INTO project (id, name, summary, updated_at) VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name = excluded.name,
            summary = excluded.summary,
            updated_at = excluded.updated_at
        """,
        (name, summary, now()),
    )
    conn.commit()

# ---------- module summaries ----------

def get_modules(conn):
    return conn.execute("SELECT name, summary FROM modules ORDER BY name").fetchall()


def set_module(conn, name, summary, files):
    conn.execute(
        """
        INSERT INTO modules (name, summary, files) VALUES (?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET
            summary = excluded.summary, files = excluded.files
        """,
        (name, summary, files),
    )
    conn.commit()


def delete_modules_except(conn, names: set) -> int:
    """Drop modules whose folder no longer exists."""
    known = {r["name"] for r in conn.execute("SELECT name FROM modules")}
    gone = known - names
    for n in gone:
        conn.execute("DELETE FROM modules WHERE name = ?", (n,))
    conn.commit()
    return len(gone)
