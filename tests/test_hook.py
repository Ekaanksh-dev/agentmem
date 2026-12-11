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
]

for tool, inp, want in CASES:
    p = subprocess.run(
        [sys.executable, "hooks/block_scan.py"],
        input=json.dumps({"tool_name": tool, "tool_input": inp, "cwd": os.getcwd()}),
        text=True, capture_output=True,
    )
    print("OK  " if p.returncode == want else "FAIL", tool, inp, "->", p.returncode)
