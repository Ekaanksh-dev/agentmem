import argparse
import os

from . import db, tools


def stats(conn, reset: bool) -> str:
    counts = {r["event"]: r["n"] for r in conn.execute(
        "SELECT event, COUNT(*) AS n FROM metrics GROUP BY event")}
    lines = []
    for event in ("tool_call", "cli_call", "file_read",
                  "scan_blocked", "scan_would_block"):
        lines.append(f"{event}: {counts.get(event, 0)}")
    distinct = conn.execute(
        "SELECT COUNT(DISTINCT detail) AS n FROM metrics WHERE event = 'file_read'"
    ).fetchone()["n"]
    lines.append(f"distinct files read: {distinct}")
    # estimated token spend from llm_tokens metrics
    token_rows = conn.execute(
        "SELECT detail FROM metrics WHERE event = 'llm_tokens'"
    ).fetchall()
    total_tok = 0
    for r in token_rows:
        try:
            total_tok += int(r["detail"].rsplit(":", 1)[-1])
        except (ValueError, IndexError):
            continue
    if total_tok:
        lines.append(f"estimated tokens spent: {total_tok}")
    if reset:
        conn.execute("DELETE FROM metrics")
        conn.commit()
        lines.append("metrics cleared.")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(prog="agentmem")
    p.add_argument("command", choices=["build", "show", "stats"])
    p.add_argument("--root", default=".")
    p.add_argument("--force", action="store_true",
                   help="rewrite the project brief even if nothing changed")
    p.add_argument("--reset", action="store_true",
                   help="with stats: clear the counters after printing")
    p.add_argument("--limit", type=int, default=None,
                   help="max number of stale file summaries to write this run")
    p.add_argument("--max-tokens", type=int, default=None,
                   help="max estimated tokens to spend on summarization this run")
    args = p.parse_args()
    # CLI activity (build/show/stats) is logged separately from the MCP
    # server's tool calls so `agentmem stats` can tell them apart.
    os.environ["AGENTMEM_SOURCE"] = "cli"

    conn = db.connect(args.root)
    if args.command == "build":
        print(tools.refresh(conn, args.root, force=args.force,
                            limit=args.limit, max_tokens=args.max_tokens))
    elif args.command == "show":
        print(tools.get_overview(conn, max_tokens=args.max_tokens,
                                 root=args.root))
    else:
        print(stats(conn, args.reset))


if __name__ == "__main__":
    main()