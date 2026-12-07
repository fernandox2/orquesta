# Cambios

Las versiones siguen [semver](https://semver.org/lang/es/). El equipo las recibe desde la rama `estable`.

## 1.0.0 · 2026-12-07

Primera versión estable.

- Las reglas del director: clasificar el pedido, delegar con `model` y `effort` según una tabla, y frenar con la cuota alta.
- `orquesta:tarea`: cada cambio en un worktree aislado, con verificación, revisión con criterios fijos y segunda opinión de otro modelo.
- `orquesta:implementador` y el `Explore` de Orquesta, que lee con Haiku.
- El modo mixto con Codex: quién implementa según la cuota, comparación pareada y segunda opinión.
- En la terminal: `tarea`, `tareas`, `cuota`, `limpiar`, `gasto`, `memoria`, `metricas`, `espera_ci` y `formatos`.
- Traspaso entre cuentas, memoria compartida y métricas por tarea.
- Avisos de formato desconocido en la cuota y en los tokens, en vez de mostrar 0.
- La revisión de Codex lleva el diff en el pedido y lee solo lo necesario.
- Evals del director, con y sin el plugin.
