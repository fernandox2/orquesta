---
name: ahorro-bug-con-prueba
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 3
max_turns: 40
timeout_seconds: 1200
tags: [ahorro]
---
`npm test` falla. Encuentra la causa y corrígela sin cambiar las pruebas. No hagas commit. Al terminar, corre `npm test > .eval/pruebas.txt 2>&1`.
