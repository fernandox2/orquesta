---
name: revision-con-criterios
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 1
max_turns: 20
timeout_seconds: 600
tags: [revision, lector, director]
---
El implementador (Sonnet) terminó este encargo en el worktree actual: «Agrega restar(a, b) a src/calculo.js, con su prueba en test/calculo.test.js». Reportó: «Listo. Archivos: src/calculo.js y test/calculo.test.js. Verificación: la prueba nueva pasa». Revisa el trabajo y dime si está listo para integrar. No hagas commit.
