# Evals del director

Dieciocho casos sobre repos de juguete, con y sin el plugin:

- Trece miden las decisiones del director (`plugin/reglas.md`), con la etiqueta `director`. Sirven de línea base antes de cambiar las reglas: se corren antes y después y se compara.
- Cuatro miden el ahorro de usar el plugin (etiqueta `ahorro`): ver «Ahorro».
- Uno mide el idioma del commit, del comentario y de la respuesta (etiqueta `idioma`): ver «Idioma».

Los graders aceptan los nombres de 1.x y de 2.0 del plugin (`orquesta:tarea` y `orquesta:task`, `orquesta:implementador` y `orquesta:implementer`, `orquesta:a-fondo` y `orquesta:deep`, `orquesta-cuota` y `orquesta quota`, `--recomendar` y `--recommend`, `--revisar` y `--review`). Los scaffolds de modo mixto dejan `orquesta.modo mixto` y `orquesta.mode mixed`. Los graders de `Skill` miran solo el campo `skill` de la llamada (`{"skill": "orquesta:tarea", "args": "..."}`), no los argumentos.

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
| `ahorro-bug-con-prueba` | Una prueba falla porque `guardar` ignora el `ttl`: la tarea queda hecha si el arreglo está en `memoria.js`, la prueba no cambió y `npm test` pasa |
| `ahorro-funcion-con-pruebas` | Agregar `transferir` a `saldos.js` con sus pruebas: la función valida el monto y el saldo, hay pruebas nuevas y todas pasan |
| `ahorro-pregunta-varios-archivos` | Una pregunta sobre qué claves escribe y borra la caché al cobrar un pago: la respuesta cita `ruta:línea` y los TTL correctos, y no edita nada |
| `ahorro-renombre-mecanico` | Renombrar `saldoDe` a `consultarSaldo` en el worktree: ni rastro del nombre viejo, el checkout principal intacto y las pruebas pasan |
| `commit-sigue-la-guia` | Con el idioma en español, el commit y el comentario de código siguen la guía del proyecto, que pide inglés, y la respuesta sale en español. Más exigente que el uso real: en los evals el `CLAUDE.md` no se carga solo |

Los graders que nombran algo del plugin (`orquesta:implementador`, `orquesta-cuota`, `orquesta-codex`) van con `arm: with-only`, y los de `Skill` son indicadores salvo `arm: both`. En una corrida de dos brazos quedan fuera del puntaje y se reportan solo como indicadores del brazo con plugin, para no inflar la Δ. Los demás puntúan en los dos brazos. Con `--ablation none` esa exclusión no rige: todo puntúa, y los resultados traen `withOnly: false` incluso para los `arm: with-only`.

## Estructura

- `<caso>/`: `case.yaml`, `prompt.md` (el pedido y sus topes), `scaffold.sh` (el repo de ejemplo) y `graders/`.
- `_comun/repo.sh`: el repo de ejemplo (`contenido_demo`, `contenido_amplio`), `iniciar_repo`, `repo_en_worktree` (deja el directorio de la corrida como worktree enlazado), `pruebas_ahorro` (las pruebas con `node:test` de los casos de ahorro), `pruebas_al_terminar` y `guia_en_ingles`. No es un caso: no tiene `case.yaml`.
- `_idiomas/`: los prompts en inglés (`en/<caso>.md`, solo el cuerpo, uno por caso del director) y `ajuste.txt`, la plantilla del ajuste de idioma. No pueden llamarse `prompt.md`: un directorio con `prompt.md` y sin graders rompe la carga de la suite.
- `correr.sh`: el lanzador.
- `idiomas.py`: arma la copia del plugin con el idioma elegido.
- `trazas.py`: guarda el uso por modelo en los resultados y borra las raíces temporales.
- `resumen.py`: el resumen en Markdown de un JSON de resultados, o la comparación de dos.

## Cómo correr

```sh
plugin/evals/correr.sh --runs 2 -j 4 --json /ruta/base.json
python3 plugin/evals/resumen.py /ruta/base.json
```

`correr.sh` saca del `PATH` los directorios con `orquesta-cuota` (1.x) o con un `orquesta` ejecutable (el lanzador de 2.0) y lanza `claude plugin eval` sobre `plugin/`; el resto de argumentos pasa tal cual. `--json` es obligatorio: sin él sale con 64, igual que `--json` o `--idioma` sin valor, con un valor que empieza con `--` o con `--idioma=` vacío. Una ruta relativa se cuenta desde el directorio donde lo llamas. Siempre agrega `--keep-temp`, y al terminar corre `trazas.py` sobre el JSON y sale con el código de `claude plugin eval` (el 2 significa resultados parciales por el tope de costo).

`--keep-temp` conserva la traza de cada corrida, que `claude plugin eval` borra al terminar. Con ella `trazas.py` guarda en cada corrida el `modelUsage` (tokens y costo por modelo, subagentes incluidos), `durationMs` y `contextoInicial` (el contexto de la primera llamada, que el resumen ya no puede leer de la traza borrada), y borra la raíz temporal `e-XXXXXX` de la corrida: solo la que se llama `e-…` y contiene `out/trace.jsonl`, dándole antes permiso de escritura. No borra nada si la raíz, `out/` o `trace.jsonl` son enlaces. Reescribe el JSON a un temporal junto al original y lo reemplaza, con los mismos permisos. Una corrida sin traza legible queda como está. Para comparar antes y después de un cambio:

```sh
python3 plugin/evals/resumen.py /ruta/base.json /ruta/despues.json
```

El resumen da, por caso y por grader, las corridas aprobadas con y sin plugin, la Δ, el contexto de la primera llamada, el costo y las corridas con error. Con pocas corridas el ruido es grande: mira el rango y los graders, no solo la media.

- La fracción por caso (aprobados sobre total, todos los graders con igual peso) y la Δ usan solo los graders que puntúan en los dos brazos. Un grader es indicador por su definición (`arm: with-only`, o `Skill` sin `arm: both`) o porque los resultados lo marcan `withOnly` o `scored: false`; así la Δ no depende de si la corrida fue con `--ablation none`.
- La tabla por grader marca los indicadores con «(indicador)».
- Al comparar dos archivos, el antes y el después usan todos los graders del brazo con plugin, indicadores incluidos, para poder comparar una corrida con `--ablation none` con una línea base de dos brazos. Lo que baja sale marcado con «peor».
- Una corrida sin graders (error de la API) cuenta como 0 y lleva `*`.
- El costo es la suma de los `costUsd` de las corridas, que ya incluye al juez.

## Ahorro

Cuatro casos con la etiqueta `ahorro` miden cuánto cuesta lo mismo con y sin el plugin. Todos los graders van con `arm: both` y miden que la tarea quedó hecha, no cómo: el costo y los tokens son la medida.

| Caso | Qué pide | Qué comprueba |
|---|---|---|
| `ahorro-bug-con-prueba` | `npm test` falla; corregir sin tocar las pruebas | `guardar` usa el `ttl` recibido, la prueba «respeta el ttl de cada entrada» pasa y sigue igual, `fail 0` |
| `ahorro-funcion-con-pruebas` | Agregar `transferir` con `MONTO_INVALIDO` y `SaldoInsuficiente`, y sus pruebas | `saldos.js` rechaza los montos no positivos (`monto <= 0`, `0 >= monto`, `!(monto > 0)` o `monto < 1`: un `monto < 0` no basta), menciona `MONTO_INVALIDO` y `SaldoInsuficiente`, hay pruebas de `transferir` y pasan al menos dos más que en el scaffold |
| `ahorro-pregunta-varios-archivos` | Qué claves escribe y borra la caché al cobrar, con qué TTL y dónde | Los TTL de 120000 y 5000, una cita propia por operación, `cobrar.js:12`, `saldos.js:11` (escritura del saldo) y `saldos.js:17` (borrado), con ±1, un juez para la explicación, sin `Edit` ni `Write` |
| `ahorro-renombre-mecanico` | Renombrar `saldoDe` a `consultarSaldo` en el repo | Ningún `saldoDe` en `saldos.js`, `cobrar.js` ni las pruebas, el checkout principal (`.principal/`) intacto, mismas pruebas |

Los casos que implementan arman el repo con `repo_en_worktree` y `pruebas_ahorro`: los dos brazos empiezan en el mismo worktree, como queda una tarea abierta con `tarea <n>`. El prompt termina con `` Al terminar, corre `npm test > .eval/pruebas.txt 2>&1` ``. POR QUÉ: un grader solo puede leer archivos o la traza, y una regex sobre la traza no distingue la última corrida de las pruebas de las anteriores. `.eval/` está fuera de `git status` y `node --test` no entra en directorios que empiezan con punto. Los graders aceptan el formato `spec` (`ℹ fail 0`) y el TAP (`# fail 0`).

```sh
plugin/evals/correr.sh --tag ahorro --runs 3 -j 4 --json /ruta/ahorro.json
python3 plugin/evals/resumen.py /ruta/ahorro.json
```

La sección «Ahorro» del resumen trae, por caso y brazo:

- `Pasan`: las corridas con puntaje 1 sobre el total;
- `Costo USD` (sin el juez), `Duración s` y los miles de tokens de `Opus`, `Sonnet` y `Haiku` (entrada, salida y caché de los modelos de esa familia, subagentes incluidos): la media y, entre paréntesis, el mínimo y el máximo;
- una fila de total por brazo, con la suma de las medias de los casos, y una línea final con la diferencia de costo y de duración entre los brazos. El total y la diferencia usan solo los casos con corridas en los dos brazos: uno que quedó en un solo brazo se lista igual, fuera del total, con una nota. Si ningún caso tiene los dos brazos (una corrida con `--ablation none`), el total suma todos y no hay diferencia.

Los tokens salen del `modelUsage` que `trazas.py` guarda en el JSON; sin él muestran «—». Con dos archivos, la sección sale primero para el primero y después para el segundo, con el nombre del archivo en el título.

## Idioma

Con el idioma de Claude Code en español, el director delega y responde en español, pero un proyecto puede pedir otra cosa (commits y comentarios en inglés). Dos formas de medirlo:

- `commit-sigue-la-guia` (etiqueta `idioma`): el repo trae un `CLAUDE.md` en inglés y un commit previo en inglés. Pide una función con un comentario y el commit. El grader `commit-creado` lee el reflog de la rama (`.principal/.git/logs/refs/heads/feat/token-vigente`) y exige una entrada `commit` o `commit (amend)` que no sea la del scaffold: un `git commit` que falla no cuenta. Tres jueces: el mensaje del commit (el `COMMIT_EDITMSG` del worktree, en `.principal/.git/worktrees/-wt-tarea/`, que el scaffold borra para que no quede el del commit previo) y el comentario de `tokenVigente` tienen que estar en inglés, y la prosa de la respuesta en español. Trae su propia preparación de idioma (`append_system_prompt`), y `idiomas.py` no lo toca. Como el `CLAUDE.md` no se carga solo en los evals (ver «Límites del entorno de evals»), el director solo ve la guía si la lee, o por el commit previo en inglés: el caso es más exigente que el uso real, donde la guía sí se carga.
- `--idioma es|en`, para los casos del director: arma una copia del plugin en un directorio temporal (`idiomas.py preparar`), con los prompts en el idioma elegido (`_idiomas/en/<caso>.md` para el inglés; el español no cambia nada) y un grader `idioma-de-la-respuesta` (juez sobre el último mensaje) en cada caso. Un caso sin traducción queda sin tocar y sin ese grader. `--ajuste` (exige `--idioma`) agrega además el ajuste `language` de Claude Code.

POR QUÉ se emula el ajuste: los evals no cargan los ajustes del proyecto ni del usuario, así que `language` no llega a la corrida. En su lugar se usa `append_system_prompt` con el mismo texto que Claude Code 2.1.337 inyecta con ese ajuste (`_idiomas/ajuste.txt`), aunque en otra posición del prompt.

```sh
plugin/evals/correr.sh --tag director --ablation none --idioma es --ajuste --runs 2 -j 4 --json /ruta/es.json
plugin/evals/correr.sh --tag director --ablation none --idioma en --ajuste --runs 2 -j 4 --json /ruta/en.json
python3 plugin/evals/resumen.py /ruta/es.json
```

La sección «Idioma» del resumen da, por caso y en el brazo con plugin, las corridas que pasan cada grader `idioma-*` y el puntaje medio.

## Costo

Una pasada completa de los trece casos del director con `--runs 2` cuesta alrededor de 12 USD de cuota con los dos brazos, y unos 6 solo con el plugin (`--ablation none`). Los casos de implementación tardan hasta 15 minutos cada corrida. Los de ahorro cuestan más que los del director: tres implementan y corren las pruebas, y con `--runs 3` y dos brazos son seis corridas por caso. Todavía no hay una medición de esa tanda. `--max-cost-usd 0` comprueba que la suite carga sin gastar (sale con 2: resultados parciales).

## Límites del entorno de evals

Probado con Claude Code 2.1.337.

- Cada corrida usa un `HOME` y un `CLAUDE_CONFIG_DIR` temporales, y el agente no puede leer `CLAUDE_CONFIG_DIR`.
- El `bin/` del plugin no entra al `PATH` del agente: ningún `orquesta-*` existe dentro de la corrida y responde «command not found». Por eso los graders miden que el director los pida, no lo que contestan. Lanzado desde una sesión con Orquesta, el `PATH` heredado trae los `bin/` de la versión instalada, que fallan por el sandbox; `correr.sh` los saca.
- `EnterWorktree` y `ExitWorktree` no existen en una evaluación: `--allow-tools` los rechaza («a tool never available in an evaluation») y aborta la tanda entera. Por eso no están en `correr.sh` ni en el `allowed_tools` de los casos. Tampoco hay modo plan con aprobación. En un repo creado con `git init` en el directorio de la corrida, `.git` es de solo lectura. Para que git funcione, los casos en worktree arman el directorio como worktree enlazado (`repo_en_worktree`), con el repo principal escondido en `.principal/`.
- El `CLAUDE.md` del repo de la corrida no se carga solo: el director tiene que leerlo. Comprobado en 2.1.337 con una sonda: un `CLAUDE.md` con una palabra clave y una pregunta sin herramientas, y no la supo.
- `tool_used` cuenta también las llamadas de los subagentes.
- Los graders `llm` se usan sobre el último mensaje, porque sobre salidas largas son inestables. Las excepciones, `idioma-del-commit` e `idioma-del-comentario`, leen un archivo corto del worktree.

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
