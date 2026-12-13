import json, os, subprocess, sys


CASES = [
    ("Bash", {"command": "find . -name '*.py'"}, 2),
    ("Bash", {"command": "tree"}, 2),
    ("Bash", {"command": "ls -R"}, 2),
    ("Bash", {"command": "grep -rn foo ."}, 2),
    ("Bash", {"command": "rg foo"}, 2),
    ("Bash", {"command": "sqlite3 .agentmem/project.db 'select 1'"}, 2),
    ("Glob", {"pattern": "**/*"}, 2),
    ("Grep", {"pattern": "foo"}, 2),
    ("Read", {"file_path": ".agentmem/project.db"}, 2),
    ("Edit", {"file_path": ".agentmem/project.db"}, 2),
    ("Bash", {"command": "ls src/agentmem"}, 0),
    ("Bash", {"command": "rg foo src/agentmem"}, 0),
    ("Bash", {"command": "cat src/tree.py | grep foo"}, 0),
    ("Glob", {"pattern": "**/*.py", "path": "src/agentmem"}, 0),
    ("Grep", {"pattern": "foo", "path": "src/agentmem"}, 0),
    ("Read", {"file_path": "src/agentmem/db.py"}, 0),
    ("Read", {"file_path": "src"}, 2),
    # garbage stdin -> exit 2
    ("garbage_stdin", None, 2),
    # plain Read of an ordinary file with a nonexistent cwd -> exit 0
    ("Read", {"file_path": "some/ordinary/file.py", "cwd": "/tmp/nonexistent"}, 0),
]

failures = 0
for tool, inp, want in CASES:
    if tool == "garbage_stdin":
        p = subprocess.run(
            [sys.executable, "hooks/block_scan.py"],
            input="not json at all",
            text=True, capture_output=True,
        )
    else:
        p = subprocess.run(
            [sys.executable, "hooks/block_scan.py"],
            input=json.dumps({"tool_name": tool, "tool_input": inp, "cwd": os.getcwd()}),
            text=True, capture_output=True,
        )
    ok = p.returncode == want
    failures += 0 if ok else 1
    print("OK  " if ok else "FAIL", tool, inp, "->", p.returncode)

# Symlink bypass: create a symlink whose name does NOT contain ".agentmem"
# that points to .agentmem/project.db. Reading it must be denied (exit 2).
tmpdir = os.path.join(os.getcwd(), ".tmp_hook_test")
os.makedirs(tmpdir, exist_ok=True)
link_path = os.path.join(tmpdir, "notes.txt")
target_path = os.path.join(os.getcwd(), ".agentmem", "project.db")
try:
    if not os.path.exists(link_path):
        os.symlink(target_path, link_path)
    p = subprocess.run(
        [sys.executable, "hooks/block_scan.py"],
        input=json.dumps({"tool_name": "Read",
                          "tool_input": {"file_path": link_path},
                          "cwd": os.getcwd()}),
        text=True, capture_output=True,
    )
    ok = p.returncode == 2
    failures += 0 if ok else 1
    print("OK  " if ok else "FAIL", "symlink_bypass",
          f"{link_path} -> {target_path}", "->", p.returncode)
finally:
    try:
        os.unlink(link_path)
    except OSError:
        pass
    try:
        os.rmdir(tmpdir)
    except OSError:
        pass

def run_hook(tool_input, env_extra=None):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "hooks/block_scan.py"],
        input=json.dumps({"tool_name": "Read", "tool_input": tool_input,
                          "cwd": os.getcwd()}),
        text=True, capture_output=True, env=env,)

# Simulated DB error: make .agentmem read-only so the hook cannot open the
# database. It must degrade (exit 0 + stderr note), not block everything.
agentmem_dir = os.path.join(os.getcwd(), ".agentmem")
try:
    os.chmod(agentmem_dir, 0o555)
    p = run_hook({"file_path": "src/agentmem/db.py"})
    degraded = "agentmem hook degraded:" in p.stderr
    ok = p.returncode == 0 and degraded
    failures += 0 if ok else 1
    print("OK  " if ok else "FAIL", "db_error_degraded",
          f"rc={p.returncode} degraded={degraded} stderr={p.stderr.strip()!r}")
finally:
    os.chmod(agentmem_dir, 0o755)

# Log-only mode: a blocked Read is logged as scan_would_block and exits 0.
p = run_hook({"file_path": ".agentmem/project.db"},
             env_extra={"AGENTMEM_LOG_ONLY": "1"})
ok = p.returncode == 0
failures += 0 if ok else 1
print("OK  " if ok else "FAIL", "log_only_blocked_read",
      f"rc={p.returncode} stderr={p.stderr.strip()!r}")

total = len(CASES) + 3
print(f"\n{total - failures}/{total} hook cases passed")
if __name__ == "__main__":
    sys.exit(1 if failures else 0)
