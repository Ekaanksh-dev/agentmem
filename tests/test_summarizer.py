"""Tests for token-budget summarization and get_overview caps."""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from agentmem import db, summarizer, tools
from agentmem.tools import MAX_MODULES_IN_OVERVIEW


class FakeClient:
    """A fake Gemini client that never touches the network."""

    class Models:
        @staticmethod
        def generate_content(model, contents):
            return type("Response", (), {"text": "fake summary."})()

    models = Models()


def _make_conn_and_files(n_files=6):
    """Create a temp DB and n_files stale Python files, return (conn, root)."""
    root = tempfile.mkdtemp()
    conn = db.connect(root)
    for i in range(n_files):
        p = Path(root) / f"file{i}.py"
        p.write_text(f'"""Module {i} docstring."""\n\ndef f{i}():\n    return {i}\n')
        db.upsert_file(conn, f"file{i}.py", f"hash-{i}", "python", 100)
    return conn, root


def _stale_count(conn):
    return len(db.get_stale_files(conn))


def test_budget_defers_files_and_stays_stale():
    """Small budget defers some files; deferred items stay stale (not fresh)."""
    conn, root = _make_conn_and_files(6)
    try:
        client = FakeClient()
        # Tiny budget: only 1 file fits (prompt ~100+ tokens each)
        result = summarizer.summarize_stale(
            conn, root, token_budget=100, client=client)
        assert result["deferred"] > 0, f"expected deferred>0, got {result}"
        # Deferred items still stale
        assert _stale_count(conn) == result["deferred"], (
            f"expected {result['deferred']} stale, got {_stale_count(conn)}")
        # Nothing marked fresh without a summary
        for row in conn.execute("SELECT path, summary, hash, summary_hash "
                                "FROM files").fetchall():
            if row["summary"] is not None:
                assert row["summary_hash"] == row["hash"], (
                    f"{row['path']} has summary but mismatched hash")
    finally:
        conn.close()
        import shutil
        shutil.rmtree(root, ignore_errors=True)


def test_budget_second_run_completes_deferred():
    """Second run with enough budget completes previously deferred files."""
    conn, root = _make_conn_and_files(6)
    try:
        client = FakeClient()
        # First run: tiny budget defers most
        r1 = summarizer.summarize_stale(
            conn, root, token_budget=50, client=client)
        assert r1["deferred"] > 0, f"expected deferred>0, got {r1}"
        stale_after_1 = _stale_count(conn)

        # Second run: huge budget completes everything
        r2 = summarizer.summarize_stale(
            conn, root, token_budget=100000, client=client)
        assert r2["deferred"] == 0, f"expected 0 deferred, got {r2}"
        assert _stale_count(conn) == 0, (
            f"expected 0 stale after second run, got {_stale_count(conn)}")
        assert r2["summarized"] >= stale_after_1, (
            "second run should complete previously deferred files")
    finally:
        conn.close()
        import shutil
        shutil.rmtree(root, ignore_errors=True)


def test_load_env_does_not_override_shell_vars():
    """_load_env() reads <root>/.env but never overrides shell-set vars."""
    import shutil
    root = tempfile.mkdtemp()
    try:
        (Path(root) / ".env").write_text("GEMINI_API_KEY=from_env_file\nOTHER=from_env\n")
        os.environ["GEMINI_API_KEY"] = "from_shell"
        try:
            summarizer._load_env(root)
            assert os.environ["GEMINI_API_KEY"] == "from_shell", (
                "_load_env() overrode shell-set GEMINI_API_KEY")
            assert os.environ["OTHER"] == "from_env", (
                "_load_env() should set OTHER from .env")
        finally:
            del os.environ["GEMINI_API_KEY"]
            os.environ.pop("OTHER", None)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_get_overview_under_module_cap():
    """200 fake modules still produce an overview under MAX_MODULES_IN_OVERVIEW."""
    root = tempfile.mkdtemp()
    conn = db.connect(root)
    try:
        # Insert 200 files across 200 modules (root level)
        for i in range(200):
            p = Path(root) / f"mod{i}.py"
            p.write_text(f"x = {i}\n")
            db.upsert_file(conn, f"mod{i}.py", f"h{i}", "python", 10)
            db.set_module(conn, f"(root)", f"module {i} summary", f"mod{i}.py")

        overview = tools.get_overview(conn)
        # Count module lines in the overview
        module_lines = [l for l in overview.splitlines()
                        if l.startswith("  ")]
        assert len(module_lines) <= MAX_MODULES_IN_OVERVIEW, (
            f"overview lists {len(module_lines)} modules, cap is "
            f"{MAX_MODULES_IN_OVERVIEW}")
    finally:
        conn.close()
        import shutil
        shutil.rmtree(root, ignore_errors=True)


def test_no_key_never_overwrites_gemini_summaries():
    """Build with a fake (Gemini) client, then re-run with no client:
    existing Gemini summaries must be left untouched."""
    import shutil

    conn, root = _make_conn_and_files(3)
    try:
        client = FakeClient()
        r = summarizer.summarize_stale(conn, root, client=client)
        assert r["summarized"] == 3, r
        before = {
            row["path"]: row["summary"]
            for row in conn.execute("SELECT path, summary FROM files").fetchall()
        }

        # Module summaries and project brief written through the client.
        mm = summarizer.summarize_modules(conn, root, client=client)
        assert mm["rewritten"] == ["(root)"], mm
        old_mode = conn.execute(
            "SELECT value FROM meta WHERE key = 'module_mode:(root)'"
        ).fetchone()["value"]
        assert old_mode == "gemini", old_mode
        p = summarizer.summarize_project(conn, root, client=client)
        assert p["status"] == "written", p
        assert conn.execute(
            "SELECT value FROM meta WHERE key = 'project_mode'"
        ).fetchone()["value"] == "gemini"
        proj_before = conn.execute(
            "SELECT summary FROM project WHERE id = 1"
        ).fetchone()["summary"]

        # Make one file stale while keeping its (Gemini-written) summary.
        db.upsert_file(conn, "file0.py", "new-hash-0", "python", 100)

        # Re-run everything with NO client: nothing Gemini-written may change.
        r2 = summarizer.summarize_stale(conn, root, client=None)
        assert r2["summarized"] == 0, r2  # file0 has a summary: skipped
        file0 = conn.execute(
            "SELECT summary FROM files WHERE path = 'file0.py'"
        ).fetchone()["summary"]
        assert file0 == before["file0.py"], "Gemini summary was overwritten"

        mm2 = summarizer.summarize_modules(conn, root, client=None)
        assert mm2["rewritten"] == [], mm2
        p2 = summarizer.summarize_project(conn, root, client=None)
        assert p2["status"] == "skipped", p2
        proj_after = conn.execute(
            "SELECT summary FROM project WHERE id = 1"
        ).fetchone()["summary"]
        assert proj_after == proj_before, "Gemini project brief was overwritten"
    finally:
        conn.close()
        shutil.rmtree(root, ignore_errors=True)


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
    print(f"\n{len(tests) - failed}/{len(tests)} summarizer tests passed")
    sys.exit(1 if failed else 0)
