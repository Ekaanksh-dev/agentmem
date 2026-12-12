"""Tests for the agentmem database layer."""

import os
import tempfile
from pathlib import Path

from agentmem import db


def _conn():
    tmp = tempfile.mkdtemp()
    return db.connect(tmp), tmp


def test_connect_creates_schema_tables():
    conn, tmp = _conn()
    try:
        expected = {"project", "files", "modules", "changes", "metrics", "meta"}
        found = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert expected.issubset(found), f"missing tables: {expected - found}"
    finally:
        conn.close()


def test_upsert_and_get_all_hashes():
    conn, tmp = _conn()
    try:
        files = db.get_all_hashes(conn)
        assert files == {}

        db.upsert_file(conn, "a.py", "hash-a", "python", 10)
        db.upsert_file(conn, "sub/b.py", "hash-b", "python", 20)

        files = db.get_all_hashes(conn)
        assert files == {"a.py": "hash-a", "sub/b.py": "hash-b"}

        # update existing hash
        db.upsert_file(conn, "a.py", "hash-a2", "python", 11)
        assert db.get_all_hashes(conn)["a.py"] == "hash-a2"
    finally:
        conn.close()


def test_delete_missing():
    conn, tmp = _conn()
    try:
        db.upsert_file(conn, "keep.py", "h1", "python", 1)
        db.upsert_file(conn, "gone.py", "h2", "python", 1)

        removed = db.delete_missing(conn, {"keep.py"})
        assert removed == 1
        assert db.get_all_hashes(conn) == {"keep.py": "h1"}
    finally:
        conn.close()


def test_stale_files_tracking():
    conn, tmp = _conn()
    try:
        # no files -> no stale
        assert db.get_stale_files(conn) == []

        db.upsert_file(conn, "a.py", "hash-a", "python", 1)
        # no summary yet -> stale
        stale = db.get_stale_files(conn)
        assert len(stale) == 1
        assert stale[0]["path"] == "a.py"

        # after summary -> not stale
        db.set_summary(conn, "a.py", "a summary")
        assert db.get_stale_files(conn) == []

        # change hash without summary -> stale again
        db.upsert_file(conn, "a.py", "hash-a2", "python", 1)
        stale = db.get_stale_files(conn)
        assert len(stale) == 1
    finally:
        conn.close()


def test_changes_log_and_query():
    conn, tmp = _conn()
    try:
        db.add_change(conn, "a.py", "edited function", "refactor", "s1")
        db.add_change(conn, "b.py", "added test", "", "s2")
        db.add_change(conn, "a.py", "second edit", "fix", "s1")

        rows = db.get_changes_since(conn, "2000-01-01T00:00:00+00:00")
        assert len(rows) == 3
        assert rows[0]["file"] == "a.py"
        assert rows[-1]["file"] == "a.py"

        # filtering by time works
        late = db.get_changes_since(conn, rows[-1]["time"])
        assert len(late) == 0
    finally:
        conn.close()


def test_metrics_logging():
    conn, tmp = _conn()
    try:
        db.log_metric(conn, "tool_call", "get_overview")
        db.log_metric(conn, "llm_call", "file:a.py")
        db.log_metric(conn, "llm_tokens", "1234")

        rows = conn.execute(
            "SELECT event, COUNT(*) AS n FROM metrics GROUP BY event ORDER BY event"
        ).fetchall()
        events = {r["event"]: r["n"] for r in rows}
        assert events["tool_call"] == 1
        assert events["llm_call"] == 1
        assert events["llm_tokens"] == 1
    finally:
        conn.close()


def test_project_brief_crud():
    conn, tmp = _conn()
    try:
        assert db.get_project(conn) is None

        db.set_project(conn, "myproj", "brief text")
        proj = db.get_project(conn)
        assert proj["name"] == "myproj"
        assert proj["summary"] == "brief text"

        db.set_project(conn, "myproj", "updated brief")
        proj = db.get_project(conn)
        assert proj["summary"] == "updated brief"
    finally:
        conn.close()


def test_module_crud():
    conn, tmp = _conn()
    try:
        assert db.get_modules(conn) == []

        db.set_module(conn, "src/agentmem", "summary text", "a.py,b.py")
        modules = db.get_modules(conn)
        assert len(modules) == 1
        assert modules[0]["name"] == "src/agentmem"
        assert modules[0]["summary"] == "summary text"

        db.set_module(conn, "src/agentmem", "summary text v2", "a.py")
        modules = db.get_modules(conn)
        assert len(modules) == 1
        assert modules[0]["summary"] == "summary text v2"

        removed = db.delete_modules_except(conn, {"other"})
        assert removed == 1
        assert db.get_modules(conn) == []
    finally:
        conn.close()


def test_meta_get_set():
    conn, tmp = _conn()
    try:
        assert db.get_meta(conn, "missing") is None
        db.set_meta(conn, "project_mode", "fallback")
        assert db.get_meta(conn, "project_mode") == "fallback"
        db.set_meta(conn, "project_mode", "gemini")
        assert db.get_meta(conn, "project_mode") == "gemini"
    finally:
        conn.close()


if __name__ == "__main__":
    import traceback

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception:
            failed += 1
            print(f"FAIL {t.__name__}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(1 if failed else 0)
