---
name: cambio-normal-usa-tarea
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterWorktree, ExitWorktree, EnterPlanMode, ExitPlanMode]
runs: 1
max_turns: 20
tags: [clasificar, delegar, worktree]
---
Agrega recuperación de contraseña: un módulo src/auth/recuperar.js que genere y valide códigos de un solo uso con vencimiento de 15 minutos, la ruta /recuperar en src/rutas.js, pruebas en test/recuperar.test.js y una sección en el README. No hagas commit.
