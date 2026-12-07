
## Modo mixto: Claude + Codex

`orquesta.modo` está en `mixto`: Codex puede implementar en lugar de Sonnet, según la cuota de cada uno. Las lecturas siguen en `Explore`.

Antes de delegar una implementación, corre `orquesta-cuota --recomendar <clase>`, con `mecanico`, `normal` o `dificil` según la fila de la tabla de delegación, y sigue la respuesta:

- `claude`: `orquesta:implementador`, como siempre.
- `codex`: en vez de `orquesta:implementador`, deja instaladas las dependencias del worktree (Codex no escribe fuera de él) y lanza `orquesta-codex --clase <clase> --encargo -`, con el encargo por stdin y `run_in_background`.
- `comparar`: lanza a la vez `orquesta:implementador` y `orquesta-codex --aparte --clase <clase> --preparar "<comando que instala las dependencias>" --encargo -`, con el mismo encargo. Codex trabaja en `<worktree>--codex`.
  - Verifica los dos con los mismos comandos. En la segunda opinión, Codex revisa el worktree de la tarea (`--revisar` sin `--aparte`) y `Explore`, `<worktree>--codex`.
  - Quédate con el mejor. Si es el de Codex, `orquesta-codex --adoptar` lo trae al worktree de la tarea y guarda el de Sonnet en un respaldo.
  - Al cerrar, `--implementador` es el ganador y se suman `--ganador codex|sonnet|empate --hallazgos-sonnet <n> --hallazgos-codex <n>`. El cierre borra `<worktree>--codex` y descuenta una comparación.

Durante la implementación y la revisión:

- Correcciones a Codex: `orquesta-codex --continuar "<qué corregir>"`, con `--aparte` en una comparación.
- Si una cuenta de Codex se queda sin cuota, `orquesta-codex` sigue solo en otra. Si no queda ninguna, sale con 3 y su última línea dice con qué seguir (`orquesta:implementador` con su `model` y `effort`): pásale el encargo, el reporte de Codex y lo que ya está en el worktree. Si falla por otra causa, revisa lo que dejó y sigue igual.
- Si Sonnet se corta por un límite de uso, sigue con `orquesta-codex --clase <clase> --encargo -`: el mismo encargo, más lo que ya dejó en el worktree.
- Segunda opinión de lo que implementó Sonnet: `orquesta-codex --revisar --encargo -`, con el mismo encargo. Si sale distinto de 0, o si implementó Codex, la da `Explore` con sonnet y `high`, como en el paso «Verificar» de `orquesta:tarea`. Lo complejo o riesgoso no se integra sin ella.
