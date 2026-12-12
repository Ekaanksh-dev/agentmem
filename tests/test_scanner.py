"""Tests for the agentmem scanner."""

import os
import tempfile
from pathlib import Path

from agentmem import scanner


def _make_project(files):
    """Create a temp root with the given {rel_path: content} files, return Path."""
    root = Path(tempfile.mkdtemp())
    for rel_path, content in files.items():
        p = root / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return root


def test_scan_project_finds_source_files():
    root = _make_project(
        {
            "a.py": "x = 1\n",
            "sub/b.js": "let y = 2;\n",
            "c.md": "# hi\n",
        }
    )
    try:
        found = scanner.scan_project(str(root))
        paths = {f["path"] for f in found}
        assert "a.py" in paths
        assert "sub/b.js" in paths
        assert "c.md" in paths
        for f in found:
            assert "hash" in f and "language" in f and "size" in f
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_scan_project_ignores_dirs():
    root = _make_project(
        {
            "main.py": "x = 1\n",
            ".git/config": "x\n",
            ".venv/lib/pkg.py": "x\n",
            "__pycache__/cached.pyc": "x\n",
            "node_modules/dep/index.js": "x\n",
            "dist/bundle.js": "x\n",
            ".pytest_cache/cache": "x\n",
        }
    )
    try:
        found = scanner.scan_project(str(root))
        paths = {f["path"] for f in found}
        assert "main.py" in paths
        assert ".git/config" not in paths
        assert ".venv/lib/pkg.py" not in paths
        assert "__pycache__/cached.pyc" not in paths
        assert "node_modules/dep/index.js" not in paths
        assert "dist/bundle.js" not in paths
        assert ".pytest_cache/cache" not in paths
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_scan_project_ignores_files():
    root = _make_project(
        {
            "keep.py": "x = 1\n",
            ".gitignore": "x\n",
            "package-lock.json": "{}",
            ".env": "SECRET=1\n",
        }
    )
    try:
        found = scanner.scan_project(str(root))
        paths = {f["path"] for f in found}
        assert "keep.py" in paths
        assert ".gitignore" not in paths
        assert "package-lock.json" not in paths
        assert ".env" not in paths
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_scan_project_skips_binary_and_oversize():
    root = _make_project(
        {
            "normal.py": "x = 1\n",
            "binary.bin": "\x00\x01\x02\x03binary",
        }
    )
    try:
        # write a >1MB file
        big = root / "big.py"
        big.write_text("x = 1\n" + " " * (scanner.MAX_FILE_SIZE + 1), encoding="utf-8")

        found = scanner.scan_project(str(root))
        paths = {f["path"] for f in found}
        assert "normal.py" in paths
        assert "binary.bin" not in paths
        assert "big.py" not in paths
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_hash_stability():
    root = _make_project({"a.py": "x = 1\n"})
    try:
        found = scanner.scan_project(str(root))
        h1 = found[0]["hash"]

        # same content again -> same hash
        found2 = scanner.scan_project(str(root))
        assert found2[0]["hash"] == h1

        # change content -> different hash
        (root / "a.py").write_text("x = 2\n", encoding="utf-8")
        found3 = scanner.scan_project(str(root))
        assert found3[0]["hash"] != h1
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_detect_language():
    cases = {
        "a.py": "python",
        "b.js": "javascript",
        "c.ts": "typescript",
        "Dockerfile": "docker",
        "d.md": "markdown",
        "e.xyz": "other",
    }
    root = Path(tempfile.mkdtemp())
    try:
        for name, expected in cases.items():
            p = root / name
            if name == "Dockerfile":
                p.write_text("FROM python\n")
            else:
                p.write_text("x\n")
            assert scanner.detect_language(p) == expected
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_secret_files_are_skipped():
    """Secret files (by name or content) never enter the DB."""
    import shutil
    from agentmem import scanner, db

    root = Path(tempfile.mkdtemp())
    conn = db.connect(root)
    try:
        # A normal file
        (root / "normal.py").write_text("x = 1\n")
        # A .env file by name
        (root / ".env").write_text('API_KEY="sk-secret123"\n')
        # A .pem file by name
        (root / "id_rsa").write_text("-----BEGIN PRIVATE KEY-----\nfake\n")
        # A file whose content matches the secret pattern
        (root / "config.py").write_text('API_KEY = "sk-1234567890abcdef"\n')

        found = scanner.scan_project(str(root))
        paths = {f["path"] for f in found}
        assert "normal.py" in paths
        assert ".env" not in paths
        assert "id_rsa" not in paths
        assert "config.py" not in paths

        # Sync to DB and confirm nothing leaked
        result = scanner.sync(conn, str(root))
        all_files = db.get_all_hashes(conn)
        assert ".env" not in all_files
        assert "id_rsa" not in all_files
        assert "config.py" not in all_files
        assert "normal.py" in all_files

        # Content of secret files never reaches the DB
        db_path = Path(root) / ".agentmem" / "project.db"
        if db_path.exists():
            count = 0
            with open(db_path, "rb") as f:
                data = f.read()
                count = data.count(b"AIza")
            assert count == 0, f"found {count} occurrences of AIza in DB"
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
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(1 if failed else 0)
