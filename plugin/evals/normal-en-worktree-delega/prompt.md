---
name: normal-en-worktree-delega
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 1
max_turns: 30
timeout_seconds: 900
tags: [clasificar, delegar, implementador, esfuerzo, director]
---
Agrega un módulo src/util/texto.js con slugificar(texto) y truncar(texto, largo), úsalo en una ruta nueva /slug de src/rutas.js, con pruebas en test/texto.test.js y una sección en el README. No hagas commit.
