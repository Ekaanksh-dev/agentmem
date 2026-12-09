import ast
import hashlib
import os
import time
from pathlib import Path

from . import db

MODEL = os.environ.get("AGENTMEM_MODEL", "gemini-3.5-flash-lite")
MAX_CHARS = 12000  

PROMPT = """You are documenting a codebase for another AI agent.
Write a summary of this file in 1-2 sentences (max 40 words).
Say what the file does and name its key functions or classes.
No preamble, no markdown.

File: {path}
Language: {language}

{content}
"""


def get_client():
    """Return a Gemini client, or None if no API key is set."""
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        return None
    from google import genai
    return genai.Client(api_key=key)

def _generate(client, prompt, tries=4):
    """Call Gemini, retrying temporary errors (503/429) with a growing pause."""
    for i in range(tries):
        try:
            return client.models.generate_content(
                model=MODEL, contents=prompt
            ).text.strip()
        except Exception as e:
            temporary = any(c in str(e) for c in# only send the first ~12k characters of a file to the LLM
                            ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED"))
            if not temporary or i == tries - 1:
                raise
            time.sleep(2 * 2 ** i)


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

MAX_DIGEST = 30000 

PROJECT_PROMPT = """You are writing the single project brief that other AI coding
agents will read INSTEAD of exploring the code. Use only the facts below.
Write at most 150 words as short plain paragraphs covering:
- what the project does
- tech stack (infer it from the languages and the file summaries)
- main folders and what each is for
- entry points and how the main pieces connect
Rules: state only what is known. If something is unknown, leave it out and
never write that it is unknown or unclear. Do not give advice or warnings.
No preamble, no markdown headings.

Project: {name}
Languages: {languages}

File summaries:
{digest}
"""

def _basis(rows) -> str:
    """Fingerprint of all file summaries. Same fingerprint = brief is current."""
    h = hashlib.sha256()
    for r in rows:
        h.update(f"{r['path']}\0{r['summary']}\n".encode())
    return h.hexdigest()


def fallback_project(rows) -> str:
    """No-LLM brief for testing: just lists folders and their files."""
    mods = {}
    for r in rows:
        folder, _, name = r["path"].rpartition("/")
        mods.setdefault(folder or "(root)", []).append(name)
    parts = [f"{len(rows)} summarized files."]
    for folder, names in sorted(mods.items()):
        parts.append(f"{folder}: {', '.join(names[:6])}.")
    return " ".join(parts)


def summarize_project(conn, root: str, force: bool = False) -> dict:
    """Write ONE project brief from the file summaries. Reads no source files."""
    rows = conn.execute(
        "SELECT path, summary FROM files WHERE summary IS NOT NULL ORDER BY path"
    ).fetchall()
    if not rows:
        return {"status": "skipped", "reason": "no file summaries yet"}

    client = get_client()
    mode = "gemini" if client else "fallback"
    basis = _basis(rows)

    if (not force
            and db.get_meta(conn, "project_basis") == basis
            and db.get_meta(conn, "project_mode") == mode):
        return {"status": "unchanged"}

    langs = conn.execute(
        "SELECT language, COUNT(*) AS n FROM files GROUP BY language ORDER BY n DESC"
    ).fetchall()
    languages = ", ".join(f"{r['language']} ({r['n']})" for r in langs)


    name = Path(root).resolve().name
    if client:
        digest = "\n".join(f"{r['path']}: {r['summary'][:200]}" for r in rows)
        try:
            response = client.models.generate_content(
                model=MODEL,
                contents=PROJECT_PROMPT.format(
                    name=name, languages=languages, digest=digest[:MAX_DIGEST]
                ),
            )
            text = response.text.strip()
        except Exception as e:
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"}
    else:
        text = fallback_project(rows)

    db.set_project(conn, name, text)
    db.set_meta(conn, "project_basis", basis)
    db.set_meta(conn, "project_mode", mode)
    return {"status": "written", "mode": mode}
