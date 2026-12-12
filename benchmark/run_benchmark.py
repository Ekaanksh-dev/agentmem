"""Run the agentmem benchmark: measure token savings vs naive full reads."""

import os
import sys
import tempfile
from pathlib import Path

# Ensure `agentmem` package is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agentmem import db, scanner, tools, summarizer


def _naive_token_cost(root: str) -> int:
    """Estimate tokens if an agent read every source file directly."""
    total_chars = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in scanner.IGNORE_DIRS
                       and not d.endswith(".egg-info")]
        for name in filenames:
            if name in scanner.IGNORE_FILES or name.startswith(".env"):
                continue
            p = Path(dirpath) / name
            try:
                size = p.stat().st_size
                if size == 0 or size > scanner.MAX_FILE_SIZE:
                    continue
                if scanner.is_binary(p):
                    continue
                total_chars += p.read_text(encoding="utf-8", errors="replace").__len__()
            except OSError:
                continue
    return total_chars // 4  # ~4 chars per token


def run(root: str | None = None) -> dict:
    if root is None:
        root = tempfile.mkdtemp(prefix="agentmem-bench-")

    # Generate the sample project inside <root>/app
    sample_root = Path(root) / "sample_project"
    os.system(f"{sys.executable} {Path(__file__).resolve().parent.parent / 'gen_project.py'} {sample_root}")

    conn = db.connect(root)
    try:
        result = tools.refresh(conn, str(sample_root))
    finally:
        conn.close()

    # Re-open to read metrics
    conn = db.connect(root)
    try:
        token_rows = conn.execute(
            "SELECT detail FROM metrics WHERE event = 'llm_tokens'"
        ).fetchall()
        agentmem_tokens = 0
        for r in token_rows:
            try:
                agentmem_tokens += int(r["detail"].rsplit(":", 1)[-1])
            except (ValueError, IndexError):
                continue

        file_reads = conn.execute(
            "SELECT COUNT(*) AS n FROM metrics WHERE event = 'file_read'"
        ).fetchone()["n"]

        files = conn.execute("SELECT COUNT(*) AS n FROM files").fetchone()["n"]
    finally:
        conn.close()

    naive_tokens = _naive_token_cost(str(sample_root))
    saved = naive_tokens - agentmem_tokens
    pct = (saved / naive_tokens * 100) if naive_tokens else 0

    return {
        "root": root,
        "sample_project": str(sample_root),
        "files_indexed": files,
        "naive_tokens_full_read": naive_tokens,
        "agentmem_tokens_spent": agentmem_tokens,
        "tokens_saved": saved,
        "savings_percent": round(pct, 1),
        "file_read_calls": file_reads,
        "refresh_output": result,
    }


if __name__ == "__main__":
    import json
    res = run()
    print(json.dumps(res, indent=2))
