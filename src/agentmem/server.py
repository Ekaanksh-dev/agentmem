import os

from mcp.server.fastmcp import FastMCP

from . import db, scanner, tools

ROOT = os.path.abspath(os.environ.get("AGENTMEM_ROOT", "."))

mcp = FastMCP("agentmem")


def _conn():
    return db.connect(ROOT)


@mcp.tool()
def get_overview() -> str:
    """Call this FIRST in every session. Returns the project brief plus a short
    map of folders and recent changes. Use it instead of scanning the repo."""
    conn = _conn()
    try:
        scanner.sync(conn, ROOT)  # cheap: only hashes, no LLM calls
        return tools.get_overview(conn)
    finally:
        conn.close()


@mcp.tool()
def get_module(name: str) -> str:
    """Returns the files in one folder (or one file path) with one-line
    summaries. Read only the files you actually need."""
    conn = _conn()
    try:
        return tools.get_module(conn, name)
    finally:
        conn.close()


@mcp.tool()
def get_changes_since(since: str) -> str:
    """Returns edits logged after an ISO timestamp or after a session name."""
    conn = _conn()
    try:
        return tools.get_changes_since(conn, since)
    finally:
        conn.close()


@mcp.tool()
def record_change(file: str, summary: str, reason: str = "",
                  session: str = "") -> str:
    """Call this after EVERY edit. file is a path relative to the project
    root. summary is one sentence on what changed. reason is why."""
    conn = _conn()
    try:
        return tools.record_change(conn, ROOT, file, summary, reason, session)
    finally:
        conn.close()


@mcp.tool()
def refresh(max_tokens: int | None = None) -> str:
    """Re-scan the project and re-summarize only files that changed.

    max_tokens: optional cap on estimated tokens spent on summarization this
    run. Once the budget is exhausted, remaining work is deferred to the next
    refresh call.
    """
    conn = _conn()
    try:
        return tools.refresh(conn, ROOT, max_tokens=max_tokens)
    finally:
        conn.close()


if __name__ == "__main__":
    mcp.run()  