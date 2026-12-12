import hashlib
import os
import re
from pathlib import Path

from . import db

IGNORE_DIRS = {
    ".git", ".agentmem", ".claude", ".claude.off", "node_modules", "__pycache__",
    ".venv", "venv", "dist", "build", ".idea", ".vscode", ".next", "target",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
}

IGNORE_FILES = {".gitignore", "package-lock.json", "yarn.lock", "poetry.lock",
                "CLAUDE.md", "AGENTS.md", "CLAUDE.md.off"}

MAX_FILE_SIZE = 1_000_000  # skip files over ~1 MB

# Filename patterns whose files are never summarized or stored in the DB.
SECRET_NAME_PREFIXES = (".env", "id_rsa")
SECRET_NAME_SUFFIXES = (".pem", ".key")

SECRET_CONTENT_RE = re.compile(
    r"(?i)(api[_-]?key|secret|token|password)\s*[=:]\s*\S{12,}")


def is_secret_file(path: Path) -> bool:
    """Return True if a file looks like it contains secrets.

    Checks both the filename (e.g. .env*, *.pem, *.key, id_rsa*) and the
    first 4 KB of content for key=secret patterns. Never reads more than
    4 KB and never logs the content.
    """
    name = path.name
    if any(name.startswith(p) for p in SECRET_NAME_PREFIXES):
        return True
    if any(name.endswith(s) for s in SECRET_NAME_SUFFIXES):
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        if SECRET_CONTENT_RE.search(head.decode("utf-8", errors="replace")):
            return True
    except OSError:
        pass
    return False

LANGUAGES = {
    ".py": "python", ".js": "javascript", ".ts": "typescript",
    ".jsx": "javascript", ".tsx": "typescript", ".java": "java",
    ".go": "go", ".rs": "rust", ".c": "c", ".h": "c", ".cpp": "cpp",
    ".cs": "csharp", ".rb": "ruby", ".php": "php", ".sh": "shell",
    ".sql": "sql", ".html": "html", ".css": "css", ".json": "json",
    ".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".md": "markdown",
}


def detect_language(path: Path) -> str:
    if path.name == "Dockerfile":
        return "docker"
    return LANGUAGES.get(path.suffix.lower(), "other")


def is_binary(path: Path) -> bool:
    """A file with a NUL byte in its first 1 KB is treated as binary."""
    with open(path, "rb") as f:
        return b"\x00" in f.read(1024)


def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def scan_project(root: str) -> list[dict]:
    """Walk the project and return info about every useful source file."""
    root_path = Path(root).resolve()
    found = []

    for dirpath, dirnames, filenames in os.walk(root_path):
        # edit the list in place so os.walk skips ignored folders entirely
        dirnames[:] = [d for d in dirnames
               if d not in IGNORE_DIRS and not d.endswith(".egg-info")]
        
        for name in filenames:
            if name in IGNORE_FILES:
                continue
            full = Path(dirpath) / name
            if is_secret_file(full):
                continue
            try:
                size = full.stat().st_size
                if size == 0 or size > MAX_FILE_SIZE:
                    continue
                if is_binary(full):
                    continue
                found.append({
                    "path": full.relative_to(root_path).as_posix(),
                    "hash": hash_file(full),
                    "language": detect_language(full),
                    "size": size,
                })
            except OSError:
                continue  # unreadable file, skip it

    return found


def sync(conn, root: str) -> dict:
    """Compare disk with the DB. Only new or changed files get written."""
    known = db.get_all_hashes(conn)
    found = scan_project(root)

    added = changed = unchanged = 0
    for f in found:
        old_hash = known.get(f["path"])
        if old_hash is None:
            added += 1
        elif old_hash != f["hash"]:
            changed += 1
        else:
            unchanged += 1
            continue  # nothing to update
        db.upsert_file(conn, f["path"], f["hash"], f["language"], f["size"])

    removed = db.delete_missing(conn, {f["path"] for f in found})
    return {"added": added, "changed": changed,
            "unchanged": unchanged, "removed": removed}
