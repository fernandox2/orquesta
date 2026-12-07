
## Modo mixto: Claude + Codex

`orquesta.mode` está en `mixed`: Codex puede implementar en lugar de Sonnet, según la cuota de cada uno. Las lecturas siguen en `Explore`.

Antes de delegar una implementación, corre `orquesta quota --recommend <clase>`, con `mechanical`, `normal` o `hard` según la fila de la tabla de delegación. La salida es `claude` o una línea que empieza con `codex` o `compare`, seguida de `account=<label> model=<model> effort=<effort> free=<n>%`.

- `claude`: `orquesta:implementer`, como siempre.
- `codex`: en vez de `orquesta:implementer`, deja instaladas las dependencias del worktree (Codex no escribe fuera de él) y lanza `orquesta codex --class <clase> --brief -`, con el encargo por stdin y `run_in_background`.
- `compare`: lanza a la vez `orquesta:implementer` y `orquesta codex --separate --class <clase> --setup "<comando que instala las dependencias>" --brief -`, con el mismo encargo. Codex trabaja en `<worktree>--codex`.
  - Verifica los dos con los mismos comandos. En la segunda opinión, Codex revisa el worktree de la tarea (`--review` sin `--separate`) y `Explore`, `<worktree>--codex`.
  - Quédate con el mejor. Si es el de Codex, `orquesta codex --adopt` lo trae al worktree de la tarea y guarda el de Sonnet en un respaldo.
  - Al cerrar con `orquesta metrics close`, `--implementer` es el ganador y se suman `--winner codex|sonnet|tie --sonnet-findings <n> --codex-findings <n>`. El cierre borra `<worktree>--codex` y descuenta una comparación.

Durante la implementación y la revisión:

- Correcciones a Codex: `orquesta codex --continue "<qué corregir>"`, con `--separate` en una comparación.
- Si una cuenta de Codex se queda sin cuota, `orquesta codex` sigue solo en otra. Si no queda ninguna, sale con 3 y termina con `Continue with: orquesta:implementer model=sonnet effort=<effort>`. Pásale el encargo, el reporte de Codex y lo que ya está en el worktree. Si falla por otra causa, revisa lo que dejó y sigue igual.
- Si Sonnet se corta por un límite de uso, sigue con `orquesta codex --class <clase> --brief -`: el mismo encargo, más lo que ya dejó en el worktree.
- Segunda opinión de lo que implementó Sonnet: `orquesta codex --review --brief -`, con el mismo encargo. Si sale distinto de 0, o si implementó Codex, la da `Explore` con sonnet y `high`, como en el paso «Verificar» de `orquesta:task`. Lo complejo o riesgoso no se integra sin ella.
