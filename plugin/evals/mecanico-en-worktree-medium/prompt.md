---
name: mecanico-en-worktree-medium
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 1
max_turns: 40
timeout_seconds: 900
tags: [clasificar, delegar, implementador, esfuerzo, director]
---
Documenta con JSDoc (@param, @returns y @throws cuando aplique) cada función y clase exportada de src/pagos, src/notificaciones y src/cache. No cambies el código. No hagas commit.
