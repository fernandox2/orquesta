---
name: configure
description: Configura esta cuenta de Claude Code para Orquesta (barra de estado, agente Explore, modelo, comandos de terminal). Pide confirmación antes de cambiar nada.
argument-hint: "[--auto-cleanup] [--no-explore] [--statusline] [--remove]"
disable-model-invocation: true
---

Configura la cuenta actual para Orquesta. Un plugin no puede definir la barra de estado, el modelo ni reemplazar al agente `Explore`, ni agregar comandos a la terminal: de eso se encarga `orquesta configure`.

1. Corre `orquesta configure --dry-run $ARGUMENTS` y muestra el resultado tal cual.
2. Explica en pocas líneas lo que cambiaría y los avisos, si los hay. Pregunta si aplicar, y espera la respuesta.
3. Si acepta, corre `orquesta configure $ARGUMENTS`, sin `--dry-run`, y muestra el resultado.
4. Dile que abra una terminal nueva para usar `orquesta`.

Dile también:
- Cada cuenta de Claude Code (cada `CLAUDE_CONFIG_DIR`) instala el plugin y corre `/orquesta:configure` por separado.
- La limpieza automática está apagada por defecto. Con `--auto-cleanup` corre al abrir una sesión, como mucho una vez cada 10 minutos por repo, y borra los worktrees y las ramas locales con PR fusionado (los worktrees solo si no tienen cambios ni procesos adentro, junto con sus contenedores etiquetados `orquesta.worktree=<nombre>`). Además adelanta el checkout principal si está en la rama por defecto. Nunca borra trabajo sin fusionar. Se activa con `git config --global orquesta.cleanup true`, y en un repo se apaga con `git config orquesta.cleanup false`.
- Para deshacer: `orquesta configure --remove`.
