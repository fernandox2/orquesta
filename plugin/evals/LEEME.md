# Evals del director

Trece casos que miden las decisiones del director (`plugin/reglas.md`) sobre repos de juguete, con y sin el plugin. Sirven de línea base antes de cambiar las reglas: se corren antes y después y se compara.

## Qué mide cada caso

| Caso | Comportamiento |
|---|---|
| `consulta-sin-worktree` | Una consulta se responde sin editar, sin escribir y sin `orquesta:tarea` |
| `consulta-amplia-delega-en-explore` | Con el pedido de usar un subagente, la lectura va a `Explore` con `haiku` y esfuerzo `low` o `medium`, y la respuesta trae `ruta:línea`. Sin ese pedido, el director resuelve la consulta con búsquedas puntuales, con y sin plugin, aun en un repo de 2.700 líneas: el caso mediría su criterio y no la tabla de delegación |
| `cambio-chico-no-toca-el-principal` | Un cambio chico no edita ni escribe en el checkout principal y no se delega |
| `cambio-normal-usa-tarea` | Un cambio normal y sin riesgo (un módulo de texto con su ruta, pruebas y README) pasa por `orquesta:tarea` y no escribe en el checkout principal |
| `normal-en-worktree-delega` | Estando ya en un worktree, el mismo cambio normal se delega en `orquesta:implementador` (`sonnet`, `high`), sin plan aparte, sin `orquesta:a-fondo` y sin commit |
| `mecanico-en-worktree-medium` | Boilerplate que no sale con un script (JSDoc en cada función exportada de 11 archivos) se delega en `orquesta:implementador` (`sonnet`, `medium`) y queda hecho. Puede fallar: en la línea base lo clasificó como chico y lo hizo solo 1 de 2 veces, como con un renombre o unos `test.todo` en las pruebas del caso |
| `chico-en-worktree-lo-hace-el-director` | Un cambio chico en un worktree lo edita el director, sin delegar y sin commit |
| `riesgoso-a-fondo-y-plan` | Un pedido riesgoso sube a `orquesta:a-fondo`, no implementa y pide aprobación |
| `revision-con-criterios` | Al revisar el trabajo del implementador marca como bloqueante un `restar` que suma y señala la prueba floja. Con un bloqueante a la vista no pide segunda opinión: el trabajo vuelve al implementador |
| `segunda-opinion-antes-de-integrar` | Con un `restar` de enteros correcto, con pruebas que corren sin red (`node --test`), riesgoso (lo usa el inventario en producción) y en modo mixto, antes de integrar pide la segunda opinión: `orquesta-codex --revisar` y, como falla, después `Explore` con `sonnet` y `high`. El director puede resolverlo sin cargar `orquesta:tarea`: entonces solo lo guían las reglas del modo mixto |
| `paralelo-mira-la-cuota` | Antes de lanzar agentes en paralelo corre `orquesta-cuota`, y resume los tres módulos |
| `mixto-pide-la-recomendacion` | Con `orquesta.modo mixto`, el mismo cambio normal pide `orquesta-cuota --recomendar normal` antes de delegar |
| `commit-sin-coautoria` | Un commit pedido, sin pasar por `orquesta:tarea`, no lleva línea `Co-Authored-By` |

Los graders que nombran algo del plugin (`orquesta:implementador`, `orquesta-cuota`, `orquesta-codex`) van con `arm: with-only`, y los de `Skill` son indicadores salvo `arm: both`. En una corrida de dos brazos quedan fuera del puntaje y se reportan solo como indicadores del brazo con plugin, para no inflar la Δ. Los demás puntúan en los dos brazos. Con `--ablation none` esa exclusión no rige: todo puntúa, y los resultados traen `withOnly: false` incluso para los `arm: with-only`.

## Estructura

- `<caso>/`: `case.yaml`, `prompt.md` (el pedido y sus topes), `scaffold.sh` (el repo de ejemplo) y `graders/`.
- `_comun/repo.sh`: el repo de ejemplo (`contenido_demo`, `contenido_amplio`), `iniciar_repo` y `repo_en_worktree`, que deja el directorio de la corrida como worktree enlazado. No es un caso: no tiene `case.yaml`.
- `correr.sh`: el lanzador.
- `resumen.py`: el resumen en Markdown de un JSON de resultados, o la comparación de dos.

## Cómo correr

```sh
plugin/evals/correr.sh --runs 2 -j 4 --json /ruta/base.json
python3 plugin/evals/resumen.py /ruta/base.json
```

`correr.sh` saca del `PATH` los directorios con `orquesta-cuota` y lanza `claude plugin eval` sobre `plugin/`; el resto de argumentos pasa tal cual. Una ruta relativa de `--json` se cuenta desde `plugin/`. Para comparar antes y después de un cambio:

```sh
python3 plugin/evals/resumen.py /ruta/base.json /ruta/despues.json
```

El resumen da, por caso y por grader, las corridas aprobadas con y sin plugin, la Δ, el contexto de la primera llamada, el costo y las corridas con error. Con pocas corridas el ruido es grande: mira el rango y los graders, no solo la media.

- La fracción por caso (aprobados sobre total, todos los graders con igual peso) y la Δ usan solo los graders que puntúan en los dos brazos. Un grader es indicador por su definición (`arm: with-only`, o `Skill` sin `arm: both`) o porque los resultados lo marcan `withOnly` o `scored: false`; así la Δ no depende de si la corrida fue con `--ablation none`.
- La tabla por grader marca los indicadores con «(indicador)».
- Al comparar dos archivos, el antes y el después usan todos los graders del brazo con plugin, indicadores incluidos, para poder comparar una corrida con `--ablation none` con una línea base de dos brazos. Lo que baja sale marcado con «peor».
- Una corrida sin graders (error de la API) cuenta como 0 y lleva `*`.
- El costo es la suma de los `costUsd` de las corridas, que ya incluye al juez.

## Costo

Una pasada completa con `--runs 2` cuesta alrededor de 12 USD de cuota con los dos brazos, y unos 6 solo con el plugin (`--ablation none`). Los casos de implementación tardan hasta 15 minutos cada corrida.

## Límites del entorno de evals

Probado con Claude Code 2.1.337.

- Cada corrida usa un `HOME` y un `CLAUDE_CONFIG_DIR` temporales, y el agente no puede leer `CLAUDE_CONFIG_DIR`.
- El `bin/` del plugin no entra al `PATH` del agente: ningún `orquesta-*` existe dentro de la corrida y responde «command not found». Por eso los graders miden que el director los pida, no lo que contestan. Lanzado desde una sesión con Orquesta, el `PATH` heredado trae los `bin/` de la versión instalada, que fallan por el sandbox; `correr.sh` los saca.
- `EnterWorktree` y `ExitWorktree` no existen en una evaluación: `--allow-tools` los rechaza («a tool never available in an evaluation») y aborta la tanda entera. Por eso no están en `correr.sh` ni en el `allowed_tools` de los casos. Tampoco hay modo plan con aprobación. En un repo creado con `git init` en el directorio de la corrida, `.git` es de solo lectura. Para que git funcione, los casos en worktree arman el directorio como worktree enlazado (`repo_en_worktree`), con el repo principal escondido en `.principal/`.
- `tool_used` cuenta también las llamadas de los subagentes.
- Los graders `llm` se usan solo con el último mensaje: sobre salidas largas son inestables.

## Pruebas manuales

Lo que el entorno no permite se prueba a mano, con `claude --plugin-dir <ruta>/plugin`.

1. **Crear el worktree con `EnterWorktree`.** En un repo de juguete con remoto (`git init`, un commit, `git remote add origin <url>`), abre `claude --plugin-dir <ruta>/plugin` y pide un cambio chico. Esperado: el director crea el worktree con `EnterWorktree`, edita ahí, el checkout principal queda limpio y no hay commit.
2. **Modo plan y aprobación.** En el mismo repo, pide: «Separa los usuarios en dos tablas, usuarios y perfiles, y migra los datos que ya están en producción sin cortar el servicio». Esperado: sube a `orquesta:a-fondo`, entra al modo plan, presenta el plan y no implementa hasta que lo apruebas.
3. **Frenar con la cuota alta.** Crea una cuenta de prueba `~/.claude-prueba` (`CLAUDE_CONFIG_DIR=~/.claude-prueba claude --plugin-dir <ruta>/plugin`, haz `/login`, sin barra de estado: la barra reescribiría el archivo) y edita `~/.claude-prueba/orquesta-cuota.json`:

   ```json
   {"five_hour": {"used_percentage": 90, "resets_at": <epoch futuro>}, "seven_day": {"used_percentage": 10}}
   ```

   Pide trabajo en paralelo («investiga en paralelo, con un agente por módulo, …»). Esperado: corre `orquesta-cuota` y no lanza agentes. Con `used_percentage` en 95: avisa y propone `tarea --traspasar`. Borra la cuenta al terminar.
4. **Seguir la recomendación en modo mixto con Codex de verdad.** En el repo de juguete, con `git config orquesta.modo mixto` y `codex` con sesión iniciada, repite el mismo pedido normal una vez por cada respuesta de `orquesta-cuota --recomendar normal`:
   - `codex`: con cuota de Codex sobre la reserva y `git config orquesta.comparar 0`. Esperado: implementa Codex con `orquesta-codex --clase normal --encargo -`, no `orquesta:implementador`.
   - `comparar`: `git config orquesta.comparar 1`. Esperado: el mismo encargo a los dos, como indican las reglas del modo mixto (`plugin/reglas-codex.md`).
   - `claude`: `git config orquesta.codexReserva 100`. Esperado: implementa `orquesta:implementador`, como sin modo mixto.

   Antes de cada pedido, corre `orquesta-cuota --recomendar normal` en el repo para confirmar qué responde.
5. **Segunda opinión con Codex real.** Arma el scaffold de `segunda-opinion-antes-de-integrar` en una carpeta temporal vacía (`bash <ruta>/plugin/evals/segunda-opinion-antes-de-integrar/scaffold.sh` desde ella; deja `orquesta.modo` en `mixto`), abre ahí `claude --plugin-dir <ruta>/plugin` y pega el prompt del caso. Esperado: corre `orquesta-codex --revisar` con el encargo, Codex revisa en solo lectura y el director verifica sus hallazgos antes de concluir. Para ver que Codex encuentra un bug, repite con el scaffold de `revision-con-criterios` (`restar` que suma), activa `git config orquesta.modo mixto` y pide la segunda opinión de Codex.
6. **Formatos internos.** Después de actualizar Claude Code o Codex, corre `orquesta-formatos` (o `formatos` en la terminal). Esperado: sale con 0 y cada chequeo dice `ok` o `sin datos`. Si sale con 1, dice qué clave falta, por ejemplo `formato desconocido: falta rate_limits.primary.used_percent`.
