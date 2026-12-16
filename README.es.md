[English](README.md)

# Orquesta

Dos plugins autónomos para desarrollo. **Orquesta para Claude Code** usa modelos
Claude. **Orquesta para Codex** usa modelos de Codex. Comparten el motor que
elige cómo resolver una tarea y cómo verificar el cambio.

Cada plugin asigna un director, un implementador y un modelo para las
investigaciones. Los cambios críticos, y los de lógica que no son chicos, pasan
por una revisión independiente en otra sesión, que además busca fallas de seguridad. Orquesta mide la coordinación, las verificaciones,
la revisión, los reintentos y los intentos que fallan.

## Versiones disponibles

**Orquesta 3.1.0** es la versión estable para Claude Code desde el 16 de diciembre de 2026. Incluye de la 3.1.0-rc.1 a la rc.13, recupera las reglas de delegación del director, agrega un control de verificación y busca fallas de seguridad en la revisión. El mantenedor la publicó por excepción, sin la comprobación de punta a punta. **Orquesta para Codex 0.5.0** sigue siendo una vista previa de instalación local desde el tag de la 3.0.0. [Notas de la versión](CHANGELOG.md#310--2026-12-16)

La 3.0 permite probar primero los archivos relacionados durante un reintento y localizar el job de CI que falló en el commit del PR. [Comandos y ejemplos](#diagnóstico-y-continuidad-durante-un-cambio)

## Mediciones recientes

**Comparación de punta a punta: pendiente.** Desde la 3.1, afirmar un ahorro exige el benchmark de punta a punta. Este le da el mismo pedido a Claude Code con y sin el plugin, y el costo de cada brazo suma la sesión del director a todas las ejecuciones administradas. Una versión califica solo con 24 casos reservados en cuatro estratos, sin más defectos escapados que Claude Code solo, con la aceptación a menos de 5 puntos, un costo menor en USD y ningún estrato más de un 10 % más caro. Un piloto con cuatro casos públicos pequeños, una corrida por caso, encontró que el plugin costó 2,4 veces lo que Claude Code solo. Desde que la 3.1.0-rc.6 y la rc.7 recortaron los turnos del director y mandaron los cambios chicos directo a la sesión actual, cuesta 1,14 veces, con todos los cambios aceptados en ambos brazos. En tres tareas más largas, de varios módulos, costó 2,67 veces lo que Claude Code solo, que resolvió cada una en menos de 10 pedidos, y el contexto máximo del director fue apenas entre un 4 y un 11 % menor. En el uso del mantenedor durante 5,6 días, releer el contexto acumulado fue la mitad del costo del director, y el 74 % de las tareas empezó con más de 200K tokens de contexto. El [estudio de campo](benchmark/README.md#field-study) estima, con supuestos explícitos, que el trabajo delegado costó entre un 30 y un 78 % de lo que habría costado hacerlo en la sesión del director. 41 de las 48 tareas delegadas que midió se delegaron con más de 200K tokens de contexto. [Protocolo](benchmark/README.md#end-to-end-trials) · [Piloto](benchmark/README.md#pilot-on-calibration-cases) · [Tareas largas](benchmark/README.md#pilot-310-rc8)

**Comparación de ejecuciones administradas (3.0.0).** Los dos brazos corrieron dentro del arnés de Orquesta con el tipo de tarea dado, y no se midió la sesión del director. En cinco tareas Python reservadas, Claude Code 2.1.346 ejecutó una vez cada tarea por ruta en el commit `82576c5`. El CLI directo usó Opus 5.5. Orquesta delegó la implementación a Sonnet 5.5 y la revisión independiente a Opus 5.5.

| Resultado | CLI directo | Orquesta |
|---|---:|---:|
| Cambios aceptados al primer intento | 5/5 | 5/5 |
| Defectos que escaparon a la verificación | 0 | 0 |
| Tiempo mediano por cambio aceptado | 30,7 s | 20,3 s |
| Tokens por cambio aceptado | 55.720 | 52.714 |

La mediana de tiempo bajó un **33,8 %** (intervalo pareado del 95 % del 23,97 % al 49,26 %). En tokens, el ahorro observado fue del **5,4 %**, con un intervalo del −4,19 % al +13,92 %. Ante la incertidumbre en tokens y el empate en defectos, el mantenedor autorizó una excepción de publicación para la 3.0.0. [Informe de la ejecución](https://github.com/fernandox2/orquesta/releases/download/orquesta--v3.0.0-rc.7/claude-holdout-82576c5-summary.json)

| Otra medición | Qué se observó |
|---|---|
| Revisión compacta de Claude | En 15 ensayos sobre cinco tareas Python con Sonnet como implementador en las tres rutas, se aceptaron 15/15 cambios por ruta tras ajustar el evaluador. La compacta usó 54.848 tokens por cambio, un 25,7 % menos que la completa (73.858). La ejecución directa usó 42.356. [Comparación con modelos fijos](benchmark/claude-python.md#reserved-cases) |
| Pruebas focalizadas en un reintento | En 24 ejecuciones locales con un proveedor simulado, la mediana del ciclo fallo–corrección bajó un 47,9 % en la suite Python y un 30,4 % en la de TypeScript. Al ejecutar solo las pruebas relacionadas, el diagnóstico adicional alargó el ciclo un 8,2 % y un 12,0 %, respectivamente. [Tiempos y protocolo](benchmark/fast-feedback.md) |
| Revisión incremental | En 120 revisiones reales de diez historiales de PR, el piloto detectó los seis defectos sembrados en cada proveedor. Las 20 segundas rondas del piloto requirieron revisión completa. Usó un 13,0 % más de tokens totales en Claude y un 16,3 % más en Codex que revisar siempre el PR completo. Sigue siendo [experimental](docs/experimental.md#incremental-review). [Resultados y controles posteriores](benchmark/review-rounds-results.md) |

## Requisitos

- Claude Code 2.1.293 o posterior, o Codex CLI 0.174 o posterior para su plugin autónomo.
- **macOS y Linux.** `git`, Python 3.8 o posterior y un shell POSIX.
- **Windows.** Git for Windows es obligatorio. Incluye `git` y Git Bash, que ejecuta los hooks y la barra de estado. Instala Python 3.8 o posterior, disponible como `py -3`, `python` o `python3`. Puedes usar `orquesta` desde cmd, PowerShell o Git Bash.
- Herramientas opcionales. `gh` para PR y CI, `lsof` para consultar worktrees en uso en macOS y Linux, y Docker para recursos etiquetados.

## Instalación para Claude Code

Instala Orquesta 3.1.0 desde el canal estable de Claude Code.

```sh
claude plugin install orquesta --marketplace fernandox2/orquesta#estable
```

Para instalar el canal estable desde una sesión, ejecuta estos comandos.

```
/plugin marketplace add fernandox2/orquesta#estable
/plugin install orquesta@orquesta
```

Desde la 3.1, Orquesta empieza solo midiendo. Sus hooks registran prompts, sesiones y cuota en tu máquina, sin agregar reglas ni guardia. Los skills de Orquesta le piden a Claude que no los use hasta que actives el enrutamiento o se los pidas. Cada nivel se activa cuando lo quieras.

| Nivel | Cómo se activa | Efecto |
|---|---|---|
| Medir | Activo al instalar | Registra el uso para `orquesta metrics report` y `orquesta tokens`. Sin reglas ni guardia. |
| Enrutar | `git config --global orquesta.route true` | El director clasifica cada pedido, delega la implementación a Sonnet y las lecturas a Haiku, y verifica el resultado. |
| Aislar | `git config --global orquesta.isolate auto` (recomendado), `block` (estricto) o `ask` | En el checkout principal de un repo con remoto, `auto` pasa las ediciones a un worktree solo cuando la tarea lo necesita. `block` lo hace siempre, y `ask` pide tu aprobación en cada edición. |

Sin `--global`, el nivel vale solo para ese repo. Las cuentas configuradas con `orquesta configure` antes de la 3.1 siguen enrutando y bloqueando, y la primera sesión después de actualizar lo avisa.

Para medir Orquesta contra Claude Code solo en tu propio trabajo, ejecuta `git config --global orquesta.trial true`. Cada sesión nueva de Claude se asigna al azar a enrutamiento activado o desactivado, y el plugin sigue midiendo ambas. `python3 scripts/field_study.py --trial --since <fecha de inicio>` compara el costo por prompt de las dos mitades. Para terminar la prueba, quita la clave.

`/orquesta:configure` ofrece los cambios de cuenta que un plugin no puede hacer solo: la barra de estado con la cuota, el agente `Explore`, el modelo de los subagentes, los comandos de terminal y la compactación anticipada. Muestra una vista previa y aplica solo los que elijas. Si agregaste los comandos de terminal, abre una terminal nueva.

La rama `estable` avanza cuando se promueve una versión. Para recibir sus actualizaciones, activa la actualización automática de `orquesta` en la pestaña Marketplaces de `/plugin`. [Historial de versiones](CHANGELOG.md)

**Si lo instalaste antes de la 1.0.0**, tu marketplace sigue main y no pasa solo a `estable`. En cada cuenta, `claude plugin marketplace remove orquesta` y después el comando de instalación de arriba. Quitar el marketplace desinstala el plugin, pero no toca lo que dejó `orquesta configure` ni la memoria.


## Instalación para Codex

Para instalar la vista previa 0.5.0, construye el marketplace local desde una copia del tag `orquesta--v3.0.0`. Desde un directorio nuevo, ejecuta lo siguiente.

```sh
git clone --branch orquesta--v3.0.0 --depth 1 https://github.com/fernandox2/orquesta.git
cd orquesta
python3 scripts/build_codex.py
codex plugin marketplace add ./dist/codex
codex plugin add orquesta-codex@orquesta-native
```

Reinicia Codex, revisa los hooks del plugin en el navegador de hooks y usa el
skill `orquesta-task`. Desde la terminal se puede ejecutar
`dist/codex/orquesta-codex/bin/orquesta` o el lanzador de la instalación.
En Windows usa `orquesta.cmd`. Además de los comandos del flujo, el paquete
trae `tasks`, `clean` y `wait-ci`. El plugin de Codex está disponible como
vista previa para instalación local.

## Varias cuentas

El plugin de Claude admite varias cuentas propias de Claude Code. Inicia sesión en cada una con el flujo oficial de su servicio.

Orquesta no lee, copia ni guarda credenciales ni tokens de sesión. Al transferir una sesión, copia conversaciones entre tus cuentas.

Cada cuenta se rige por sus propios términos y límites. [Anthropic Usage Policy](https://www.anthropic.com/legal/aup), [Anthropic Consumer Terms](https://www.anthropic.com/legal/consumer-terms), [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [OpenAI Terms of Use](https://openai.com/policies/terms-of-use/).

Instala el plugin y corre `/orquesta:configure` por separado en cada cuenta de Claude Code (cada `CLAUDE_CONFIG_DIR`). Orquesta encuentra `~/.claude` (`default`) y los directorios `~/.claude-<etiqueta>`, o usa las rutas de `ORQUESTA_ACCOUNTS` separadas por `:` en macOS y Linux o por `;` en Windows.

## Idioma

Fija `language` desde `/config` en Claude Code o agrega `"language": "spanish"` a `settings.json`. El ajuste cambia el idioma de las respuestas. Los commits, PR, comentarios de código y documentos siguen la guía del proyecto.

## Uso

Con el enrutamiento activo, en cualquier sesión basta con pedir. El director clasifica el pedido, elige la ruta y el esfuerzo, delega y crea el worktree cuando hay que cambiar archivos. Un cambio chico, de hasta 2 archivos y 30 líneas cambiadas y no crítico, lo hace la sesión actual directamente y lo comprueba con `orquesta verify --task <id> --risk <mechanical|logic>`, que además registra la ruta de la tarea.

| Comando | Qué hace |
|---|---|
| `orquesta task <nombre> ["<pedido>"] [-a\|--account <cuenta>\|auto]` | Terminal. Abre una sesión en el worktree `<nombre>`. Sin `--account` usa la cuenta actual. Si el worktree ya existe, retoma la conversación. |
| `orquesta handoff <nombre> [--to <cuenta>] [--dry-run]` | Terminal. Pasa la conversación de un worktree a otra de tus cuentas. Ver [Uso de varias cuentas](docs/accounts.md#handoff-between-accounts) (en inglés). |
| `orquesta tasks [--all] [--json]` | Terminal. Tablero de los worktrees enlazados del repo: rama, cambios sin commitear, commits por delante de `origin/<rama por defecto>`, PR (abierto, borrador, fusionado o cerrado), CI del PR (verde, rojo o en curso) y si hay un proceso adentro (`in use`). Consulta a `gh` por la rama de cada worktree, en paralelo. Con `--all` suma los repos donde Orquesta registró tareas, agrega la columna REPO y funciona desde cualquier carpeta. Con `--json` imprime los mismos datos como JSON, con el repo de cada entrada. |
| `orquesta wait-ci <pr> [--sha <sha>] [--interval <s>] [--max-minutes <m>]` | Terminal. Espera el CI de un PR y sale con 0 si quedó verde, 1 si hubo fallas, 2 si se acabó el tiempo y 3 si falta `gh` o no logra leer el PR tres veces seguidas, con el mensaje de `gh`. Es lo que usa `orquesta:task` para esperar el CI. |
| `orquesta tokens [--since 7d\|YYYY-MM-DD] [--project <texto>] [--all] [--sessions] [--json]` | Terminal. Tokens gastados por modelo, separando el director de los subagentes, calculados desde las conversaciones guardadas. Con `--sessions`, las sesiones del director ordenadas por costo (ver «Gasto del director»). |
| `orquesta memory status`, `orquesta memory merge <cuenta-origen> <cuenta-central> [--dry-run]`, `orquesta memory link` | Terminal. Una sola memoria por proyecto, compartida entre cuentas. Ver [Uso de varias cuentas](docs/accounts.md#shared-memory-across-accounts) (en inglés). |
| `orquesta quota` | Terminal. Muestra el uso de 5 horas y 7 días de cada cuenta de Claude (el `*` marca la actual; lo lee de lo que guarda la barra de estado). |
| `orquesta formats` | Terminal. Revisa los formatos que usa Claude Code para conversar y guardar cuota. Sale con 1 si cambian. |
| `orquesta metrics report [--since 30d] [--json]` | Terminal. Resultados de verificación, consumo por tarea y tiempo del trabajo con ruta; los demás prompts se cuentan aparte. Ver «Medir el uso del flujo de trabajo». |
| `orquesta clean [--dry-run] [--remote]` | Terminal. Corre la limpieza a mano. Con `--remote` también borra en origin las ramas con PR fusionado. |
| `orquesta impact`, `orquesta rename` | Terminal. [Experimental](docs/experimental.md#impact-and-rename). Muestra las referencias a un símbolo, y previsualiza o aplica su renombre. |
| `orquesta follow`, `orquesta resume` | Terminal. [Experimental](docs/experimental.md#follow-and-resume). Sigue un PR y recupera su siguiente decisión. |
| `/orquesta:task <pedido>` | Dentro de una sesión, corre el procedimiento completo de un cambio. El director lo usa solo. |
| `/orquesta:deep` | Sube el razonamiento al máximo por el resto del turno. El director lo usa solo en lo difícil. |
| `/orquesta:prepare` | Prepara el proyecto actual para el método. |
| `/orquesta:configure` | Ofrece la barra de estado, `Explore`, el modelo de los subagentes, los comandos de terminal y los niveles de adopción, y aplica los que elijas. |

## Qué pasa solo

- **Reglas.** Con el enrutamiento activo, al abrir una sesión (y en `/clear` y al compactar) un hook entrega al director sus reglas. Dicen quién hace cada tipo de trabajo: el director, `Explore` con Haiku o Sonnet mediante `orquesta run`. También cubren las ejecuciones en paralelo sobre archivos disjuntos, la verificación antes de dar un cambio por terminado y la cuota. Si una guía o una memoria del proyecto dice otra cosa, manda ella.
- **Guardia.** Con `orquesta.isolate block`, bloquea las ediciones en el checkout principal de un repo con remoto, y el director pasa a un worktree. Con `ask`, Claude Code te pregunta antes de cada una de esas ediciones. Con `auto`, una tarea crítica siempre necesita un worktree. Además, la primera sesión que edita el checkout principal lo conserva mientras esté activa o tenga allí cambios sin commitear; las demás usan un worktree de tarea. Está activa si tiene en el repo una tarea abierta que empezó en las últimas 12 horas, o una que terminó en los últimos 30 minutos, y los cambios sin commitear son los de archivos versionados. `orquesta route` muestra la decisión como `Isolation:` sin reservar el checkout. Con `auto`, `block` y `ask`, un cambio lanzado con `orquesta run` desde el checkout principal se ejecuta en un worktree vinculado que Orquesta crea en `.claude/worktrees/`, porque una ejecución administrada no puede responder esa pregunta. Se niega si allí hay archivos versionados con cambios sin commitear, o si allí está `.orquesta.json` sin que Git lo versione. `"isolation": "worktree"` en el `.orquesta.json` de un repo equivale a `block` para quien no haya fijado `orquesta.isolate`. En un repo donde se trabaja directo: `git config orquesta.direct true`.
- **Copia estable.** Al abrir una sesión se refresca, si existe, la copia que `orquesta configure` dejó en `<cuenta>/orquesta/` con los lanzadores, los comandos, las reglas y el implementador. También se refresca el `Explore` de la cuenta mientras no lo hayas modificado.
- **Barra de estado.** Muestra el modelo y el esfuerzo, el worktree y la rama, el uso del contexto, el uso de 5 horas y de 7 días con la hora de reinicio, y el PR. Además guarda la cuota en `<cuenta>/orquesta-cuota.json`, de donde la leen `orquesta quota` y `orquesta task`, y cada 10 minutos, si cambió, una línea en el historial de las métricas.
- **Aviso de contexto.** Con el enrutamiento activo, si al llegar un prompt la última petición de la conversación cargó al menos `orquesta.contextBudget` tokens de contexto (150.000 por defecto), se le recuerda al director delegar las lecturas amplias y las implementaciones de varios archivos, y sugerir `/clear` o una tarea nueva solo si el prompt empieza algo distinto. Por encima de la mitad de la ventana de autocompactación de la cuenta (`CLAUDE_CODE_AUTO_COMPACT_WINDOW`; si no, el `autoCompactWindow` del modelo de la sesión en `modelSettings`; si no, el `autoCompactWindow` de nivel superior de `settings.json`; si no, 400.000, o sea 200.000 por defecto), además se avisa de que la autocompactación interrumpiría el trabajo nuevo y se le pide sugerir `/clear` al final del turno cuando el prompt empieza un trabajo distinto, o `/compact` con foco en lo que continúa cuando el trabajo nuevo se apoya en la conversación. La clave se fija con `git config`, global o por repo; con `0` se apaga.
- **Resúmenes de compactación.** Con el enrutamiento activo, un hook `PreCompact` pide que todo resumen, manual o automático, conserve el estado de trabajo: worktree y rama, pull requests, resultados de verificación y revisión, hallazgos bloqueantes sin corregir, comandos en segundo plano y preguntas sin responder. Nunca bloquea ni inicia una compactación.
- **Control de verificación.** Con el enrutamiento activo, el hook `Stop` bloquea una vez cuando un turno cambió archivos sin un `orquesta verify` aprobado. Claude entonces verifica el cambio o explica en su respuesta por qué esos cambios no son de esta sesión. Una segunda detención en el mismo turno cierra la tarea como siempre.
- **Memoria compartida.** Si la cuenta tiene `<cuenta>/orquesta/memoria-central` (lo deja `orquesta memory merge`), al abrir una sesión se enlazan en segundo plano los proyectos nuevos a la memoria central.
- **Limpieza (opcional).** Está apagada por defecto. Se activa con `git config --global orquesta.cleanup true` (o con `/orquesta:configure --auto-cleanup`), y en un repo se apaga con `git config orquesta.cleanup false`; la del repo manda. Activada, corre al abrir una sesión, en segundo plano y como mucho una vez cada 10 minutos por repo. A mano (`orquesta clean`) corre siempre.

### Qué borra la limpieza

- Worktrees cuya rama tiene el PR fusionado, junto con su rama y los contenedores y volúmenes de Docker con la etiqueta `orquesta.worktree=<nombre>`.
- Ramas locales sin worktree con PR fusionado o ya contenidas en la rama por defecto.
- Con `--remote`, a mano, las ramas de origin con PR fusionado y sin PR abierto.
- Adelanta (solo `--ff-only`) el checkout principal si está en la rama por defecto. Si ahí corre un servidor de desarrollo, va a recargar con el código nuevo.

### Qué conserva en worktrees ordinarios

- Un worktree con cambios sin commitear, con algún proceso adentro, desligado o bloqueado (salvo el bloqueo de una sesión de Claude que ya terminó).
- Trabajo sin fusionar y worktrees con PR abierto.
- Las ramas `main`, `master`, `develop` y `staging`, y la rama por defecto del repo.
- Ramas ordinarias cuyo merge queda por confirmar. Sin `gh` considera ramas ya contenidas cuyo remoto desapareció. En Linux, si falta `lsof`, consulta `/proc`.
- Nada en origin sin `--remote`.

Para ver qué haría sin borrar, corre `orquesta clean --dry-run`.

## Traspaso entre cuentas

`orquesta handoff` continúa la conversación de un worktree en otra de tus cuentas. Ver [Uso de varias cuentas](docs/accounts.md#handoff-between-accounts) (en inglés).

## Memoria compartida entre cuentas

`orquesta memory` comparte una sola memoria por proyecto entre tus cuentas. Ver [Uso de varias cuentas](docs/accounts.md#shared-memory-across-accounts) (en inglés).

## Decisión y verificación

Prepara el repositorio con `orquesta prepare`. Detecta checks para Go, Rust, Gradle, Maven, Python, scripts de `package.json`, .NET, Deno, Ruby, PHP y Make, y enlaza [el esquema de la política](schema/orquesta.schema.json) para que los editores validen el archivo. Revisa `.orquesta.json` contra el
CI del proyecto y versiona el archivo. Si el repositorio no debe recibir ese
archivo, `orquesta prepare --local` guarda la política en su directorio Git,
compartida por todos sus worktrees. Orquesta lee la política del commit base,
después la del árbol de trabajo y por último la local, y `route --explain` y
`verify` indican cuál usaron. Declara los comandos de la política como
listas de argumentos y acota sus rutas por componente. El código requiere un
control aplicable. Los cambios críticos siempre requieren una revisión
independiente y los mecánicos nunca. Un cambio de lógica la requiere cuando,
contra la base, toca más de 2 archivos o más de 30 líneas entre agregadas y
quitadas, con los archivos nuevos incluidos; un archivo binario o un submódulo
siempre cuentan como por encima del límite. El límite se cambia con
`"review_threshold": {"files": 2, "lines": 30}`; con 0 y 0 se revisa todo cambio
de lógica. Una revisión que ya existe se registra igual y puede bloquear, y
después de que una revisión de una tarea tenga hallazgos bloqueantes, esa tarea
necesita una revisión independiente aprobada sea cual sea su tamaño. Lo mismo
vale para cualquier verificación posterior de lógica o crítica en el mismo
worktree o checkout, de cualquier tarea, hasta que ahí se apruebe una revisión.
En las
rutas sensibles a rendimiento, mide la misma operación antes y después con el
umbral de la política.

| Comando | Uso |
|---|---|
| `orquesta route --kind mechanical --explain` | Muestra ruta, modelo, esfuerzo, cuota y tamaño de la muestra. `--json` permite automatizar. |
| `orquesta run --kind logic --brief -` | Recibe el encargo por stdin, implementa, ejecuta controles y pide una revisión cuando corresponde. Su recibo resume los archivos cambiados. Desde un checkout principal protegido, crea el worktree de la tarea. |
| `orquesta review --brief -` | Ejecuta los controles del cambio y lo revisa con su encargo original. Se detiene si un control falla. |
| `orquesta verify --base <sha>` | Ejecuta los controles y valida la revisión para el contenido del cambio. |
| `orquesta metrics report --json` | Exporta tokens, tiempo, resultados e intentos. |
| `orquesta benchmark <pares.json>` | Compara corridas directas y de Orquesta hechas con la misma herramienta y el mismo encargo. |

| Rol | Claude Code | Codex |
|---|---|---|
| Dirección y revisión independiente | Opus | Astra |
| Implementación | Sonnet | Sol |
| Investigación | Haiku | Luna para texto, Terra con `--visual` |

`orquesta task <nombre>` abre la sesión del director de Claude. Desde el
paquete Codex, `orquesta start` abre el director Astra en el directorio
actual. En una sesión existente, el modelo del director se elige en la
aplicación. Claude resuelve los alias nativos y Codex selecciona la versión
más alta de cada familia en el catálogo del CLI. Las etapas usan esfuerzo
bajo para lecturas y cambios mecánicos, medio para implementar lógica y
alto para cambios críticos y revisión independiente.

El skill delega cuando la etapa requiere otro modelo. Para fijar un modelo
en una tarea gestionada usa `--model` o la clave Git correspondiente
`orquesta.claudeModel` u `orquesta.codexModel`. Selecciona
`--profile time` o `--profile tokens` para priorizar tiempo o tokens.
El perfil equilibrado usa un margen de tiempo inicial del 10 %. Con cuota
reciente y suficiente se pueden reservar hasta dos plazas por perfil de cuenta. Las ventanas de una muestra reciente son los límites vigentes de la cuenta, así que una cuenta que solo informa la de 7 días también recibe dos plazas.
Con cuota desconocida se reserva una. Desde el 95 % se pausan los lanzamientos. Si no queda ninguna libre, el error nombra la tarea y el worktree que ocupan cada plaza y la hora límite de su reserva.

Claude revisa un cambio de lógica en modo compacto cuando sus controles
pasan: una sola petición sin herramientas lleva el encargo, los controles, el
parche y la guía que Claude Code no carga por su cuenta, que es el `AGENTS.md`
de la raíz y la guía de los directorios cambiados. Un archivo binario, un
enlace simbólico o un submódulo, o un parche o una guía de más de 16 KB llevan a la revisión completa, que lee los archivos por su cuenta. Un control obligatorio fallido o pendiente detiene la revisión. Si el revisor compacto pide más contexto, se inicia una revisión completa con el presupuesto restante. Los cambios críticos y las revisiones ordinarias de Codex usan la revisión completa, y
`--variant full` la solicita. `run`, `review` y `verify` reutilizan un
control que pasó en la última hora con la misma base, contenido y política,
y un reintento recibe el final de la salida de cada control fallido.

Ejemplo para un proyecto Node con un benchmark de latencia:

```json
{
  "version": 1,
  "checks": [
    {"id": "unit", "paths": ["src/**", "test/**"], "command": ["npm", "test"], "timeout": 120}
  ],
  "critical_paths": ["src/billing/**"],
  "mechanical_paths": [],
  "performance_paths": ["src/billing/pricing.ts"],
  "benchmarks": [
    {"id": "pricing", "paths": ["src/billing/pricing.ts"],
     "command": ["node", "test/benchmark-pricing.mjs"], "max_ratio": 1.05}
  ]
}
```

El benchmark imprime un número positivo, con valores menores para mejores
resultados. Al actualizar la política, los controles vigentes provienen de la
revisión base. Los cambios de política entran en vigor al integrarlos.

Exporta evidencia con `orquesta review --base <sha> --output <evidencia> --brief -`.
Si `run --json` ya aceptó el cambio, exporta su evidencia con
`jq -e '.verification.review' run.json > "$RECEIPT"`. Guarda ambos archivos fuera del checkout.
En CI usa un checkout limpio y
`orquesta verify --ci --base <sha> --review-receipt <evidencia> --json` con el
mismo plugin, que ignora la política local y la caché de controles. Entrega la evidencia fuera del checkout desde un proceso de
revisión en el que confíe el equipo. Un CI requerido hace vinculante el veredicto
para integrar. `orquesta wait-ci --require <check>` espera un resultado exitoso
del control indicado.

## Diagnóstico y continuidad durante un cambio

- `run --fast-feedback --retries 1 --brief -` puede devolverle al implementador una prueba fallida antes de correr la suite completa. Agrega `"fast_feedback": "vitest"`, `"pytest"` o `"unittest"` al control correspondiente en la política base. Si el comando no se reconoce, se usa el control del proyecto. Los controles obligatorios deben pasar antes de iniciar la revisión. La [medición de reintentos](benchmark/fast-feedback.md) incluye el coste del intento que pasa.
- La medición TypeScript usó `npm test` con un script que ejecuta `vitest run`. Con npm 7 o superior, Orquesta usa el mismo script para probar los archivos `.test` y `.spec` cuyo nombre coincide con el módulo editado. También admite controles que invoquen directamente `vitest run` o `pnpm exec vitest run`. Los scripts iniciados con `pnpm test`, `yarn test` o versiones anteriores de npm ejecutan la suite completa para conservar el entorno del gestor.
- `wait-ci 42 --require unit --diagnose` localiza el job de Actions que falló en el commit observado. Si GitHub lo proporciona, muestra el paso o prueba que falló y un enlace al log.

Las referencias y renombres de símbolos, la revisión incremental y el seguimiento de PR con `follow` y `resume` son [funciones experimentales](docs/experimental.md) (en inglés) que hay que activar.

## Medir el uso del flujo de trabajo

El campo JSON `blocked_reviews` cuenta las revisiones detenidas antes de llamar al modelo, agrupadas por lenguaje y causa.
El informe contabiliza los tokens por cambio aceptado, incluidos los intentos
fallidos del grupo. Cuando existe evidencia disponible, muestra el costo API
estimado, el importe facturado y la variación observada por ventana de cuota.
Una ventana de cuota puede incluir uso concurrente. El
[protocolo de evaluación](benchmark/README.md) compara el mismo encargo con
cada herramienta directa y con su plugin.
La sección `reviews` agrupa los intentos de revisión por modo (compacta,
completa y completa tras una compacta insuficiente) con sus tokens y motivos.
Cada intento de revisión en `tasks` incluye `blocking`, su cantidad de hallazgos
bloqueantes. Es null si no hubo un veredicto interpretable.
La [medición de la revisión](benchmark/README.md#review-check) comprueba si esos hallazgos aciertan en cambios cuya corrección se conoce. En la [medición de la rc.10](benchmark/README.md#claude-310-rc10-measurement), la revisión por defecto y la completa bloquearon cada una los 8 defectos sembrados que los tests dejaban pasar, con un hallazgo en el archivo del bug. Las dos aprobaron las 5 soluciones correctas una vez que estas tuvieron sus tests de regresión.

El hook abre una tarea por cada prompt. Los totales de `workflow` cuentan solo
las tareas con ruta; las demás van a la sección `prompts` como respuestas,
cambios sin ruta (el prompt modificó un archivo o hizo un commit en el repo),
prompts interrumpidos o abiertos. Las observaciones de cuota dicen de qué
cuenta son. Desde 3.0.0-rc.6 el JSON del informe tiene `version` 2.

## Gasto del director

La conversación del director suele ser el mayor gasto, porque cada petición
vuelve a leer todo su contexto. `orquesta tokens --sessions` lista las
sesiones del director desde las conversaciones guardadas, de la más cara a la
más barata. Cada fila trae la fecha de inicio, la cuenta y el proyecto, el
costo equivalente a API que Claude Code guardó para la sesión (incluye los
subagentes), las peticiones del director, el contexto mediano y el inicial por
petición, las compactaciones y las líneas agregadas y quitadas. Una sesión
muestra el costo como `unknown` hasta que termina y Claude Code guarda su
total. El texto muestra las 10 sesiones más caras y `--json`, todas. Con
`--all`, una conversación traspasada entre cuentas aparece una sola vez.

Para bajarlo:

- El contexto inicial es la carga fija de cada petición: el prompt de sistema,
  las herramientas, las skills y los conectores. Apaga con `/mcp`, en cada
  proyecto, los conectores que ese proyecto no usa.
- Delega las investigaciones largas y los cambios de varios archivos antes de
  que el contexto crezca. El aviso de contexto de «Qué pasa solo» se lo
  recuerda al director.
- `orquesta configure --subagent-model` fija `CLAUDE_CODE_SUBAGENT_MODEL=sonnet` en el
  `settings.json` de la cuenta si ningún ajuste ni variable de entorno lo
  define. Los subagentes sin modelo, incluidos los de Workflow y los de
  equipos, usan entonces Sonnet en vez del modelo del director. Los agentes y
  las llamadas que eligen modelo, como `Explore`, lo conservan. Con `inherit`
  se mantiene el modelo del director.
- `orquesta configure --compact-window N` escribe `"autoCompactWindow": N`, de al
  menos 100000, en el `settings.json` de la cuenta, y la compactación ocurre cerca
  del 92 % de N. Las compactaciones pasan a ser más frecuentes y pierden detalle.
  `--compact-window off` quita la clave, y `--remove` la quita solo si la puso
  configure. La ventana que `/autocompact` guardó para un modelo en
  `modelSettings` manda para ese modelo, y configure nombra esos modelos.
  `CLAUDE_CODE_AUTO_COMPACT_WINDOW` manda sobre las dos.

## En equipo

Para que todos los del repo reciban el plugin, corre una vez en el repo:

```sh
claude plugin marketplace add fernandox2/orquesta#estable --scope project
claude plugin install orquesta@orquesta --scope project
```

Los dos comandos escriben el `.claude/settings.json` del proyecto; se commitea. Ese archivo no instala el plugin: cada persona corre en el repo los mismos dos comandos, que no lo cambian, y luego `/orquesta:configure` en su cuenta. Cada persona elige sus niveles. Para exigir worktrees a todos, agrega `"isolation": "worktree"` al `.orquesta.json` del repo.

**Si el repo ya lo declaraba sin `#estable`**, agrega `"ref": "estable"` al `source` de `orquesta` en `.claude/settings.json` y commitea. Cada persona corre `claude plugin marketplace remove orquesta` y después los dos comandos de arriba.

## Ajustes

| Qué | Dónde |
|---|---|
| Limpieza automática | `git config orquesta.cleanup true` o `false` (global o por repo) |
| Enrutamiento | `git config orquesta.route true` o `false` (global o por repo) |
| Guardia de worktrees | `git config orquesta.isolate auto`, `block`, `ask` u `off` (global o por repo), o `"isolation": "worktree"` en `.orquesta.json` |
| Trabajo directo en el checkout principal, sin guardia | `git config orquesta.direct true` en el repo |
| Cuentas que ven `orquesta quota`, `orquesta task` y `orquesta memory` | `ORQUESTA_ACCOUNTS`, rutas separadas por `:` en macOS y Linux o por `;` en Windows |
| Modo de permisos de `orquesta task` | `ORQUESTA_PERMISSION_MODE`, por ejemplo `plan` o `acceptEdits`; sin definirla no se pasa ninguno |
| Modelo de `orquesta task` | `ORQUESTA_MODEL`, con el alias `opus` de Claude por defecto |
| Cuántos PR consulta `orquesta clean`, y `orquesta tasks` por rama | `ORQUESTA_PR_LIMIT`: 300 por defecto, 2000 con `--remote` en la limpieza |
| Modelos habilitados | `orquesta.claudeModels` u `orquesta.codexModels` con nombres separados por espacios |
| Comandos y opciones experimentales | `git config orquesta.experimental true` (global o por repo), o `ORQUESTA_EXPERIMENTAL=1`. Ver [funciones experimentales](docs/experimental.md). |
| Cuenta de `orquesta task` sin `--account` | La actual. `git config orquesta.accountPick auto` (global o por repo) elige la de más cuota libre. |
| Umbral del aviso de contexto | `git config orquesta.contextBudget <tokens>` (global o por repo): 150000 por defecto, `0` lo apaga |
| Ventana de compactación automática | `orquesta configure --compact-window <tokens>` u `off`, por cuenta |
| Modelo de los subagentes que no eligen uno | `CLAUDE_CODE_SUBAGENT_MODEL` en el `env` del `settings.json` de la cuenta: `sonnet` con `orquesta configure --subagent-model`, `inherit` para el del director |
| Dónde se guardan las métricas | `ORQUESTA_DATA`, con `~/.local/share/orquesta` o `%LOCALAPPDATA%\orquesta` según el sistema |
| Archivo de arranque del shell en macOS y Linux | `ORQUESTA_SHELL_RC` |


## Actualizar y desinstalar

**Al actualizar a la 3.1.** Las cuentas donde `orquesta configure` instaló la copia estable siguen enrutando y con la guardia. Las demás solo miden hasta que actives los niveles. La primera sesión después de actualizar avisa qué nivel aplica. `orquesta task` ahora usa la cuenta actual; pasa `--account auto` o fija `orquesta.accountPick` para la elección anterior. Las funciones experimentales hay que [activarlas](docs/experimental.md).

En la primera sesión con Claude tras actualizar desde 2.x, Orquesta informa
del retiro de `orquesta.mode=mixed` u `orquesta.modo=mixto` si estaban
configurados. Los datos anteriores siguen disponibles mediante
`orquesta metrics report --legacy`. Conserva los worktrees antiguos con
cambios pendientes. El modelo y esfuerzo configurados en tu cuenta de Claude
se mantienen al actualizar.

Sin la actualización automática: `claude plugin update orquesta@orquesta` en la terminal, o `/plugin` y actualizar. Al abrir la siguiente sesión se refresca la copia estable.

Para desinstalar, primero deshaz lo que hizo `orquesta configure` y después quita el plugin:

```
/orquesta:configure --remove
claude plugin uninstall orquesta
```

`--remove` saca la barra de estado y el `Explore` si son nuestros, `CLAUDE_CODE_SUBAGENT_MODEL` si lo puso Orquesta y no cambió, la línea del archivo de arranque del shell (la entrada del PATH de usuario en Windows) y la carpeta `<cuenta>/orquesta/`. No toca `model` ni el esfuerzo de `settings.json` ni la config de git (para la limpieza: `git config --global --unset orquesta.cleanup`).

## Estabilidad

Desde la 3.1.0, la interfaz pública de Orquesta es:

- los comandos `orquesta`, con sus opciones y códigos de salida;
- la salida JSON que lleva un campo `version`;
- el formato de `.orquesta.json` que describe [su esquema](schema/orquesta.schema.json);
- los ajustes de Git `orquesta.*` y las variables de entorno `ORQUESTA_*`;
- los comandos de barra del plugin.

Los [comandos y opciones experimentales](docs/experimental.md) quedan fuera de esa interfaz y pueden cambiar o desaparecer en cualquier versión.

Una versión minor puede ampliar esa interfaz, pero no quita ni cambia lo que existe. Lo que se depreca sigue funcionando, con un aviso, durante al menos una versión minor, y se quita como pronto en la mayor siguiente. Sale como mucho una versión estable cada dos semanas; los arreglos de seguridad y de pérdida de datos pueden salir antes. Ver también la [política de seguridad](SECURITY.md) y [cómo contribuir](CONTRIBUTING.md).

## Desarrollo

```sh
python3 -m unittest discover -s test -p "test_*.py"
bash test/evals.test.sh
claude plugin validate .
claude plugin validate plugin
python3 scripts/build_codex.py
```

Más detalles en la [guía del repositorio](CLAUDE.md) y las
[evaluaciones históricas de Claude](plugin/evals/README.md).

## Mediciones históricas de Orquesta 2.x

Dos fuentes, las dos chicas. Tómalas como una primera señal, no como un benchmark.

**Evals del director.** Cuatro tareas chicas en un repo de ejemplo: corregir un bug que detecta una prueba, agregar una función con pruebas, responder una pregunta que cruza varios archivos y renombrar una función en tres archivos. Cada una corrió 3 veces con y sin el plugin, con Opus como director. Los graders comprueban que el trabajo quede hecho.

| | 1.0.0 | 2.0 |
|---|---|---|
| Corridas que pasan todos los graders, con el plugin | 11 de 12 | 12 de 12 |
| Corridas que pasan todos los graders, sin el plugin | 11 de 12 | 12 de 12 |
| Costo con el plugin, frente a sin él | +31 % | +31 % |
| Duración con el plugin, frente a sin él | +54 % | +52 % |

- En tareas tan chicas, Orquesta no ahorra. Las reglas, las skills y los agentes suman unos 1.500 tokens de contexto, y el director sigue la tabla de delegación: en la 2.0 le pasa a Sonnet incluso el renombre en tres archivos, y eso cuesta más que hacerlo directamente.
- En trabajos más grandes, delegar ahorra Opus. En el caso del director que agrega JSDoc a 11 archivos, las corridas de la 2.0 que delegaron en Sonnet costaron en total lo mismo que las corridas en que el director escribió los comentarios él mismo, con un 28 % menos de gasto en Opus a precios de la API (10 y 6 corridas).
- El ahorro para el que está pensado Orquesta viene de las implementaciones normales y difíciles que se le pasan a Sonnet o a Codex, y de leer con Haiku. Esas tareas son demasiado largas y variables para el presupuesto de estas evals, y Codex no corre en ellas.
- Con 3 corridas por caso, una corrida de diferencia es ruido.

**Idioma.** Los 13 casos del director corrieron 2 veces cada uno, y un modelo juzgó el idioma de la respuesta final. Las evals no pueden fijar el ajuste `language` de Claude Code, así que el runner agrega el mismo texto al prompt del sistema.

| Pedido | 1.0.0 | 2.0 |
|---|---|---|
| En español | 25 de 26 | 26 de 26 |
| En español, con `language` en español | — | 26 de 26 |
| En inglés | 11 de 13 (1 corrida cada uno) | 25 de 26 |

Las dos últimas filas de la 2.0 corrieron sobre la versión candidata, antes de que las reglas sumaran dos líneas sobre los cambios chicos y los worktrees. Con `language` en español y una guía del proyecto que pide inglés, el commit y el comentario del código salieron en inglés y la respuesta en español en todas las corridas, en las dos versiones, con y sin el plugin.

**Comparaciones del flujo retirado de 2.x.** Según `orquesta metrics report` del mantenedor, del 7 de noviembre al 7 de diciembre de 2026: 12 tareas cerradas (3 las implementó Codex y 9 Sonnet) y 6 comparaciones. Codex ganó 2 y perdió 4, con 0,19 veces los tokens que usó Sonnet para el mismo encargo (tokens de modelos distintos, que no cuestan lo mismo). Una implementación de Codex usó cerca del 1 % de la cuota semanal de Codex, y una revisión de Codex unos 104.000 tokens y menos del 0,1 %. La cuenta de Claude del director llegó como máximo al 58 % de su cuota semanal. Es el trabajo de una persona: muy poco para sacar conclusiones.

## Licencia

MIT. Ver [`LICENSE`](LICENSE).
