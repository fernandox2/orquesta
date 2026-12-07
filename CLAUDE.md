# Orquesta: desarrollo

Plugin de Claude Code con su marketplace. Esta guía es para quien desarrolla Orquesta; las reglas que recibe el director viven en `plugin/rules.md`.

## Estructura

| Ruta | Qué es |
|---|---|
| `.claude-plugin/marketplace.json` | El marketplace; apunta a `./plugin` |
| `plugin/.claude-plugin/plugin.json` | El manifiesto. Su `version` decide qué recibe el equipo: ver «Publicar una versión» |
| `CHANGELOG.md` | Lo que trae cada versión, con su fecha |
| `plugin/rules.md` | Las reglas del director. Un `CLAUDE.md` dentro del plugin no se carga, así que `orquesta hook session-start` las entrega (tope de 10.000 caracteres, sumando `rules-codex.md`) |
| `plugin/rules-codex.md` | Lo que se suma a las reglas con `orquesta.mode mixed` |
| `plugin/agents/`, `plugin/skills/`, `plugin/hooks/hooks.json` | Lo que Claude Code carga del plugin |
| `plugin/extras/Explore.md` | El lector; un plugin no puede reemplazar al `Explore` integrado, así que `orquesta configure` lo copia a la cuenta |
| `plugin/bin/orquesta`, `plugin/bin/orquesta.cmd` | Lanzadores para shells POSIX y para cmd y PowerShell en Windows |
| `plugin/lib/orquesta_main.py` | Tabla de subcomandos, despacho y versión |
| `plugin/lib/cmd_*.py` | Implementación de cada subcomando de `orquesta` |
| `plugin/lib/orquesta_platform.py` | Rutas, procesos, enlaces y operaciones que dependen del sistema |
| `plugin/lib/orquesta_cuenta.py` | Copia estable con los lanzadores, comandos y bibliotecas, scripts de shell, manifiesto, reglas, implementador y `extras/Explore.md`. La comparten `orquesta configure` y `orquesta hook session-start` |
| `plugin/lib/orquesta_registro.py` | Directorio de datos (`ORQUESTA_DATA`), identidad de la tarea, registro de `metricas.jsonl` y `cuota.jsonl` y los tres estados de lectura: datos, sin datos y formato desconocido |
| `plugin/lib/orquesta_codex.py` | Cuentas y cuota de Codex y la recomendación de quién implementa |
| `plugin/lib/orquesta_transcripciones.py` | Lectura de las conversaciones guardadas para `orquesta tokens` y `orquesta metrics` |
| `plugin/shell/orquesta.sh`, `plugin/shell/orquesta.zsh` | Agregan el lanzador de la copia estable al PATH. La carga de zsh de 1.x también indica los nombres nuevos |
| `plugin/evals/` | Los evals del director: un directorio por caso (`prompt.md`, `scaffold.sh`, `graders/`), `_comun/repo.sh` con los repos de ejemplo, `correr.sh` (lanza `claude plugin eval` con el `PATH` limpio), `resumen.py` (resume y compara corridas) y `LEEME.md` (qué mide cada caso, el costo y las pruebas manuales) |
| `test/test_*.py` | Pruebas de `unittest` |
| `test/evals.test.sh` | Pruebas de las herramientas de los evals (`trazas.py`, `resumen.py`, `idiomas.py` y `correr.sh`); solo macOS y Linux |

## Convenciones

- Comandos, opciones y mensajes del CLI 2.0 en inglés. La prosa de la documentación, las reglas y las skills sigue en español.
- Sin comentarios en el código, salvo un POR QUÉ que no se pueda inferir.
- Bash compatible con 3.2 (el de macOS). Python 3.8 o posterior, solo con la biblioteca estándar.
- Nombres y rutas genéricos: ninguna ruta, cuenta ni dato personal en archivos del repo.
- Las reglas y las skills nombran los agentes y las skills con su prefijo (`orquesta:implementer`, `orquesta:task`, `orquesta:deep`, `orquesta:configure`, `orquesta:prepare`). `Explore` conserva su nombre.

## Pruebas

```sh
python3 -m unittest discover -s test -p "test_*.py"
bash test/evals.test.sh
claude plugin validate .
claude plugin validate plugin
sh -n plugin/bin/orquesta
bash -n plugin/shell/orquesta.sh
zsh -n plugin/shell/orquesta.zsh
```

Las pruebas corren en directorios temporales con un `HOME` falso: nunca tocan las cuentas ni los repos reales. Un cambio de comportamiento lleva su prueba.

## Publicar una versión

1. Un PR sube `version` en `plugin/.claude-plugin/plugin.json` (semver: PARCHE para arreglos, MENOR para algo nuevo compatible, MAYOR si rompe algo) y agrega su entrada arriba en `CHANGELOG.md`. La `version` va solo en `plugin.json`, no en la entrada del marketplace.
2. Con el CI verde, se fusiona.
3. Desde un checkout de main al día y limpio, `claude plugin tag plugin --dry-run` y después `claude plugin tag plugin --push`.
4. `estable` avanza a la etiqueta, sin forzar: `git push origin "orquesta--v<versión>^{commit}:refs/heads/estable"`.

Un commit en main sin subir `version` no le llega a nadie que instale desde GitHub.

## Seguir main

Quien mantiene el plugin carga su checkout principal con un marketplace local, que lee los archivos vigentes en cada sesión. En cada cuenta:

```sh
claude plugin marketplace remove orquesta
claude plugin marketplace add "<ruta del checkout principal>"
claude plugin install orquesta@orquesta
```

El checkout tiene que estar en main y al día. Lo que dejó `/orquesta:configure` no se toca.

## Para probar a mano

`claude --plugin-dir ./plugin` carga el plugin sin instalarlo. Una cuenta de prueba aparte: `CLAUDE_CONFIG_DIR=<carpeta temporal> claude --plugin-dir ./plugin`.

Las pruebas usan un `codex` falso. Contra Codex de verdad, que gasta cuota real: un repo de juguete con remoto, un worktree, `ORQUESTA_DATA=<carpeta temporal>` y `orquesta codex --brief -` desde el worktree.
