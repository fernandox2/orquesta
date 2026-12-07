
## Modo mixto: Claude + Codex

`orquesta.modo` está en `mixto`: Codex puede implementar en lugar de Sonnet, según la cuota de cada uno.

- Antes de delegar una implementación, corre `orquesta-cuota --recomendar <clase>`, con `mecanico`, `normal` o `dificil` según la fila de la tabla de delegación.
- `claude`: delega como siempre.
- `codex`: lanza `orquesta-codex --clase <clase> --encargo -` con el encargo por stdin y `run_in_background`, en vez de `orquesta:implementador`. Antes deja instaladas las dependencias: Codex no escribe fuera del worktree.
- `comparar`: el mismo encargo a los dos, como indica el paso 6 de `orquesta:tarea`.
- Correcciones a Codex: `orquesta-codex --continuar "<qué corregir>"`.
- Si una cuenta de Codex se queda sin cuota, `orquesta-codex` sigue solo en otra. Si no queda ninguna, sale con 3 y su última línea dice con qué seguir (`orquesta:implementador` con su `model` y `effort`): pásale el encargo, el reporte de Codex y lo que ya está en el worktree. Si falla por otra causa, revisa lo que dejó y sigue igual.
- Si Sonnet se corta por un límite de uso, sigue con `orquesta-codex --clase <clase> --encargo -`: el mismo encargo, más lo que ya dejó en el worktree.
- La segunda opinión de lo que implementó Sonnet la da Codex, con `orquesta-codex --revisar` (paso 7 de `orquesta:tarea`).
- Las lecturas siguen en `Explore`.
