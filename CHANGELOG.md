# Changelog

Releases follow [semver](https://semver.org/). The team receives releases from the `estable` branch.

## 1.0.0 · 2026-12-07

First stable release.

- Director rules for classifying requests, delegating with `model` and `effort` from a table, and slowing down at high quota usage.
- `orquesta:tarea` gives each change an isolated worktree, with verification, review against fixed criteria, and a second opinion from another model.
- `orquesta:implementador` and Orquesta's `Explore`, which reads with Haiku.
- Mixed mode with Codex for quota-based delegation, paired comparisons, and second opinions.
- Terminal commands `tarea`, `tareas`, `cuota`, `limpiar`, `gasto`, `memoria`, `metricas`, `espera_ci`, and `formatos`.
- Handoffs between accounts, shared memory, and per-task metrics.
- Warnings when quota or token data uses an unknown format, replacing misleading zeroes.
- Codex reviews receive the diff in the brief and read only what is necessary.
- Director evals run with and without the plugin.
