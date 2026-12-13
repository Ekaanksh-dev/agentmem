"""PreToolUse hook: blocks whole-project scans and direct access to the memory DB.

The allow/deny verdict is computed purely from the tool name and input — never
from the database. The database connection (if available) is used only for
logging metrics afterwards.
"""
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

# Imported lazily in main() as well so a missing/broken package degrades
# gracefully instead of crashing every hook call (exit 0 + stderr note).
try:
    from agentmem import db
except Exception:  # pragma: no cover - degraded mode, handled at call time
    db = None

MEMORY_DIR = ".agentmem"
REDIRECT = "Call get_overview() or get_module(name) instead."


def log(conn, event, detail):
    """Log a metric if the connection is available; no-op otherwise."""
    if conn is None:
        return
    try:
        db.log_metric(conn, event, detail[:200])
    except Exception:
        pass


def deny(conn, message, detail):
    """Record the block decision and exit 2 (or exit 0 in log-only mode)."""
    log(conn, "scan_would_block" if os.environ.get("AGENTMEM_LOG_ONLY")
        else "scan_blocked", detail[:200])
    if os.environ.get("AGENTMEM_LOG_ONLY"):
        sys.exit(0)
    print(f"Blocked: {message} {REDIRECT}", file=sys.stderr)
    sys.exit(2)


def is_root(path, root):
    if not path:
        return True
    return (root / path).resolve() == root


def rel(path, root):
    try:
        return (root / path).resolve().relative_to(root).as_posix()
    except ValueError:
        return path


def target_resolved_parts(root, target):
    """Return path parts after resolving symlinks and normalizing.

    Catches symlink attacks where the raw path doesn't contain `.agentmem`
    but the resolved target does.
    """
    try:
        resolved = (root / target).resolve()
        return resolved.parts
    except (OSError, ValueError):
        return Path(target).parts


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
        if recursive and (len(args) < 2 or any(p in (".", "./", "/")
                                                  for p in args[1:])):
            return "recursive search over the whole project."
    return None


def should_deny(tool, inp, root):
    """Return a (reason, detail) tuple if the call should be denied, else None.

    This function never touches the database — it only inspects the tool
    name and input, plus the filesystem path resolution for .agentmem.
    """
    if tool in ("Read", "Edit", "Write", "MultiEdit"):
        target = inp.get("file_path", "")
        try:
            resolved = (root / target).resolve()
        except (OSError, RuntimeError):  # symlink loop etc.: fail closed
            raise
        if MEMORY_DIR in resolved.parts:
            return ("the memory database is managed by the agentmem server.",
                    f"{tool}:{target}")
        if resolved.is_dir():  # directory listing: block for all write/read tools
            return (f"reading a directory lists it.", f"{tool}:{target}")
    elif tool == "Glob":
        if inp.get("pattern", "").startswith("**") and is_root(inp.get("path"), root):
            return ("whole-project glob.", f"Glob:{inp.get('pattern')}")
    elif tool == "Grep":
        if is_root(inp.get("path"), root):
            return ("search over the whole project.", f"Grep:{inp.get('pattern')}")
    elif tool == "Bash":
        cmd = inp.get("command", "")
        if MEMORY_DIR in cmd:
            return ("the memory database is managed by the agentmem "
                    f"server.", cmd)
        why = broad_bash(cmd)
        if why:
            return (why, cmd)
    return None


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        print("Blocked: unparseable hook input", file=sys.stderr)
        sys.exit(2)

    tool_name = data.get("tool_name", "")
    tool_input = data.get("tool_input") or {}
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or
                tool_input.get("cwd") or ".").resolve()

    # Import + DB errors are degraded-mode, not a reason to block every call.
    # The import is lazy so a broken/missing agentmem package still lets us
    # reject garbage stdin (exit 2) before anything else.
    conn = None
    degraded_reason = None
    try:
        global db  # rebind so `log()` and the module see the real import
        from agentmem import db
        conn = db.connect(str(root))
    except Exception as e:
        degraded_reason = f"{type(e).__name__}: {e}"

    # Compute the verdict — never depends on the database. An unresolvable
    # path (symlink loop, ...) fails closed: exit 2.
    try:
        denial = should_deny(tool_name, tool_input, root)
    except (OSError, RuntimeError):
        print("Blocked: cannot resolve hook input path", file=sys.stderr)
        sys.exit(2)

    if degraded_reason is not None:
        # Hook is degraded: allow the call so the agent stays usable, but
        # say so on stderr exactly once.
        print(f"agentmem hook degraded: {degraded_reason}", file=sys.stderr)
        sys.exit(0)

    if denial is None:
        # Allow: log the file read if applicable, then exit 0.
        if tool_name == "Read":
            target = tool_input.get("file_path", "")
            try:
                log(conn, "file_read", rel(target, root))
            except Exception:
                pass
        sys.exit(0)

    reason, detail = denial
    log(conn, "scan_blocked", f"{tool_name}:{detail}")
    if os.environ.get("AGENTMEM_LOG_ONLY"):
        sys.exit(0)
    print(f"Blocked: {reason} {REDIRECT}", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
