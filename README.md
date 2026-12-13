# agentmem

Persistent project memory for AI coding agents, served over MCP.

Instead of re-reading your codebase every session, an agent calls `get_overview()`, gets a short map of the project, and drills into only the folders it needs. agentmem scans once, stores per-file, per-module and project summaries in a local SQLite file, and re-summarizes only what changed.

Built for the **Agent Stack 48** hackathon, Track 02 (Tools & Toolkits for AI Agents).

## The problem

Every new session, a coding agent re-discovers the repo: globbing, grepping and reading files just to learn what the project does and where things live. That costs tokens, time and context window, and it repeats every session.

## How it works

Three levels of memory, stored in `<project>/.agentmem/project.db`:

1. **File summary.** One or two sentences per source file, written only when the file is new or its hash changed.
2. **Module summary.** One summary per folder, rewritten only when one of its file summaries changed.
3. **Project brief.** A single short page written from the module summaries. `get_overview()` returns it instead of a repo scan.

```
changed files only  ->  file summaries  ->  module summaries  ->  project brief
 (SHA-256 hashes)       (Gemini, cached)    (only touched         (only if a module
                                              folders)              summary changed)
```

Refresh is hash-based. `agentmem build` (or the MCP `refresh` tool) hashes every file, compares with the stored hash, and re-summarizes only stale files. After editing one file in a 38-file, 13-module project, a rebuild made 1 file summary, 1 module summary and 1 brief call. The other 12 modules cost nothing.

A token budget (`--max-tokens`) caps how much any one refresh can spend. Work that doesn't fit is deferred, stays stale, and is finished by the next run. A failed LLM call stores nothing, so a bad summary is never marked fresh. Summaries are never overwritten by lower-quality fallback text when no API key is present.

## Tools

Five MCP tools (`src/agentmem/server.py`):

| Tool | Purpose |
|---|---|
| `get_overview()` | Project brief plus a map of folders and their files. Call this first. |
| `get_module(name)` | Module summary and per-file one-liners for one folder or file path. |
| `get_changes_since(since)` | Edits logged after an ISO timestamp or after a session's last change. |
| `record_changes(files, summary, reason, session)` | Call once after all edits. The only way the agent writes to memory. |
| `refresh(max_tokens)` | Re-scan and re-summarize only changed files, with an optional token budget. |

The same functions are available as a CLI (`agentmem build | show | stats`). CLI activity is logged as `cli_call`, so it never mixes with the server's `tool_call` metrics.

## Three layers of enforcement

1. **Rule file (`AGENTS.md`).** Tells the agent to call `get_overview()` first, skip `get_module()` when the overview already names the file, avoid whole-repo scans, make the smallest change, and call `record_changes` once at the end. The rules are short on purpose: the file is resent with every request, so every line is paid for repeatedly.
2. **Tool design (`src/agentmem/`).** Tools return summaries instead of source. Secret files (`.env`, `*.pem`, `*.key`, `id_rsa`, and content patterns) are never indexed. Paths passed to `record_changes` are resolved and rejected if they leave the project.
3. **Pre-tool-use hook (`hooks/block_scan.py`).** Runs before each agent tool call. Blocks whole-project scans (`find .`, `tree`, `ls -R`, recursive `grep`/`rg`, `**/*` globs, reading a directory) and any direct access to `.agentmem/`, including through symlinks. It exits 2 with a message redirecting the agent to the MCP tools. It fails closed on unparseable input or unresolvable paths, and degrades gracefully (exit 0 plus a stderr note) on an import or database error, so a bug in the hook cannot lock the agent out of its own work.
   Set `AGENTMEM_LOG_ONLY=1` to count would-be blocks without blocking. This is how the baseline runs below were measured with the same counters.

The hook is client-side guidance, not a sandbox.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e . pytest

# Real LLM summaries need a Gemini API key (never committed).
# Without a key agentmem runs in a clearly labeled fallback mode.
export GEMINI_API_KEY="your-key"     # check: echo ${#GEMINI_API_KEY} prints a nonzero number

agentmem build --root /path/to/your/project
agentmem build --root /path/to/your/project --max-tokens 20000   # with a budget
agentmem show  --root /path/to/your/project                       # what the agent reads first
agentmem stats --root /path/to/your/project                       # metrics; add --reset to clear
```

### Connect Claude Code

```bash
# 1. MCP server (use absolute paths)
claude mcp add agentmem \
  -e AGENTMEM_ROOT=/path/to/your/project \
  -- /path/to/agentmem/.venv/bin/python -m agentmem.server

# 2. Rules
cp AGENTS.md /path/to/your/project/
echo "@AGENTS.md" > /path/to/your/project/CLAUDE.md

# 3. Hook: /path/to/your/project/.claude/settings.json
{
  "hooks": {
    "PreToolUse": [{
      "matcher": "Bash|Glob|Grep|Read|Edit|Write|MultiEdit",
      "hooks": [{
        "type": "command",
        "command": "/path/to/agentmem/.venv/bin/python /path/to/agentmem/hooks/block_scan.py"
      }]
    }]
  }
}
```

Add `.agentmem/` to your project's `.gitignore`. Claude Code asks you to trust the folder before it runs a hook. Other agents with tool-call hooks can use the same script. Hook formats vary by agent and version, so check your agent's docs.

## Tests

```bash
python -m pytest -q
python tests/test_hook.py
```

## Benchmark

The benchmark measures the one-time build cost, the size of one overview compared with the project's source, and a per-task payback from agent runs you measured yourself. It does not simulate an agent.

```bash
# Static numbers plus a build in a temporary copy
python benchmark/run_benchmark.py --project /path/to/project

# With measured agent runs
python benchmark/run_benchmark.py --project /path/to/project --runs-file benchmark/results/runs_flask.json
```

`runs_flask.json` format (take values from `/cost` and the session transcript):

```json
{"runs": [
  {"condition": "baseline",  "task": "my-task", "input_tokens": 120000,
   "cost_usd": 0.54, "files_read": 3, "tool_calls": 0, "diff_nonempty": true},
  {"condition": "with_tool", "task": "my-task", "input_tokens": 116000,
   "cost_usd": 0.52, "files_read": 2, "tool_calls": 2, "diff_nonempty": true}
]}
```

Runs with an empty diff are discarded, because an agent that changed nothing measured nothing.

## Results

All agent runs used Claude Code with Opus 5.5. Each run started from the same git commit, with the same prompt. Baseline runs had no agentmem server and no rule file. They used the hook in log-only mode.

### Static: how much does the map cost?

| Project | Source tokens | One `get_overview` | Overview / source | One-time build |
|---|---|---|---|---|
| Stub project (38 files) | 1,571 | 759 | 48.3% | 17,239 Gemini tokens |
| Flask (92 files) | 369,601 | 966 | 0.3% | 51,649 Gemini tokens (about $0.02) |

The overview grows slowly with project size while the source grows fast. On a project this small, the overview is half the size of the whole codebase, so there is nothing to save.

### Agent runs (cost per session)

| Project | Task | N | Baseline | With agentmem | Result |
|---|---|---|---|---|---|
| Stub, 38 files | Fix a named file | 1 | $0.53 | $0.69 | Costs more. Pre-optimization tool and rules. |
| Flask | Change a config default (easy to grep) | 1 | $0.54 | $0.52 | About equal |
| Flask | Find where default HTTP methods are set, change it (vague) | 2 | $2.62, $1.72 (mean $2.17) | $1.39, $1.63 (mean $1.51) | About 30% cheaper on average, with wide spread |

Notes on the table:

- **The vague-task pairs disagree.** Pair 1 was 47% cheaper ($2.62 vs $1.39). Pair 2 was 5% cheaper ($1.72 vs $1.63), which is inside run-to-run noise. In pair 2 the baseline also edited a second file, so the two runs did different amounts of work. Baseline cost varied by 52% between two identical runs.
- **Noise is large.** Identical runs differed by about 15% on simple tasks and by more on vague ones. Every row has N of 1 or 2, so treat the table as directional.
- **We found and fixed a loss.** On the easy Flask task, the first version of the tool cost $0.97 against a $0.54 baseline (+80%). The causes were extra requests from separate change-logging calls, a rule that caused an unrequested changelog edit, and verbose rules. Trimming `AGENTS.md`, replacing `record_change` with a single batched `record_changes` call, and listing each module's files in the overview brought it to $0.52.
- **Build and session costs use different units.** The build is paid in Gemini tokens and savings are measured in Claude input tokens, so only the dollar comparison is meaningful. Break-even also assumes the build is paid once and reused across sessions on the same project.

### What the results mean

- agentmem does not pay off on small, well-named projects. The agent finds the file directly, and each tool call adds a request.
- It is roughly neutral when the target is easy to grep.
- It helps when the agent would otherwise search: large repos and vague tasks, and the memory is reused across sessions.

### To reproduce the Flask numbers:

```bash
git clone --depth 1 https://github.com/pallets/flask /tmp/flask
rm -rf /tmp/flask/docs /tmp/flask/examples /tmp/flask/.github
python benchmark/run_benchmark.py --project /tmp/flask \
    --runs-file benchmark/results/runs_flask.json     # needs GEMINI_API_KEY
```

The agent-run rows are the measurements reported above. They are inputs to the script, not something it re-runs.

## Limitations

- Small sample. Agent behavior varies between identical runs, so single measurements can be off by 15% or more, and by more on vague tasks.
- The stub-project row used the pre-optimization tool and rules and was not repeated.
- Flask tests were not used to validate the changes (a pytest plugin warning stopped the suite), so run quality was judged from the diff.
- The metrics table counts only the agent's `Read` tool and agentmem calls. Shell commands such as `cat` are not counted, so the session transcript was used for tool counts.
- Token counts use the Gemini tokenizer when its model data is available, otherwise an estimate of about 4 characters per token.
- Runs in fallback mode (no API key) are not representative, and the benchmark prints a warning.
- Summaries are only as good as the code behind them. LLM summaries of near-identical stub files can contain generic filler.
- Very deep folder trees produce many small modules. Grouping by the first path levels would reduce overview noise.
- The hook is client-enforced and is not a security boundary.

## Project layout

```
src/agentmem/   server.py  tools.py  db.py  scanner.py  summarizer.py  cli.py
hooks/          block_scan.py
benchmark/      run_benchmark.py  report.py  results/
tests/          test_db.py  test_scanner.py  test_hook.py ...
AGENTS.md       rules the agent follows
```
