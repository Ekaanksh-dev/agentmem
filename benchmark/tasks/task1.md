# Task 1: Baseline token measurement

Goal: Measure the token cost of an AI agent scanning a codebase without agentmem.

Steps:
1. Generate the sample project (`python gen_project.py`).
2. Have the agent read/source every `.py` file directly.
3. Record total characters/tokens read.

Expected: every file is read in full on every session — high token cost, O(files) per session.
