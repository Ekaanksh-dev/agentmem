import ast
import hashlib
import os
import re
import time
import warnings
from pathlib import Path

from . import db

MODEL = os.environ.get("AGENTMEM_MODEL", "gemini-3.5-flash-lite")
MAX_CHARS = 12000   # only send the first ~12k characters of a file to the LLM
MAX_DIGEST = 30000  # cap on how much summary text goes into the brief prompt
DEFAULT_MAX_TOKENS_PER_REFRESH = 40000  # safety cap on tokens spent per refresh run

# Real output tokens spent in the current refresh run. Accumulated by _generate
# and logged once (as "refresh:N") at the end of tools.refresh, then reset to 0.
TOKENS_USED = 0

# Real token counting via Gemini's local tokenizer (no API call needed).
# Models not supported by the local tokenizer map to the closest supported variant.
_TOKENIZER_MODEL_MAP: dict[str, str] = {
    "gemini-3.5-flash-lite": "gemini-2.5-flash-lite",
    "gemini-3.5-flash": "gemini-3.5-flash",
    "gemini-3.1-flash-lite": "gemini-2.5-flash-lite",
    "gemini-1.5-flash": "gemini-2.5-flash",
    "gemini-1.5-pro": "gemini-2.5-pro",
    "gemini-pro": "gemini-2.5-pro",
}
_TOKENIZER_CACHE: dict = {}


def _resolve_tokenizer_model(model_name: str | None = None) -> str:
    """Map a model name to the closest one supported by the local tokenizer."""
    name = model_name or MODEL
    return _TOKENIZER_MODEL_MAP.get(name, name)


def _get_tokenizer(model_name: str | None = None):
    """Return a cached LocalTokenizer for the given model, or None if unavailable."""
    name = _resolve_tokenizer_model(model_name)
    if name in _TOKENIZER_CACHE:
        return _TOKENIZER_CACHE[name]
    try:
        from google.genai import local_tokenizer
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tok = local_tokenizer.LocalTokenizer(model_name=name)
        _TOKENIZER_CACHE[name] = tok
        return tok
    except Exception:
        _TOKENIZER_CACHE[name] = None
        return None


def _count_tokens(text: str, model_name: str | None = None) -> int:
    """Count tokens using Gemini's local tokenizer when available.

    Falls back to a character-based estimate (~4 chars/token) if the tokenizer
    can't be loaded (e.g. missing model data or import error).
    Always returns at least 1 for non-empty text.
    """
    if not text:
        return 0
    tok = _get_tokenizer(model_name)
    if tok is not None:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                result = tok.count_tokens(text)
            return max(1, int(result.total_tokens))
        except Exception:
            pass
    # Fallback estimate.
    return max(1, len(text) // 4)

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
Only state facts present in the module summaries. Do not invent rules or features.
No preamble, no markdown headings.

Project: {name}

File summaries:
{digest}
"""


def _load_env(root: str | None = None) -> None:
    """Load <root>/.env into os.environ without overriding existing vars.

    Only reads the file; never prints or logs its contents.
    """
    if root is None:
        root = os.getcwd()
    env_path = Path(root) / ".env"
    if not env_path.is_file():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


def get_client(root: str | None = None):
    """Return a Gemini client, or None if no API key is set.

    Calls _load_env() first so variables from <root>/.env are available,
    but never overrides a variable already set in the shell.
    """
    _load_env(root)
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        return None
    from google import genai
    return genai.Client(api_key=key)


def _generate(client, prompt: str, conn=None, label: str = "") -> str:
    """Call Gemini, retrying on rate limits (429) and overload (503).

    Logs an `llm_tokens` metric with the real token count of the prompt so
    token spend is visible via `agentmem stats`.
    """
    tokens = _count_tokens(prompt)
    for attempt in range(4):
        try:
            response = client.models.generate_content(model=MODEL, contents=prompt)
            if conn is not None:
                db.log_metric(conn, "llm_tokens", f"{label}:{tokens}")
            _accumulate_usage(response)
            return response.text.strip()
        except Exception as e:
            msg = str(e)
            retryable = "429" in msg or "503" in msg
            if not retryable or attempt == 3:
                raise
            m = re.search(r"retry in (\d+)", msg)  # Google says how long to wait
            wait = int(m.group(1)) + 1 if m else 5 * (attempt + 1)
            time.sleep(min(wait, 60))


def _accumulate_usage(response) -> None:
    """Add real output tokens (usage_metadata) to TOKENS_USED.

    Guarded for None: streaming/fallback responses may not carry usage.
    """
    global TOKENS_USED
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return
    total = getattr(usage, "total_token_count", None)
    if total is None:
        return
    TOKENS_USED += int(total)


def llm_summary(client, path, language, content, conn=None) -> str:
    prompt = PROMPT.format(
        path=path, language=language, content=content[:MAX_CHARS])
    return _generate(client, prompt, conn=conn, label=f"file:{path}")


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


def summarize_stale(conn, root: str, limit: int | None = None,
                    token_budget: int | None = None,
                    client=None) -> dict:
    """Summarize only the files whose summary is missing or outdated.

    `token_budget` caps the estimated tokens spent on file summaries in this
    run; once exhausted, remaining stale files are left for the next refresh.
    `client` may be injected for testing (defaults to get_client()).
    """
    if client is None:
        client = get_client(root)
    stale = db.get_stale_files(conn)
    if limit:
        stale = stale[:limit]

    done = failed = deferred = 0
    spent = 0
    errors = []
    for row in stale:
        path, language = row["path"], row["language"]
        try:
            content = (Path(root) / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        prompt = PROMPT.format(
            path=path, language=language, content=content[:MAX_CHARS])
        prompt_tokens = _count_tokens(prompt)
        if token_budget is not None and spent + prompt_tokens > token_budget:
            # leave this and the rest stale for the next run
            deferred += 1
            continue

        if client:
            db.log_metric(conn, "llm_call", f"file:{path}")
            try:
                summary = llm_summary(client, path, language, content,
                                      conn=conn)
            except Exception as e:
                db.log_metric(conn, "llm_call_failed", f"file:{path}")
                failed += 1
                errors.append(f"{path}: {type(e).__name__}: {e}")
                continue  # leave it stale so the next run retries it
        else:
            # No API key: fallback summaries are only written for files with
            # no summary at all. Never degrade an existing Gemini summary.
            existing = db.get_file(conn, path)
            if existing is not None and existing["summary"] is not None:
                continue  # leave it stale until a real Gemini run rewrites it
            summary = fallback_summary(path, language, content)

        db.set_summary(conn, path, summary)
        spent += prompt_tokens
        done += 1

    return {
        "summarized": done,
        "failed": failed,
        "mode": "gemini" if client else "fallback",
        "first_error": errors[0] if errors else None,
        "tokens_spent": spent,
        "deferred": deferred,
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


def summarize_project(conn, root: str, force: bool = False,
                      token_budget: int | None = None,
                      client=None) -> dict:
    """Write ONE project brief from the module summaries. Reads no source files."""
    rows = db.get_modules(conn)
    if not rows:
        return {"status": "skipped", "reason": "no module summaries yet"}

    if client is None:
        client = get_client(root)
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
        prompt = PROJECT_PROMPT.format(
            name=name, digest=digest[:MAX_DIGEST])
        prompt_tokens = _count_tokens(prompt)
        if token_budget is not None and prompt_tokens > token_budget:
            return {"status": "skipped",
                    "reason": "project brief exceeds token budget"}
        db.log_metric(conn, "llm_call", "project")
        try:
            text = _generate(client, prompt, conn=conn, label="project")
        except Exception as e:
            db.log_metric(conn, "llm_call_failed", "project")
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


def summarize_modules(conn, root: str, force: bool = False,
                      token_budget: int | None = None,
                      client=None) -> dict:
    """Rewrite a module summary ONLY if one of its file summaries changed.

    `token_budget` caps the estimated tokens spent on module summaries in this
    run; once exhausted, remaining modules are left for the next refresh.
    `client` may be injected for testing (defaults to get_client()).
    """
    if client is None:
        client = get_client(root)
    rows = conn.execute(
        "SELECT path, summary FROM files WHERE summary IS NOT NULL ORDER BY path"
    ).fetchall()
    groups = {}
    for r in rows:
        groups.setdefault(_module_of(r["path"]), []).append(r)

    mode = "gemini" if client else "fallback"
    rewritten, failed = [], []
    spent = 0
    deferred = 0

    for name, members in groups.items():
        basis = _basis(members)
        old_mode = db.get_meta(conn, f"module_mode:{name}")
        same = db.get_meta(conn, f"module_basis:{name}") == basis
        if not force and mode == "fallback" and old_mode == "gemini":
            continue  # never overwrite a Gemini summary with a fallback one
        if not force and same and old_mode == mode:
            continue  # nothing changed in this module: no LLM call

        digest = "\n".join(f"{r['path']}: {r['summary'][:200]}" for r in members)
        prompt = MODULE_PROMPT.format(name=name, digest=digest[:MAX_DIGEST])
        prompt_tokens = _count_tokens(prompt)
        if token_budget is not None and spent + prompt_tokens > token_budget:
            deferred += 1
            continue  # leave this and remaining modules for the next run

        if client:
            db.log_metric(conn, "llm_call", f"module:{name}")
            try:
                text = _generate(client, prompt, conn=conn,
                                 label=f"module:{name}")
            except Exception as e:
                db.log_metric(conn, "llm_call_failed", f"module:{name}")
                failed.append(f"{name}: {type(e).__name__}")
                continue  # stays stale, retried on the next run
        else:
            text = fallback_module(members)

        spent += prompt_tokens
        db.set_module(conn, name, text, ",".join(r["path"] for r in members))
        db.set_meta(conn, f"module_basis:{name}", basis)
        db.set_meta(conn, f"module_mode:{name}", mode)
        rewritten.append(name)

    removed = db.delete_modules_except(conn, set(groups))
    return {"rewritten": rewritten, "failed": failed,
            "removed": removed, "mode": mode, "tokens_spent": spent,
            "deferred": deferred}