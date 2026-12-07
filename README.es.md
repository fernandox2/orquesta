[English](README.md)

# Orquesta

Método de trabajo para Claude Code, empaquetado como plugin.

- **Opus dirige.** La sesión principal clasifica el pedido, planifica y revisa.
- **Haiku lee.** El agente `Explore` ubica y explica código sin cambiar nada.
- **Sonnet implementa.** El agente `orquesta:implementer` ejecuta el plan aprobado y reporta.
- **Codex, si quieres.** En modo mixto, Codex puede implementar en lugar de Sonnet según la cuota disponible, y el método mide el ahorro y la calidad de cada uno.
- **Un worktree por cambio.** Nada se edita en el checkout principal; cada cambio nace en su propio worktree y termina en un PR.
- **Limpieza.** Lo que ya se fusionó se borra (opcional, a mano o automática).

## Por qué

El costo de una sesión depende de quién hace cada trabajo y con cuánto razonamiento. Orquesta reparte los roles y deja escrito el reparto:

| Trabajo | Agente | Modelo | Esfuerzo |
|---|---|---|---|
| Dirigir, planificar, revisar | sesión principal | Opus | high |
| Ubicar, listar, buscar | `Explore` | Haiku | low |
| Entender un área o un flujo | `Explore` | Haiku | medium |
| Comprensión sutil: lógica compleja, concurrencia, contratos | `Explore` | Sonnet | high |
| Cambio mecánico: renombres, boilerplate, ajustar pruebas | `orquesta:implementer` | Sonnet | medium |
| Implementación normal | `orquesta:implementer` | Sonnet | high |
| Implementación difícil | `orquesta:implementer` | Sonnet | max |

El costo se controla así.

- Opus solo dirige; leer y escribir lo hacen modelos más baratos.
- El esfuerzo sube solo donde hace falta. La skill `orquesta:deep` lleva el razonamiento al máximo únicamente en lo complejo o riesgoso.
- Antes de lanzar agentes en paralelo, el director mira la cuota con `orquesta quota` y deja de lanzar agentes nuevos con 5 horas al 85 % o más. Con 7 días al 80 % o más, reduce el paralelismo y usa la fila más económica que alcance.
- En modo mixto, el director elige quién implementa según la recomendación de Orquesta. Ver «Modo mixto con Codex».

## Ahorro medido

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

**Modo mixto en uso real.** Según `orquesta metrics report` del mantenedor, del 7 de noviembre al 7 de diciembre de 2026: 12 tareas cerradas (3 las implementó Codex y 9 Sonnet) y 6 comparaciones. Codex ganó 2 y perdió 4, con 0,19 veces los tokens que usó Sonnet para el mismo encargo (tokens de modelos distintos, que no cuestan lo mismo). Una implementación de Codex usó cerca del 1 % de la cuota semanal de Codex, y una revisión de Codex unos 104.000 tokens y menos del 0,1 %. La cuenta de Claude del director llegó como máximo al 58 % de su cuota semanal. Es el trabajo de una persona: muy poco para sacar conclusiones.

## Requisitos

- Claude Code 2.1.292 o más reciente.
- **macOS y Linux.** `git`, Python 3.8 o posterior y un shell POSIX.
- **Windows.** Git for Windows es obligatorio. Incluye `git` y Git Bash, que ejecuta los hooks y la barra de estado. Instala Python 3.8 o posterior, disponible como `py -3`, `python` o `python3`. Puedes usar `orquesta` desde cmd, PowerShell o Git Bash.
- Opcionales: `gh` (para detectar PR fusionados con squash, mostrar PR y CI en `orquesta tasks`, esperar con `orquesta wait-ci` y registrar el primer CI con `orquesta metrics close`), `lsof` en macOS y Linux (para saber qué worktrees están en uso antes de limpiarlos o listarlos), `docker` (para limpiar contenedores y volúmenes etiquetados) y `codex` (Codex CLI 0.174 o más reciente, con sesión iniciada, para el modo mixto).

## Instalación

```sh
claude plugin install orquesta --marketplace fernandox2/orquesta#estable
```

O, dentro de una sesión:

```
/plugin marketplace add fernandox2/orquesta#estable
/plugin install orquesta@orquesta
```

Después corre `/orquesta:configure`. Muestra lo que haría, pregunta y aplica. Un plugin no puede definir la barra de estado ni el modelo, ni reemplazar al `Explore` integrado, ni agregar comandos a la terminal: de eso se encarga `orquesta configure`, sin pisar lo que ya tengas. Abre una terminal nueva al terminar.

**Versiones.** El plugin declara `version`, y la rama `estable` avanza solo a versiones publicadas: una actualización llega cuando sale una versión, no con cada commit. Para recibirlas solas, activa la actualización automática: `/plugin`, pestaña Marketplaces, `orquesta`. Lo que trae cada versión está en `CHANGELOG.md`.

**Si lo instalaste antes de la 1.0.0**, tu marketplace sigue main y no pasa solo a `estable`. En cada cuenta, `claude plugin marketplace remove orquesta` y después el comando de instalación de arriba. Quitar el marketplace desinstala el plugin, pero no toca lo que dejó `orquesta configure` ni la memoria.

## Varias cuentas

Orquesta trabaja con varias cuentas propias de Claude Code y de Codex. Inicia sesión en cada una con el flujo oficial de su servicio.

Orquesta no lee, copia ni guarda credenciales ni tokens de sesión. Solo comprueba que exista la sesión de Codex. Al transferir una sesión, copia conversaciones o registros entre tus cuentas.

Cada cuenta se rige por sus propios términos y límites. [Anthropic Usage Policy](https://www.anthropic.com/legal/aup), [Anthropic Consumer Terms](https://www.anthropic.com/legal/consumer-terms), [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [OpenAI Terms of Use](https://openai.com/policies/terms-of-use/).

Instala el plugin y corre `/orquesta:configure` por separado en cada cuenta de Claude Code (cada `CLAUDE_CONFIG_DIR`). Orquesta encuentra `~/.claude` (`default`) y los directorios `~/.claude-<etiqueta>`, o usa las rutas de `ORQUESTA_ACCOUNTS` separadas por `:` en macOS y Linux o por `;` en Windows. Para Codex, ver «Modo mixto con Codex».

## Idioma

Fija `language` desde `/config` en Claude Code o agrega `"language": "spanish"` a `settings.json`. El ajuste cambia el idioma de las respuestas. Los commits, PR, comentarios de código y documentos siguen la guía del proyecto.

## Uso

En cualquier sesión, basta con pedir. El director clasifica el pedido, elige el modo y el esfuerzo, delega y crea el worktree cuando hay que cambiar archivos.

| Comando | Qué hace |
|---|---|
| `orquesta task <nombre> ["<pedido>"] [-a\|--account <cuenta>]` | Terminal. Abre una sesión en el worktree `<nombre>`. Sin `--account` usa la cuenta con más cuota libre. Si el worktree ya existe, retoma la conversación. |
| `orquesta handoff <nombre> [--to <cuenta>] [--dry-run]` | Terminal. Pasa la conversación de un worktree a otra de tus cuentas y la retoma con `claude --resume`. Sin `--to` elige la cuenta con más cuota libre, sin contar la de origen. Más abajo, en «Traspaso entre cuentas». |
| `orquesta tasks [--json]` | Terminal. Tablero de los worktrees enlazados del repo: rama, cambios sin commitear, commits por delante de `origin/<rama por defecto>`, PR (abierto, borrador, fusionado o cerrado), CI del PR (verde, rojo o en curso) y si hay un proceso adentro (`in use`). Una sola llamada a `gh` para todos los PR. Con `--json` imprime los mismos datos como JSON. |
| `orquesta wait-ci <pr> [--sha <sha>] [--interval <s>] [--max-minutes <m>]` | Terminal. Espera el CI de un PR y sale con 0 si quedó verde, 1 si hubo fallas y 2 si se acabó el tiempo. Es lo que usa `orquesta:task` para esperar el CI. |
| `orquesta tokens [--since 7d\|YYYY-MM-DD] [--project <texto>] [--all] [--json]` | Terminal. Tokens gastados por modelo, separando el director de los subagentes, calculados desde las conversaciones guardadas. |
| `orquesta memory status`, `orquesta memory merge <cuenta-origen> <cuenta-central> [--dry-run]`, `orquesta memory link` | Terminal. Una sola memoria por proyecto, compartida entre cuentas. Más abajo, en «Memoria compartida entre cuentas». |
| `orquesta quota` | Terminal. Muestra el uso de 5 horas y 7 días de cada cuenta de Claude (el `*` marca la actual; lo lee de lo que guarda la barra de estado) y la cuota de cada cuenta de Codex. |
| `orquesta formats` | Terminal. Revisa que los formatos internos de Claude Code y de Codex sigan siendo los que Orquesta espera. Sale con 1 si algo no calza. Más abajo, en «Modo mixto con Codex». |
| `orquesta metrics report [--since 30d] [--json]` | Terminal. Ahorro y calidad medidos por implementador, Sonnet o Codex. Más abajo, en «Modo mixto con Codex». |
| `orquesta clean [--dry-run] [--remote]` | Terminal. Corre la limpieza a mano. Con `--remote` también borra en origin las ramas con PR fusionado. |
| `/orquesta:task <pedido>` | Dentro de una sesión, corre el procedimiento completo de un cambio. El director lo usa solo. |
| `/orquesta:deep` | Sube el razonamiento al máximo por el resto del turno. El director lo usa solo en lo difícil. |
| `/orquesta:prepare` | Prepara el proyecto actual para el método. |
| `/orquesta:configure` | Configura la cuenta actual. |

## Qué pasa solo

- **Reglas.** Al abrir una sesión (y en `/clear` y al compactar), un hook entrega al director sus reglas: clasificación, tabla de delegación, esfuerzo y cuota. Si una guía o una memoria del proyecto dice otra cosa, manda ella.
- **Guardia.** Bloquea las ediciones en el checkout principal de un repo con remoto, y el director pasa a un worktree. En un repo donde se trabaja directo: `git config orquesta.direct true`.
- **Copia estable.** Al abrir una sesión se refresca, si existe, la copia que `orquesta configure` dejó en `<cuenta>/orquesta/` con los lanzadores, los comandos, las reglas y el implementador. También se refresca el `Explore` de la cuenta mientras no lo hayas modificado.
- **Barra de estado.** Muestra el modelo y el esfuerzo, el worktree y la rama, el uso del contexto, el uso de 5 horas y de 7 días con la hora de reinicio, y el PR; en modo mixto, también la cuota de Codex. Además guarda la cuota en `<cuenta>/orquesta-cuota.json`, de donde la leen `orquesta quota` y `orquesta task`, y cada 10 minutos, si cambió, una línea en el historial de las métricas.
- **Memoria compartida.** Si la cuenta tiene `<cuenta>/orquesta/memoria-central` (lo deja `orquesta memory merge`), al abrir una sesión se enlazan en segundo plano los proyectos nuevos a la memoria central.
- **Limpieza (opcional).** Está apagada por defecto. Se activa con `git config --global orquesta.cleanup true` (o con `/orquesta:configure --auto-cleanup`), y en un repo se apaga con `git config orquesta.cleanup false`; la del repo manda. Activada, corre al abrir una sesión, en segundo plano y como mucho una vez cada 10 minutos por repo. A mano (`orquesta clean`) corre siempre.

### Qué borra la limpieza

- Worktrees cuya rama tiene el PR fusionado, junto con su rama y los contenedores y volúmenes de Docker con la etiqueta `orquesta.worktree=<nombre>`.
- Ramas locales sin worktree con PR fusionado o ya contenidas en la rama por defecto.
- Worktrees de comparación (`<tarea>--codex`) cuya tarea ya no existe, incluso si tienen cambios pendientes, cuando su `codex.pid` no corresponde a un proceso vivo.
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

`orquesta handoff <nombre> [--to <cuenta>]` pasa la conversación a otra de tus cuentas:

1. Busca el worktree `<nombre>` en `.claude/worktrees/` del repo.
2. Toma como origen la cuenta con la conversación más reciente de ese worktree. El destino es la cuenta de `--to` o, si no hay, la que `orquesta quota --pick` ve con más cuota libre, sin contar la de origen y saltando las que no tienen sesión iniciada.
3. Copia al destino esa conversación, con su carpeta de subagentes y resultados de herramientas. No pisa archivos más nuevos que los del origen, y el origen queda intacto.
4. Abre `claude --resume <id>` en el worktree con la cuenta destino, con el mismo modelo y modo de permisos que `orquesta task` (`ORQUESTA_MODEL` y `ORQUESTA_PERMISSION_MODE`).

Si algún proceso sigue dentro del worktree avisa que la sesión anterior está abierta y conviene cerrarla, pero no se detiene. Con `--dry-run` indica qué archivos copiaría y qué sesión retomaría.

## Memoria compartida entre cuentas

Cada cuenta guarda la memoria de un proyecto por separado, así que lo que una sesión aprende no lo ve la otra. `orquesta memory` deja una sola memoria por proyecto, compartida entre las cuentas mediante enlaces:

- `orquesta memory status` muestra cómo está la memoria de cada cuenta respecto de la central.
- `orquesta memory merge <cuenta-origen> <cuenta-central> [--dry-run] [--project <texto>]` une la memoria de la cuenta de origen con la de la central y deja enlaces. Antes respalda lo que reemplaza en `<cuenta>/orquesta/respaldo-memoria/`, y `<cuenta>/orquesta/memoria-central` guarda cuál es la central. Con `--dry-run` solo dice qué haría.
- `orquesta memory link` enlaza a la central los proyectos que todavía no lo están.

Una vez que se unió, cada sesión nueva (solo al abrir, no en `/clear` ni al compactar) corre `orquesta memory link --quiet` en segundo plano si existe `<cuenta>/orquesta/memoria-central`; así los proyectos nuevos quedan enlazados solos.

## Modo mixto con Codex

Con `git config --global orquesta.mode mixed`, Codex puede implementar en lugar de Sonnet. Opus sigue dirigiendo, revisando e integrando, y las lecturas siguen en Haiku: una consulta trivial a Codex ya cuesta unos 26.000 tokens y varios segundos de arranque. Por defecto el modo es `claude` y nada cambia.

**Reparto.** Antes de delegar una implementación, el director corre `orquesta quota --recommend <clase>` con `mechanical`, `normal` o `hard`:

- `codex` si alguna cuenta de Codex tiene más cuota libre que la reserva (`orquesta.codexReserve`, 20 % por defecto), que queda para tu uso directo de Codex. Elige la cuenta con más cuota libre y, si empatan, la que se reinicia antes. Una ventana ya vencida cuenta como libre.
- `compare` en lugar de `codex` mientras `orquesta.compare` sea mayor que 0 (más abajo).
- `claude` si no hay Codex, no hay sesión o todas las cuentas están bajo la reserva.

| Fila de la tabla | Sonnet | Codex |
|---|---|---|
| Cambio mecánico | medium | medium |
| Implementación normal | high | high |
| Implementación difícil | max | xhigh |

El modelo es el de `orquesta.codexModel` o, si no está, el del `config.toml` de la cuenta.

**Cuentas de Codex.** `~/.codex` y cada `~/.codex-<etiqueta>` con sesión iniciada, o las rutas de `ORQUESTA_CODEX_ACCOUNTS` (o de `orquesta.codexAccounts`) separadas por `:` en macOS y Linux o por `;` en Windows. Para sumar una: `CODEX_HOME=~/.codex-2 codex login`.

**`orquesta codex`.** Corre `codex exec` en el worktree de la tarea, en segundo plano:

- con las reglas del implementador más el encargo, que recibe por stdin (`--brief -`) o de un archivo;
- con `--ignore-user-config`: sin tus servidores MCP ni tus ajustes de Codex, con el modelo y el esfuerzo que fija Orquesta;
- en un entorno aislado que solo escribe en el worktree, con red y sin pedir aprobaciones;
- con un tope de 40 minutos (`--max-minutes`).

No commitea ni hace push: el entorno no le deja escribir en `.git`, y el director integra. Como tampoco escribe fuera del worktree, el director deja instaladas las dependencias antes de lanzarlo, o usa `--setup "<comando>"`. Las correcciones retoman la misma sesión con `--continue "<qué corregir>"`.

**Selección del implementador.** Si el uso de Claude llega al 85 % en 5 horas o al 80 % en 7 días, la recomendación puede elegir Codex por debajo de la reserva si tiene cuota suficiente. El director sigue la recomendación. Si una ejecución de Codex sale con 3, termina con `Continue with: orquesta:implementer model=sonnet effort=<effort>` (medium, high o max).

Si Sonnet se detiene por un límite de uso, el director sigue con Codex. Le pasa el mismo encargo más el trabajo que ya quedó en el worktree.

Al 95 % de 5 h o 7 d en la cuenta del director, te informa cuánto se usó, cuándo se reinicia y qué opciones tienes. Puedes esperar el reinicio o ejecutar `orquesta handoff <nombre>` para continuar la conversación en otra de tus cuentas de Claude. En modo mixto, primero delega el resto del plan en Codex.

**Registros de sesión de Codex.** Al transferir una sesión entre tus cuentas de Codex, `orquesta codex` copia el registro e intenta retomarla con el mismo modelo y esfuerzo. Si no puede retomarla, empieza una sesión nueva sobre el trabajo que ya quedó en el worktree.

**Formatos internos.** Orquesta lee formatos de Claude Code y de Codex que no son una API estable. Cada fuente (lo que recibe la barra de estado, las conversaciones guardadas y los registros de sesión de Codex) se lee en uno de tres estados: *datos*, *sin datos* (no hay archivos, o la fuente dice que no hay: se muestra como siempre) y *formato desconocido* (hay archivos, pero sin las claves esperadas). Un formato desconocido nunca se convierte en 0 ni en «libre»: la barra muestra `?`; `orquesta quota`, `orquesta codex`, `orquesta tokens` y `orquesta metrics` dicen qué clave falta, y una cuenta de Codex en ese estado queda fuera del reparto. `orquesta formats` lo revisa contra las versiones instaladas, sin escribir nada, y sale con 1 si algo no calza. Córrelo después de actualizar Claude Code o Codex, o al ver un `?`.

**Métricas.** Se guardan en `~/.local/share/orquesta/` en macOS y Linux, en `%LOCALAPPDATA%\orquesta` en Windows, o en la ruta de `ORQUESTA_DATA`. Nunca salen de la máquina.

- `orquesta metrics verify -- <comando>`: el director verifica así con cualquier implementador. Devuelve el código del comando y anota si pasó al primer intento.
- `orquesta metrics close …`: al cerrar una tarea delegada anota la clase, quién implementó, las rondas de corrección y los hallazgos de la revisión. El resultado del primer CI lo saca de `gh`.
- `orquesta metrics report [--since 30d] [--json]` reúne:
  - **ahorro:** tokens de Claude por tarea (director e implementador, de las conversaciones de todas las cuentas), tokens y cuota de Codex por tarea, tokens de Sonnet evitados y el pico semanal de cuota de cada cuenta de Claude;
  - **calidad**, por implementador y clase: verificación al primer intento, rondas, hallazgos y CI al primer intento;
  - el tamaño de la muestra de cada cifra, con un aviso cuando es chica para concluir.

**Comparación pareada.** Para decidir con datos, `git config --global orquesta.compare 6`: las próximas 6 implementaciones las hacen Sonnet y Codex a la vez, con el mismo encargo. Codex trabaja en `<worktree>--codex`. El director verifica los dos con los mismos comandos, revisa los dos diffs y se queda con el mejor: `orquesta codex --adopt` trae el de Codex y guarda el de Sonnet en un respaldo. El cierre anota el ganador, borra el worktree de Codex y descuenta una comparación. El informe compara cada par: verificación, hallazgos, tokens y minutos.

## Revisión del trabajo del implementador

El director no da por bueno lo que entrega el implementador. En el paso «Verificar» de `orquesta:task`:

1. **Revisa el diff con criterios fijos:**
   - cumple el encargo, y nada más;
   - es correcto en casos borde y errores;
   - sus pruebas prueban el comportamiento pedido;
   - es simple;
   - respeta las reglas del proyecto.

   Cada hallazgo queda como bloqueante o menor.
2. **Pide una segunda opinión** a un modelo distinto del que implementó, sin pasarle sus conclusiones. Va en toda tarea que no sea chica y es obligatoria en las complejas o riesgosas.
   - Si implementó Sonnet, revisa Codex: `orquesta codex --review --brief -` corre `codex exec review` en solo lectura, contra el mismo encargo que recibió Sonnet y los mismos criterios. El pedido lleva el diff completo y la lista de archivos tocados, con la consigna de leer solo eso y juntar las lecturas en pocos comandos. Con un diff de más de 150 KB, o si `git` falla, Codex busca los cambios por su cuenta, como antes.
   - Si implementó Codex, o Codex no puede revisar (sin cuota, sin cuenta o por tiempo), revisa `Explore` con Sonnet en `high`.
3. **Verifica cada hallazgo** contra el código. Los bloqueantes vuelven al mismo implementador, y después se verifica de nuevo, hasta 3 rondas.

Las métricas cuentan las rondas, los hallazgos del director y los que trajo la segunda opinión que el director no había visto (`--reviewer-findings`). En una prueba con un bug sembrado (`restar` que sumaba, con una prueba que no lo detectaba), `--review` lo marcó como bloqueante y señaló la prueba floja. Con el diff en el pedido, la revisión del bug sembrado bajó de 115 k a 31 k tokens de entrada sobre una copia de este repo, y de 2,2 M a 1,5 M en promedio sobre un diff de 690 líneas, con los mismos hallazgos. Sobre su propio PR, la segunda opinión encontró tres hallazgos bloqueantes en las instrucciones del director que la revisión del director había dejado pasar.

## Preparar un proyecto

`/orquesta:prepare` hace, con tus respuestas y por el procedimiento de `orquesta:task` (worktree y PR):

1. Crea o completa `.worktreeinclude` con los archivos ignorados que cada worktree necesita, por ejemplo `**/.env` de desarrollo. Nunca credenciales de producción ni respaldos.
2. Agrega `.claude/worktrees/` al `.gitignore` y a las exclusiones de despliegue que existan (`.gcloudignore`, `.dockerignore`, etc.), avisando si tocarlas dispara un despliegue.
3. Agrega una sección «Orquesta» al `CLAUDE.md` del proyecto: cómo se prueba, los envoltorios de comandos pesados, si hay que preguntar antes de commitear y el script de espera del CI, si existe.

## En equipo

Para que todos los del repo reciban el plugin, corre una vez en el repo:

```sh
claude plugin marketplace add fernandox2/orquesta#estable --scope project
claude plugin install orquesta@orquesta --scope project
```

Los dos comandos escriben el `.claude/settings.json` del proyecto; se commitea. Ese archivo no instala el plugin: cada persona corre en el repo los mismos dos comandos, que no lo cambian, y luego `/orquesta:configure` en su cuenta.

**Si el repo ya lo declaraba sin `#estable`**, agrega `"ref": "estable"` al `source` de `orquesta` en `.claude/settings.json` y commitea. Cada persona corre `claude plugin marketplace remove orquesta` y después los dos comandos de arriba.

## Ajustes

| Qué | Dónde |
|---|---|
| Limpieza automática | `git config orquesta.cleanup true` o `false` (global o por repo) |
| Trabajo directo en el checkout principal, sin guardia | `git config orquesta.direct true` en el repo |
| Cuentas que ven `orquesta quota`, `orquesta task` y `orquesta memory` | `ORQUESTA_ACCOUNTS`, rutas separadas por `:` en macOS y Linux o por `;` en Windows |
| Modo de permisos de `orquesta task` | `ORQUESTA_PERMISSION_MODE`, por ejemplo `plan` o `acceptEdits`; sin definirla no se pasa ninguno |
| Modelo de `orquesta task` | `ORQUESTA_MODEL`, `opus` por defecto |
| Cuántos PR consultan `orquesta clean` y `orquesta tasks` | `ORQUESTA_PR_LIMIT`: 300 por defecto, 2000 con `--remote` en la limpieza |
| Modo mixto con Codex | `git config --global orquesta.mode mixed`; `claude` por defecto |
| Cuota de Codex que queda para tu uso directo | `orquesta.codexReserve`, 20 por defecto |
| Modelo de Codex | `orquesta.codexModel`; si no, el del `config.toml` de la cuenta |
| Cuentas de Codex | `ORQUESTA_CODEX_ACCOUNTS` u `orquesta.codexAccounts`, rutas separadas por `:` en macOS y Linux o por `;` en Windows |
| Comparaciones pareadas pendientes | `orquesta.compare`, 0 por defecto |
| Dónde se guardan las métricas | `ORQUESTA_DATA`, con `~/.local/share/orquesta` o `%LOCALAPPDATA%\orquesta` según el sistema |
| Archivo de arranque del shell en macOS y Linux | `ORQUESTA_SHELL_RC` |

## Actualizar y desinstalar

Sin la actualización automática: `claude plugin update orquesta@orquesta` en la terminal, o `/plugin` y actualizar. Al abrir la siguiente sesión se refresca la copia estable.

Para desinstalar, primero deshaz lo que hizo `orquesta configure` y después quita el plugin:

```
/orquesta:configure --remove
claude plugin uninstall orquesta
```

`--remove` saca la barra de estado y el `Explore` si son nuestros, la línea del archivo de arranque del shell (la entrada del PATH de usuario en Windows) y la carpeta `<cuenta>/orquesta/`. No toca `model` ni el esfuerzo de `settings.json` ni la config de git (para la limpieza: `git config --global --unset orquesta.cleanup`).

## Límites conocidos

- Un plugin no puede definir la barra de estado, el modelo ni el esfuerzo por defecto, y sus agentes no pueden reemplazar al `Explore` integrado. `orquesta configure` lo cubre editando `settings.json` de la cuenta y copiando `Explore` a `<cuenta>/agents/`.
- Un `CLAUDE.md` dentro de un plugin no se carga. Las reglas llegan por un hook de SessionStart, con tope de 10.000 caracteres.
- Los lanzadores de `bin/` entran al PATH del Bash de Claude, no al de tu terminal. Por eso `orquesta configure` deja una copia estable en `<cuenta>/orquesta/` y la agrega al PATH de tu shell o al PATH de usuario en Windows.
- Los agentes de un plugin ignoran `permissionMode`, `hooks`, `mcpServers` e `initialPrompt`.
- Codex trabaja en un entorno aislado que no escribe fuera del worktree: ni en `.git` ni en las cachés de paquetes. Las dependencias se instalan antes de lanzarlo.
- Probado en macOS con Claude Code 2.1.337 y Codex CLI 0.174.

## Desarrollo

```sh
python3 -m unittest discover -s test -p "test_*.py"
claude plugin validate .
claude plugin validate plugin
claude --plugin-dir ./plugin
```

Las pruebas corren en directorios temporales, con un `gh` falso y cuentas de prueba, y nunca tocan tus cuentas ni tus repos. Más detalle en [`CLAUDE.md`](CLAUDE.md).

### Evals del director

`plugin/evals/` mide las decisiones del director en trece casos sobre repos de juguete: clasificar el pedido, delegar con el modelo y el esfuerzo correctos, no tocar el checkout principal, pedir aprobación en lo riesgoso, revisar con segunda opinión, mirar la cuota y no firmar commits como coautor.

```sh
plugin/evals/correr.sh --runs 2 -j 4 --json /ruta/base.json
python3 plugin/evals/resumen.py /ruta/base.json
```

Cada caso corre con y sin el plugin, y el resumen muestra la diferencia (`Δ`). Una pasada con 2 corridas cuesta alrededor de 12 USD de cuota. Lo que el entorno de evals no permite, como `EnterWorktree` y el modo plan, se prueba a mano. Más detalle en [`plugin/evals/README.md`](plugin/evals/README.md).

## Licencia

MIT. Ver [`LICENSE`](LICENSE).
