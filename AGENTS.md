# agentmem rules

1. Call `get_overview()` first. It lists each module's files.
2. Do not scan the repo (`find`, `tree`, `ls -R`, recursive `grep`, `**/*`); these are blocked.
3. If the overview already names the file you need, read it directly.
   Call `get_module(name)` only when it does not.
4. For files over 200 lines, `grep -n` the file, then read only the needed lines.
5. Make the smallest change that does the task. Do not edit changelogs,
   docs, or tests unless asked.
6. When all edits are done, call `record_changes` ONCE with every edited file
   and one summary sentence. Never call it between edits.
7. Never touch `.agentmem/`. If a file is marked "(summary outdated)", read it.