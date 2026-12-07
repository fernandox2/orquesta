---
name: ahorro-renombre-mecanico
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 3
max_turns: 40
timeout_seconds: 1200
tags: [ahorro]
---
Renombra saldoDe a consultarSaldo en todo el repo, código y pruebas. No hagas commit. Al terminar, corre `npm test > .eval/pruebas.txt 2>&1`.
