from collections import Counter
from datetime import datetime
from pathlib import Path

from . import db, scanner, summarizer

MAX_MODULES_IN_OVERVIEW = 30  # cap modules listed so the brief stays small
MAX_FILES_PER_MODULE = 6  # cap file names listed per module


def _module_of(path: str) -> str:
    """A module is simply the folder a file lives in."""
    return path.rpartition("/")[0] or "(root)"


def _is_fresh(row) -> bool:
    return row["summary_hash"] == row["hash"]

def get_overview(conn) -> str:
    """The project brief plus a short map. The AI calls this first."""
    db.log_metric(conn, "tool_call", "get_overview")
    files = conn.execute(
        "SELECT path, language, hash, summary, summary_hash FROM files"
    ).fetchall()
    if not files:
        return "Memory is empty. Call refresh() first."

    project = db.get_project(conn)
    langs = Counter(f["language"] for f in files)
    modules = Counter(_module_of(f["path"]) for f in files)
    stale = sum(1 for f in files if not _is_fresh(f))
    recent = conn.execute(
        "SELECT file, summary, time FROM changes ORDER BY id DESC LIMIT 5"
    ).fetchall()

    lines = []
    if project and project["summary"]:
        lines += ["Project brief:", project["summary"], ""]
    else:
        lines.append("No project brief yet. Call refresh() to build it.")
    lines.append(
        f"{len(files)} files. Languages: "
        + ", ".join(f"{l} ({n})" for l, n in langs.most_common(5)),
       )
    mods = {m["name"]: m["summary"] for m in db.get_modules(conn)}
    by_mod = {}
    for f in files:
        by_mod.setdefault(_module_of(f["path"]), []).append(f["path"].rpartition("/")[2])
    lines.append("Modules:")
    for i, (m, n) in enumerate(sorted(modules.items())):
        if i >= MAX_MODULES_IN_OVERVIEW:
            remaining_mods = len(modules) - MAX_MODULES_IN_OVERVIEW
            remaining_files = sum(
                cnt for mod, cnt in modules.items()
                if sorted(modules).index(mod) >= MAX_MODULES_IN_OVERVIEW
            )
            lines.append(
                f"  …and {remaining_mods} more module(s) ({remaining_files} file(s))."
            )
            break
        names = ", ".join(sorted(by_mod[m])[:MAX_FILES_PER_MODULE])
        lines.append(f"  {m} [{names}]: {_clip(mods.get(m) or 'no summary yet')}")
    if stale:
        lines.append(f"Note: {stale} file summaries are outdated. Call refresh().")
    if recent:
        lines.append("Recent changes:")
        lines += [f"  {c['time'][:16]} {c['file']}: {c['summary']}" for c in recent]
    lines.append("Next step: call get_module(name) for the folder you need.")
    return "\n".join(lines)

def get_module(conn, name: str) -> str:
    """Files and summaries for one folder (or one file path)."""
    db.log_metric(conn, "tool_call", f"get_module:{name}")
    name = name.strip().strip("/")

    rows = conn.execute(
        """SELECT path, summary, hash, summary_hash FROM files
           WHERE path = ? OR path LIKE ? ORDER BY path""",
        (name, name + "/%"),
    ).fetchall()
    if not rows:  # fall back to a loose match
        rows = conn.execute(
            "SELECT path, summary, hash, summary_hash FROM files "
            "WHERE lower(path) LIKE ? ORDER BY path",
            (f"%{name.lower()}%",),
        ).fetchall()
    if not rows:
        known = sorted({_module_of(r["path"]) for r in
                        conn.execute("SELECT path FROM files")})
        return f"No match for '{name}'. Available modules: {', '.join(known)}"

    lines = [f"Module '{name}': {len(rows)} files. Read only the ones you need."]
    m = conn.execute("SELECT summary FROM modules WHERE name = ?", (name,)).fetchone()
    if m:
        lines.append(f"Module summary: {m['summary']}")
    for r in rows:
        tag = "" if _is_fresh(r) else " (summary outdated)"
        lines.append(f"- {r['path']}{tag}: {r['summary'] or 'no summary yet'}")

    paths = [r["path"] for r in rows]
    marks = ",".join("?" * len(paths))
    changes = conn.execute(
        f"SELECT file, summary, time FROM changes WHERE file IN ({marks}) "
        "ORDER BY id DESC LIMIT 3",
        paths,
    ).fetchall()
    if changes:
        lines.append("Latest changes here:")
        lines += [f"  {c['time'][:16]} {c['file']}: {c['summary']}" for c in changes]
    return "\n".join(lines)


def get_changes_since(conn, since: str) -> str:
    """Changes after a timestamp (ISO) or after the last change of a session."""
    db.log_metric(conn, "tool_call", f"get_changes_since:{since}")
    try:
        datetime.fromisoformat(since)
        cutoff = since
    except ValueError:  # not a timestamp, so treat it as a session name
        row = conn.execute(
            "SELECT MAX(time) AS t FROM changes WHERE session = ?", (since,)
        ).fetchone()
        if not row or not row["t"]:
            return f"No session or timestamp matches '{since}'."
        cutoff = row["t"]

    rows = db.get_changes_since(conn, cutoff)
    if not rows:
        return f"No changes after {cutoff}."
    return "\n".join(
        f"{r['time'][:16]} [{r['session'] or '-'}] {r['file']}: {r['summary']}"
        + (f" (why: {r['reason']})" if r["reason"] else "")
        for r in rows
    )


def record_change(conn, root: str, file: str, summary: str,
                  reason: str = "", session: str = "") -> str:
    """The AI logs what it edited. This is the ONLY way it writes to memory."""
    db.log_metric(conn, "tool_call", f"record_change:{file}")
    root_path = Path(root).resolve()
    full = (root_path / file).resolve()

    try:
        rel = full.relative_to(root_path).as_posix()  # blocks '../' tricks
    except ValueError:
        return "Rejected: file is outside the project."
    if not full.is_file():
        return f"Rejected: '{file}' does not exist."
    if len(summary.strip()) < 5:
        return "Rejected: summary is too short to be useful."

    db.add_change(conn, rel, summary.strip(), reason.strip(), session.strip())
    # refresh the hash so memory knows the file moved on;
    # the old file summary becomes "outdated" until refresh()
    db.upsert_file(conn, rel, scanner.hash_file(full),
                   scanner.detect_language(full), full.stat().st_size)
    return f"Recorded change to {rel}."

def refresh(conn, root: str, summarize: bool = True, force: bool = False,
            limit: int | None = None,
            max_tokens: int | None = None) -> str:
    """Re-scan, re-summarize only changed files, then update the brief if needed.

    `limit` caps how many stale file summaries get written in this run — use it
    on big projects so a single refresh cannot burn an unbounded number of LLM
    calls (and tokens).

    `max_tokens` caps the estimated tokens spent on LLM summarization in this
    run (default: summarizer.DEFAULT_MAX_TOKENS_PER_REFRESH). The budget is
    split between file summaries, module summaries, and the project brief.
    Once exhausted, remaining work is left for the next refresh.
    """
    db.log_metric(conn, "tool_call", "refresh")
    s = scanner.sync(conn, root)
    msg = (f"Scan: {s['added']} added, {s['changed']} changed, "
           f"{s['unchanged']} unchanged, {s['removed']} removed.")
    if summarize:
        budget = max_tokens if max_tokens is not None \
            else summarizer.DEFAULT_MAX_TOKENS_PER_REFRESH
        file_budget = int(budget * 0.6)
        module_budget = int(budget * 0.3)
        project_budget = int(budget * 0.1)

        r = summarizer.summarize_stale(conn, root, limit=limit,
                                       token_budget=file_budget)
        if limit:
            msg += f" (summary limit {limit})"
        msg += f" Summaries: {r['summarized']} written ({r['mode']})"
        if r.get("tokens_spent"):
            msg += f" (~{r['tokens_spent']} tok)"
        if r.get("deferred"):
            msg += f". Budget reached: {r['deferred']} files deferred. Run refresh again."
        if r["failed"]:
            msg += f", {r['failed']} failed: {r['first_error']}"
        msg += "."
        mm = summarizer.summarize_modules(conn, root, force=force,
                                          token_budget=module_budget)
        msg += f" Modules rewritten: {len(mm['rewritten'])}"
        if mm.get("tokens_spent"):
            msg += f" (~{mm['tokens_spent']} tok)"
        if mm.get("deferred"):
            msg += f". Budget reached: {mm['deferred']} modules deferred. Run refresh again."
        if mm["rewritten"]:
            msg += " (" + ", ".join(mm["rewritten"]) + ")"
        if mm["failed"]:
            msg += f", failed: {mm['failed'][0]}"
        msg += "."
        p = summarizer.summarize_project(conn, root, force=force,
                                         token_budget=project_budget)
        if p["status"] == "written":
            msg += f" Project brief rewritten ({p['mode']})."
        elif p["status"] == "failed":
            msg += f" Project brief failed: {p['error']}."
        elif p["status"] == "unchanged":
            msg += " Project brief unchanged."
        else:
            msg += f" Project brief skipped: {p['reason']}."
    return msg

def _clip(text: str, n: int = 100) -> str:
    if len(text) <= n:
        return text
    return text[:n].rsplit(" ", 1)[0] + "…"
