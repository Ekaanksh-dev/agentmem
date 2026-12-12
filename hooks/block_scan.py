"""PreToolUse hook: blocks whole-project scans and direct access to the memory DB."""
import json
import os
import re
import shlex
import sys
from pathlib import Path

# Make `from agentmem import db` resolve whether the hook is invoked by Claude
# Code (no PYTHONPATH) or run manually with `python hooks/block_scan.py`.
_HERE = Path(__file__).resolve().parent
_SRC = _HERE.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agentmem import db

MEMORY_DIR = ".agentmem"
REDIRECT = "Call get_overview() or get_module(name) instead."


def deny(conn, message, detail):
    if os.environ.get("AGENTMEM_LOG_ONLY"):
        db.log_metric(conn, "scan_would_block", detail[:200])
        return
    db.log_metric(conn, "scan_blocked", detail[:200])
    print(f"Blocked: {message} {REDIRECT}", file=sys.stderr)
    sys.exit(2)


def is_root(path, root):
    if not path:
        return True
    return (root / path).resolve() == root  # absolute paths ignore `root /`


def rel(path, root):
    try:
        return (root / path).resolve().relative_to(root).as_posix()
    except ValueError:
        return path


def broad_bash(cmd):
    """Return a reason if the command explores the whole project, else None."""
    for seg in re.split(r"&&|\|\||[;|]", cmd):
        try:
            tokens = shlex.split(seg)
        except ValueError:
            continue
        if not tokens:
            continue
        prog, rest = os.path.basename(tokens[0]), tokens[1:]
        flags = [t for t in rest if t.startswith("-")]
        args = [t for t in rest if not t.startswith("-")]

        if prog == "tree":
            return "recursive tree listing."
        if prog == "find" and (not rest or rest[0] in (".", "./", "/")
                               or rest[0].startswith("-")):
            return "find over the whole project."
        if prog == "ls" and any(f == "--recursive" or re.match(r"-\w*R", f)
                                for f in flags):
            return "recursive ls."
        if prog == "git" and rest == ["ls-files"]:
            return "listing every tracked file."

        recursive = prog in ("rg", "ag") or (
            prog == "grep"
            and any(f == "--recursive" or re.match(r"-\w*[rR]", f) for f in flags)
        )
        # args[0] is the search pattern, the rest are paths
        if recursive and (len(args) < 2 or any(p in (".", "./", "/") for p in args[1:])):
            return "recursive search over the whole project."
    return None


def _target_resolved_parts(root: Path, target: str) -> list[str]:
    """Return path parts after resolving symlinks and normalizing.

    This catches symlink attacks (e.g. `link -> .agentmem/project.db`)
    where the raw path doesn't contain `.agentmem` but the resolved one does.
    """
    try:
        resolved = (root / target).resolve()
        return resolved.parts
    except (OSError, ValueError):
        return Path(target).parts


def check(conn, root, tool, inp):
    if tool in ("Read", "Edit", "Write", "MultiEdit"):
        target = inp.get("file_path", "")
        if MEMORY_DIR in _target_resolved_parts(root, target):
            deny(conn, "the memory database is managed by the agentmem server.",
                 f"{tool}:{target}")
        if tool == "Read":
            try:
                if (root / target).resolve().is_dir():
                    deny(conn, "reading a directory lists it.", f"Read:{target}")
                    return
            except OSError:
                pass
            db.log_metric(conn, "file_read", rel(target, root))
    elif tool == "Glob":
        if inp.get("pattern", "").startswith("**") and is_root(inp.get("path"), root):
            deny(conn, "whole-project glob.", f"Glob:{inp.get('pattern')}")
    elif tool == "Grep":
        if is_root(inp.get("path"), root):
            deny(conn, "search over the whole project.", f"Grep:{inp.get('pattern')}")
    elif tool == "Bash":
        cmd = inp.get("command", "")
        if MEMORY_DIR in cmd:
            deny(conn, "the memory database is managed by the agentmem server.", cmd)
        why = broad_bash(cmd)
        if why:
            deny(conn, why, cmd)


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return  # malformed payload: deny rather than risk letting a scan through
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".").resolve()
    try:
        conn = db.connect(str(root))
    except Exception:
        # Cannot open the memory DB: we cannot log, but we must still block.
        print("Blocked: memory database unavailable", file=sys.stderr)
        sys.exit(2)
    try:
        check(conn, root, data.get("tool_name", ""), data.get("tool_input") or {})
    except Exception:
        # Any unexpected error in check() must deny the call rather than
        # failing open and letting a scan through.
        db.log_metric(conn, "scan_blocked", f"hook_error:{data.get('tool_name','')}")
        print(f"Blocked: hook error on {data.get('tool_name','?')}", file=sys.stderr)
        sys.exit(2)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
