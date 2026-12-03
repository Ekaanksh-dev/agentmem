import argparse

from . import db, tools


def main():
    p = argparse.ArgumentParser(prog="agentmem")
    p.add_argument("command", choices=["build", "show"])
    p.add_argument("--root", default=".")
    p.add_argument("--force", action="store_true",
                   help="rewrite the project brief even if nothing changed")
    args = p.parse_args()

    conn = db.connect(args.root)
    if args.command == "build":
        print(tools.refresh(conn, args.root, force=args.force))
    else:
        print(tools.get_overview(conn))


if __name__ == "__main__":
    main()
