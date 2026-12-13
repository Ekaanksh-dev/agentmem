# agentmem

Local project memory for AI coding agents. Instead of an agent re-reading your
codebase every session, agentmem scans once, writes per-file + per-module +
project summaries into a SQLite database, and serves them through MCP tools.
Agents call `get_overview()` first, then `get_module(name)` only for what they
need — saving tokens on every session.

## Problem

On every new session an AI coding agent re-discovers the repo: globbing,
grepping, and reading files just to learn what the project does and where
things live. That wastes tokens, time, and context window, and the agent
repeats it session after session. Agentmem answers once per refresh: the agent
reads short summaries instead of source files, and only drills down into the
folders it actually needs.

## How it works

Three levels of memory, all stored in `<project>/.agentmem/project.db`:

1. **File summary** — a 1–2 sentence summary of each source file, written only
   when the file is new or changed (hash-based incremental refresh).
2. **Module summary** — one summary per folder, rewritten only when one of its
   files changed.
3. **Project brief** — a single page written from the module summaries; this is
   what `get_overview()` returns instead of a repo scan.

Refresh is hash-based: `agentmem build` (or the MCP `refresh` tool) hashes
every file, compares with the stored hash, and re-summarizes only stale files.
A token budget caps how much each refresh run spends, deferring the rest to
the next run — a single refresh can never burn an unbounded number of LLM
calls. Summaries your agent records with `record_change` mark the touched
files stale so they are re-summarized next refresh.

## Tools

Five MCP tools (`src/agentmem/server.py`), the agent's read/write interface to
memory:

- `get_overview()` — project brief plus a map of folders (call this FIRST in
  every session).
- `get_module(name)` — files and one-line summaries for one folder (or one
  file path). Read only the files you need.
- `get_changes_since(since)` — edits logged after an ISO timestamp or after the
  last change of a session.
- `record_change(file, summary, reason, session)` — call after EVERY edit;
  the only way the agent writes to memory.
- `refresh(max_tokens)` — re-scan and re-summarize only changed files, with an
  optional token budget.

The same commands are available as the `agentmem` CLI (`build`, `show`,
`stats`) for manual use; CLI activity is logged as `cli_call` so it never
mixes with the MCP server's `tool_call` metrics.

## Three layers of enforcement

1. **Rule file (`AGENTS.md`)** — tells the agent to call `get_overview()`
   first, `get_module(name)` for folders it needs, `record_change()` after
   every edit, and never scan the whole repo.
2. **Tool design (`src/agentmem/`)** — MCP tools return summaries instead of
   source; secret files (`.env`, `*.pem`, `*.key`, `id_rsa`, content patterns)
   are never indexed, and LLM output is never written back over a
   Gemini-written summary.
3. **Pre-commit hook (`hooks/block_scan.py`)** — blocks whole-project scans
   (`find .`, `tree`, `ls -R`, recursive `grep`/`rg`, `**/*` globs) and direct
   access to `.agentmem/`, exiting 2 with a redirect to the MCP tools. It
   fails closed only for unparseable input or unresolvable paths; a broken
   import or database error degrades gracefully (exit 0 + a stderr note) so
   the hook can never lock the agent out of its own work.

## Setup commands

```bash
# Create and activate the venv
python -m venv .venv
source .venv/bin/activate

# Install the package (includes sentencepiece + protobuf for real token
# counting) plus the dev dependency pytest
.venv/bin/python -m pip install -e . pytest

# Optional: real LLM summaries need a Gemini API key (never committed)
cp .env.example .env
# edit .env, or export GEMINI_API_KEY="your-key" in your shell
export GEMINI_API_KEY="your-key"

# Build / refresh memory (summarizes only changed files)
agentmem build

# With a token budget cap
agentmem build --max-tokens 20000

# See the project brief (what the agent reads first)
agentmem show

# View metrics including token spend
agentmem stats
agentmem stats --reset
```

## Run tests

```bash
.venv/bin/python -m pytest -q
.venv/bin/python tests/test_hook.py
```

## Run the benchmark

The benchmark measures the one-time build cost and payback break-even from
measured agent runs (it does not simulate an agent):

```bash
# Generate the sample project
.venv/bin/python scripts/gen_project.py

# Run the build comparison
.venv/bin/python benchmark/run_benchmark.py \
    --project benchmark/sample_project

# With measured agent runs for a dollar break-even
.venv/bin/python benchmark/run_benchmark.py \
    --project benchmark/sample_project \
    --runs-file benchmark/results/runs.json

# Render a Markdown report
.venv/bin/python benchmark/report.py results.json
```

`--runs-file` expects measured values (from `/cost` and `agentmem stats`):

```json
{"runs":[{"condition":"baseline","task":"refactor","input_tokens":50000,
  "output_tokens":2000,"cost_usd":0.53,"files_read":6,"tool_calls":0,
  "api_seconds":20,"diff_nonempty":true}]}
```

## Results

Measured from `benchmark/results/runs.json` — each row is **one run**, not an
average. Run-to-run noise was around 15% in earlier tests, so treat single runs
as directional. The stub row used the pre-optimization tool and rules.

| Project | Task | Baseline | With tool | Verdict |
|---|---|---|---|---|
| Stub (38 files, 1.6k tokens) | named file | $0.53 | $0.69 | No payback; overview is 48% of source |
| Flask (92 files, 370k tokens) | easy grep | $0.54 | $0.52 | About break-even |
| Flask | vague search | $2.62 | $1.39 | -47%, single paired run |

For the stub project: no payback — on small, well-named projects the agent
already finds files directly, so memory costs more per session than it saves.

The build cost is paid once in Gemini tokens, while per-session savings are
measured in Claude input tokens, so mixing token counts directly is meaningless —
only the dollar line (both converted to USD) is valid. Break-even also assumes
the one-time build cost is paid once and reused across sessions on the same
project, so "sessions" means sessions on that same project.

No numbers are claimed as universal: run
`benchmark/run_benchmark.py --runs-file benchmark/results/runs.json` on your
own project and task to measure your own break-even.

## Limitations

- On small, well-named projects the agent already finds files directly, so
  agentmem trades file reads for tool-call overhead and may cost slightly more
  per session. Savings are expected on large repos, vague tasks, and repeated
  sessions — not everywhere.
- Token counts are real Gemini tokenizer counts when `sentencepiece` model
  data is available, otherwise a ~4 chars/token estimate. Runs in fallback
  mode (no API key) are not representative of real savings.
- The hook is client-enforced: it guides the agent, it is not a sandbox
  boundary.
