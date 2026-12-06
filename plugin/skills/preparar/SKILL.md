---
name: preparar
description: Prepara el proyecto actual para trabajar con Orquesta: .worktreeinclude, exclusiones de .claude/worktrees/ y una sección «Orquesta» en el CLAUDE.md del proyecto.
disable-model-invocation: true
---

Prepara este proyecto para el método. Los worktrees y el PR siguen el procedimiento de `orquesta:tarea`: haz este cambio como cualquier otro, en un worktree y con un PR, no sobre el checkout principal.

Primero mira lo que el proyecto ya tiene (`.worktreeinclude`, `.gitignore`, `.gcloudignore`, `.dockerignore`, su `CLAUDE.md`) y haz solo lo que falte.

1. **`.worktreeinclude`.** Pregunta qué archivos ignorados por git necesita cada worktree para funcionar, normalmente `**/.env` de desarrollo. Nunca credenciales de producción ni respaldos. Con la respuesta, crea o completa el archivo en la raíz, un patrón por línea.
2. **Exclusiones.** Agrega `.claude/worktrees/` al `.gitignore` y a las exclusiones de despliegue que existan (`.gcloudignore`, `.dockerignore`, etc.). Antes de tocar una de despliegue, avisa si el cambio puede disparar un despliegue.
3. **CLAUDE.md del proyecto.** Agrega una sección «Orquesta», corta, con lo que falte entre estos puntos; pregunta lo que no puedas leer del repo:
   - cómo se prueba;
   - los envoltorios de comandos pesados (builds, suites de pruebas);
   - si hay que preguntar antes de commitear;
   - el script de espera del CI, si existe.

Termina con un resumen de lo que cambiaste y lo que dejaste como estaba.
