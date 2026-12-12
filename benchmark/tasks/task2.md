# Task 2: agentmem incremental measurement

Goal: Measure the token cost of an AI agent using agentmem.

Steps:
1. Generate the sample project (`python gen_project.py`).
2. Run `agentmem build` to index and summarize files.
3. The agent reads `get_overview()` + `get_module(name)` only for modules it needs.
4. Record llm_tokens metrics and file_read calls.

Expected: only changed files are re-summarized, and the agent reads brief summaries instead of full source — token cost bounded by budget.
