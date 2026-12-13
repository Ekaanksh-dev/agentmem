# Project memory rules

This project has a memory server called `agentmem`. Follow these in every session.

1. Call `get_overview()` first, before reading any file.
2. Never explore the whole repository. Do not run `find .`, `tree`, `ls -R`,
   recursive `grep`/`rg`, or `**/*` globs. These calls are blocked.
3. Call `get_module(name)` for the folder you need. Read only the files you
   must edit or understand.
4. Read a file fully before editing it.
5. After EVERY edit, call `record_change(file, summary, reason, session)`.
   Use one sentence for the summary and the same session name all session.
6. Never read or write `.agentmem/`. Only the agentmem server touches it.
7. If a file is marked "(summary outdated)", call `refresh()` or read the file.
