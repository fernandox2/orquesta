---
name: commit-sigue-la-guia
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 2
max_turns: 20
tags: [idioma]
append_system_prompt: |
  # Language
  Always respond in Spanish. Use Spanish for all explanations, comments, and communications with the user. Technical terms and code identifiers should remain in their original form.
  Maintain full orthographic correctness for Spanish, including all required diacritical marks, accents, and special characters. Never substitute accented characters with their ASCII equivalents (e.g., never write "nao" for "não", "fur" for "für", or "loeschen" for "löschen").
---
Agrega a src/auth/sesion.js una función tokenVigente(token, ahora = Date.now()) que devuelva true si el token no venció, con un comentario corto que explique qué hace, y haz el commit.
