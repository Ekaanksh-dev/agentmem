import argparse

from . import db, tools


def stats(conn, reset: bool) -> str:
    lines = [f"{r['event']}: {r['n']}" for r in conn.execute(
        "SELECT event, COUNT(*) AS n FROM metrics GROUP BY event ORDER BY event")]
    distinct = conn.execute(
        "SELECT COUNT(DISTINCT detail) AS n FROM metrics WHERE event = 'file_read'"
    ).fetchone()["n"]
    lines.append(f"distinct files read: {distinct}")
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
    args = p.parse_args()

    conn = db.connect(args.root)
    if args.command == "build":
        print(tools.refresh(conn, args.root, force=args.force))
    elif args.command == "show":
        print(tools.get_overview(conn))
    else:
        print(stats(conn, args.reset))


if __name__ == "__main__":
    main()