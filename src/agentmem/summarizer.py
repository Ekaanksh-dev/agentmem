import ast
import os
from pathlib import Path

from . import db

MODEL = os.environ.get("AGENTMEM_MODEL", "gemini-2.5-flash")
MAX_CHARS = 12000  # only send the first ~12k characters of a file to the LLM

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


def llm_summary(client, path, language, content) -> str:
    response = client.models.generate_content(
        model=MODEL,
        contents=PROMPT.format(
            path=path, language=language, content=content[:MAX_CHARS]
        ),
    )
    return response.text.strip()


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
