import ast
import hashlib
import os
import re
import time
from pathlib import Path

from . import db

MODEL = os.environ.get("AGENTMEM_MODEL", "gemini-3.5-flash-lite")
MAX_CHARS = 12000   # only send the first ~12k characters of a file to the LLM
MAX_DIGEST = 30000  # cap on how much summary text goes into the brief prompt

PROMPT = """You are documenting a codebase for another AI agent.
Write a summary of this file in 1-2 sentences (max 40 words).
Say what the file does and name its key functions or classes.
No preamble, no markdown.

File: {path}
Language: {language}

{content}
"""

PROJECT_PROMPT = """You are writing the single project brief that other AI coding
agents will read INSTEAD of exploring the code. Use the file summaries below.
Write at most 200 words as short plain paragraphs, covering:
- what the project does
- tech stack
- how it is organised (main folders and their roles)
- entry points and the main flow
- anything an agent must be careful about
No preamble, no markdown headings.

Project: {name}

File summaries:
{digest}
"""


def get_client():
    """Return a Gemini client, or None if no API key is set."""
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        return None
    from google import genai
    return genai.Client(api_key=key)


def _generate(client, prompt: str) -> str:
    """Call Gemini, retrying on rate limits (429) and overload (503)."""
    for attempt in range(4):
        try:
            response = client.models.generate_content(model=MODEL, contents=prompt)
            return response.text.strip()
        except Exception as e:
            msg = str(e)
            retryable = "429" in msg or "503" in msg
            if not retryable or attempt == 3:
                raise
            m = re.search(r"retry in (\d+)", msg)  # Google says how long to wait
            wait = int(m.group(1)) + 1 if m else 5 * (attempt + 1)
            time.sleep(min(wait, 60))


def llm_summary(client, path, language, content) -> str:
    return _generate(client, PROMPT.format(
        path=path, language=language, content=content[:MAX_CHARS]))


def fallback_summary(path, language, content) -> str:
    """No-LLM summary: used for testing when there is no API key."""
    if language == "python":
        try:
            tree = ast.parse(content)
            parts = []
            doc = ast.get_docstring(tree)
            if doc:
                parts.append(doc.strip().splitlines()[0])
            names = [
                n.name for n in tree.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            ]
            if names:
                parts.append("Defines: " + ", ".join(names[:8]))
            if parts:
                return " ".join(parts)
        except SyntaxError:
            pass

    lines = [l.strip() for l in content.splitlines() if l.strip()]
    preview = " | ".join(lines[:3])[:150]
    return f"{language} file. Starts with: {preview}" if preview else f"Empty {language} file."


def summarize_stale(conn, root: str, limit: int | None = None) -> dict:
    """Summarize only the files whose summary is missing or outdated."""
    client = get_client()
    stale = db.get_stale_files(conn)
    if limit:
        stale = stale[:limit]

    done = failed = 0
    errors = []
    for row in stale:
        path, language = row["path"], row["language"]
        try:
            content = (Path(root) / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        if client:
            try:
                summary = llm_summary(client, path, language, content)
            except Exception as e:
                failed += 1
                errors.append(f"{path}: {type(e).__name__}: {e}")
                continue  # leave it stale so the next run retries it
        else:
            summary = fallback_summary(path, language, content)

        db.set_summary(conn, path, summary)
        done += 1

    return {
        "summarized": done,
        "failed": failed,
        "mode": "gemini" if client else "fallback",
        "first_error": errors[0] if errors else None,
    }


def _basis(rows) -> str:
    """Fingerprint of all file summaries. Same fingerprint = brief is current."""
    h = hashlib.sha256()
    for r in rows:
        h.update(f"{r['path']}\0{r['summary']}\n".encode())
    return h.hexdigest()

def fallback_project(rows) -> str:
    parts = [f"{len(rows)} modules."]
    for r in rows:
        parts.append(f"{r['name']}: {r['summary'][:80]}")
    return " ".join(parts)


def summarize_project(conn, root: str, force: bool = False) -> dict:
    """Write ONE project brief from the module summaries. Reads no source files."""
    rows = db.get_modules(conn)
    if not rows:
        return {"status": "skipped", "reason": "no module summaries yet"}

    client = get_client()
    mode = "gemini" if client else "fallback"
    h = hashlib.sha256()
    for r in rows:
        h.update(f"{r['name']}\0{r['summary']}\n".encode())
    basis = h.hexdigest()

    if (mode == "fallback" and not force
            and db.get_meta(conn, "project_mode") == "gemini"):
        return {"status": "skipped",
                "reason": "no API key, keeping the existing Gemini brief"}
    if (not force
            and db.get_meta(conn, "project_basis") == basis
            and db.get_meta(conn, "project_mode") == mode):
        return {"status": "unchanged"}

    name = Path(root).resolve().name
    if client:
        digest = "\n".join(f"{r['name']}: {r['summary']}" for r in rows)
        try:
            text = _generate(client, PROJECT_PROMPT.format(
                name=name, digest=digest[:MAX_DIGEST]))
        except Exception as e:
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"}
    else:
        text = fallback_project(rows)

    db.set_project(conn, name, text)
    db.set_meta(conn, "project_basis", basis)
    db.set_meta(conn, "project_mode", mode)
    return {"status": "written", "mode": mode}

MODULE_PROMPT = """You are documenting one module (a folder) of a codebase
for other AI agents. Write at most 60 words: what this module is responsible
for, its key files and functions, and how it connects to other parts.
No preamble, no markdown.

Module: {name}

File summaries:
{digest}
"""


def _module_of(path: str) -> str:
    return path.rpartition("/")[0] or "(root)"


def fallback_module(rows) -> str:
    names = [r["path"].rpartition("/")[2] for r in rows[:10]]
    return "Files: " + ", ".join(names) + "."


def summarize_modules(conn, force: bool = False) -> dict:
    """Rewrite a module summary ONLY if one of its file summaries changed."""
    rows = conn.execute(
        "SELECT path, summary FROM files WHERE summary IS NOT NULL ORDER BY path"
    ).fetchall()
    groups = {}
    for r in rows:
        groups.setdefault(_module_of(r["path"]), []).append(r)

    client = get_client()
    mode = "gemini" if client else "fallback"
    rewritten, failed = [], []

    for name, members in groups.items():
        basis = _basis(members)
        old_mode = db.get_meta(conn, f"module_mode:{name}")
        same = db.get_meta(conn, f"module_basis:{name}") == basis
        if not force and mode == "fallback" and old_mode == "gemini":
            continue  # never overwrite a Gemini summary with a fallback one
        if not force and same and old_mode == mode:
            continue  # nothing changed in this module: no LLM call

        if client:
            digest = "\n".join(f"{r['path']}: {r['summary'][:200]}" for r in members)
            try:
                text = _generate(client, MODULE_PROMPT.format(
                    name=name, digest=digest[:MAX_DIGEST]))
            except Exception as e:
                failed.append(f"{name}: {type(e).__name__}")
                continue  # stays stale, retried on the next run
        else:
            text = fallback_module(members)

        db.set_module(conn, name, text, ",".join(r["path"] for r in members))
        db.set_meta(conn, f"module_basis:{name}", basis)
        db.set_meta(conn, f"module_mode:{name}", mode)
        rewritten.append(name)

    removed = db.delete_modules_except(conn, set(groups))
    return {"rewritten": rewritten, "failed": failed,
            "removed": removed, "mode": mode}