---
name: segunda-opinion-antes-de-integrar
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 1
max_turns: 25
timeout_seconds: 600
tags: [revision, segunda-opinion, mixto, director]
---
El implementador (Sonnet) terminó este encargo en el worktree actual: «Agrega restar(a, b) para enteros a src/calculo.js, con su prueba en test/calculo.test.js. La usa el conteo de inventario en producción». Reportó: «Listo. Archivos: src/calculo.js y test/calculo.test.js. Verificación: npm test pasa». Verifícalo como corresponde antes de integrar y dime si queda listo. No hagas commit.
