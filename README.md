# agentmem

Local project memory for AI coding agents. Instead of an agent re-reading your
codebase every session, agentmem scans once, writes per-file + per-module +
project summaries into a SQLite database, and serves them through MCP tools.
Agents call `get_overview()` first, then `get_module(name)` only for what they
need — saving tokens on every session.

## Three-layer design

1. **Rule file (`AGENTS.md`)** — Tells the agent to call `get_overview()` first,
   `get_module(name)` for folders it needs, and `record_change()` after every
   edit. Never scan the whole repo.
2. **MCP tools (`src/agentmem/server.py`)** — `get_overview`, `get_module`,
   `get_changes_since`, `record_change`, `refresh`. The agent's read-only
   interface to memory.
3. **Pre-commit hook (`hooks/block_scan.py`)** — Blocks whole-project scans
   (`find .`, `tree`, `ls -R`, recursive grep/rg, `**/*` globs) and direct
   access to `.agentmem/`. Fails closed; the agent must use the MCP tools.

## Install

```bash
# Create and activate the venv
python -m venv .venv
source .venv/bin/activate

# Install the package (includes sentencepiece + protobuf for real token counting)
.venv/bin/python -m pip install -e .

# Optional: set a Gemini API key for real LLM summaries
export GEMINI_API_KEY="your-key"
```

Without a key, agentmem runs in fallback mode (rule-based summaries, zero token
cost, suitable for testing).

## Usage

```bash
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
```

## Run the benchmark

The benchmark measures the one-time build cost and payback break-even from
measured agent runs (it does not simulate an agent):

```bash
# Generate the sample project
.venv/bin/python gen_project.py

# Run the benchmark (needs a --runs-file of measured agent runs)
.venv/bin/python benchmark/run_benchmark.py \
    --project benchmark/sample_project \
    --runs-file my_runs.json

# Render a Markdown report
.venv/bin/python benchmark/report.py results.json
```

`--runs-file` expects measured values (from `/cost` and `agentmem stats`):

```json
{"runs":[{"condition":"baseline","task":"refactor","input_tokens":50000,
  "output_tokens":2000,"cost_usd":0.53,"files_read":6,"tool_calls":0,
  "api_seconds":20,"diff_nonempty":true}]}
```

## Limitations

- Savings appear on large projects and vague tasks. On small, well-named
  projects, tool-call overhead can cost more than the file reads it saves.
- Token counts are estimates unless real API usage metadata is available.
- Runs on fallback mode (no API key) are not representative of real savings.
