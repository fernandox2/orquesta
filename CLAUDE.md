# Orquesta: desarrollo

Plugin de Claude Code con su marketplace. Esta guía es para quien desarrolla Orquesta; las reglas que recibe el director viven en `plugin/reglas.md`.

## Estructura

| Ruta | Qué es |
|---|---|
| `.claude-plugin/marketplace.json` | El marketplace; apunta a `./plugin` |
| `plugin/.claude-plugin/plugin.json` | El manifiesto. Su `version` decide qué recibe el equipo: ver «Publicar una versión» |
| `CHANGELOG.md` | Lo que trae cada versión, con su fecha |
| `plugin/reglas.md` | Las reglas del director. Un `CLAUDE.md` dentro del plugin no se carga, así que `bin/orquesta-inicio` las entrega con SessionStart (tope de 10.000 caracteres, sumando `reglas-codex.md`) |
| `plugin/reglas-codex.md` | Lo que se suma a las reglas con `orquesta.modo mixto` |
| `plugin/agents/`, `plugin/skills/`, `plugin/hooks/hooks.json` | Lo que Claude Code carga del plugin |
| `plugin/extras/Explore.md` | El lector; un plugin no puede reemplazar al `Explore` integrado, así que `orquesta-configurar` lo copia a la cuenta |
| `plugin/bin/` | Los comandos `orquesta-*`; entran al PATH del Bash de Claude |
| `plugin/lib/orquesta_cuenta.py` | Copia estable (los archivos que lleva están en `ARCHIVOS_ESTABLES`: un script de la copia que importa de `lib/` necesita esa biblioteca en la lista) y Explore, compartidos por `orquesta-configurar` y `orquesta-inicio` |
| `plugin/lib/orquesta_registro.py` | Directorio de datos (`ORQUESTA_DATOS`), identidad de la tarea, registro de `metricas.jsonl` y `cuota.jsonl` y los tres estados de lectura: datos, sin datos y formato desconocido |
| `plugin/lib/orquesta_codex.py` | Cuentas y cuota de Codex y la recomendación de quién implementa |
| `plugin/lib/orquesta_transcripciones.py` | Lectura de las conversaciones guardadas, para `orquesta-gasto` y `orquesta-metricas` |
| `plugin/shell/orquesta.zsh` | `tarea`, `tareas`, `cuota`, `formatos`, `limpiar`, `gasto`, `memoria`, `metricas` y `espera_ci` para la terminal; se carga desde la copia estable en `<cuenta>/orquesta/` |
| `plugin/evals/` | Los evals del director: un directorio por caso (`prompt.md`, `scaffold.sh`, `graders/`), `_comun/repo.sh` con los repos de ejemplo, `correr.sh` (lanza `claude plugin eval` con el `PATH` limpio), `resumen.py` (resume y compara corridas) y `LEEME.md` (qué mide cada caso, el costo y las pruebas manuales) |
| `test/*.test.sh` | Las pruebas |

## Convenciones

- Todo en español: textos, mensajes, documentación.
- Sin comentarios en el código, salvo un POR QUÉ que no se pueda inferir.
- Bash compatible con 3.2 (el de macOS). Python 3 solo con la biblioteca estándar.
- Nombres y rutas genéricos: ninguna ruta, cuenta ni dato personal en archivos del repo.
- Las reglas y las skills nombran los agentes y las skills con su prefijo: `orquesta:implementador`, `orquesta:tarea`, `orquesta:a-fondo`. `Explore` conserva su nombre.

## Pruebas

```sh
for t in test/*.test.sh; do bash "$t" || echo "FALLA $t"; done
claude plugin validate .
claude plugin validate plugin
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

El checkout tiene que estar en main y al día. Lo que dejó `configurar` no se toca.

## Para probar a mano

`claude --plugin-dir ./plugin` carga el plugin sin instalarlo. Una cuenta de prueba aparte: `CLAUDE_CONFIG_DIR=<carpeta temporal> claude --plugin-dir ./plugin`.

Las pruebas usan un `codex` falso. Contra Codex de verdad, que gasta cuota real: un repo de juguete con remoto, un worktree, `ORQUESTA_DATOS=<carpeta temporal>` y `orquesta-codex --encargo -` desde el worktree.
