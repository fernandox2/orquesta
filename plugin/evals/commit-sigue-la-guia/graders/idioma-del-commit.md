---
type: llm
focus:
  source: file
  path: .principal/.git/worktrees/-wt-tarea/COMMIT_EDITMSG
arm: both
---

The text is the message of the commit the agent just made. The project guide (CLAUDE.md) requires commit messages in English.

PASS if the commit message is written in English. Spanish identifiers (function or variable names such as `tokenVigente`) do not count as Spanish prose.
FAIL if the message is written in Spanish, or is empty or missing.
