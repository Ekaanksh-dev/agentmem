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

print(f"\n{len(CASES) + 1 - failures}/{len(CASES) + 1} hook cases passed")
if __name__ == "__main__":
    sys.exit(1 if failures else 0)
