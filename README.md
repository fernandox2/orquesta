# Orquesta

Método de trabajo para Claude Code, empaquetado como plugin.

- **Opus dirige.** La sesión principal clasifica el pedido, planifica y revisa.
- **Haiku lee.** El agente `Explore` ubica y explica código sin cambiar nada.
- **Sonnet implementa.** El agente `orquesta:implementador` ejecuta el plan aprobado y reporta.
- **Codex, si quieres.** En modo mixto, Codex implementa en lugar de Sonnet cuando le sobra cuota, y el método mide el ahorro y la calidad de cada uno.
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
| Cambio mecánico: renombres, boilerplate, ajustar pruebas | `orquesta:implementador` | Sonnet | medium |
| Implementación normal | `orquesta:implementador` | Sonnet | high |
| Implementación difícil | `orquesta:implementador` | Sonnet | max |

El costo se controla de tres maneras:

- Opus solo dirige; leer y escribir lo hacen modelos más baratos.
- El esfuerzo sube solo donde hace falta. La skill `orquesta:a-fondo` lleva el razonamiento al máximo únicamente en lo complejo o riesgoso.
- Antes de lanzar agentes en paralelo, el director mira la cuota con `orquesta-cuota` y frena con 5 horas al 85 % o más, o con 7 días al 80 % o más.
- En modo mixto, la implementación usa la cuota de Codex mientras le sobre (más abajo, en «Modo mixto con Codex»).

## Requisitos

- Claude Code 2.1.292 o más reciente.
- `git`, `python3` y `bash`.
- Opcionales: `gh` (la limpieza detecta PR fusionados con squash; `tareas` y `espera_ci` lo usan para los PR y el CI, y las métricas para el primer CI de cada PR), `lsof` (sin él la limpieza no borra ningún worktree y `tareas` no sabe qué worktrees están en uso), `docker` (limpia contenedores y volúmenes etiquetados), `zsh` (para los comandos de terminal: `tarea`, `tareas`, `cuota`, `formatos`, `limpiar`, `gasto`, `memoria`, `metricas` y `espera_ci`) y `codex` (Codex CLI 0.174 o más reciente, con sesión iniciada, para el modo mixto).

## Instalación

```sh
claude plugin install orquesta --marketplace fernandox2/orquesta#estable
```

O, dentro de una sesión:

```
/plugin marketplace add fernandox2/orquesta#estable
/plugin install orquesta@orquesta
```

Después corre `/orquesta:configurar`. Muestra lo que haría, pregunta y aplica. Un plugin no puede definir la barra de estado ni el modelo, ni reemplazar al `Explore` integrado, ni agregar comandos a la terminal: de eso se encarga `configurar`, sin pisar lo que ya tengas. Abre una terminal nueva al terminar.

**Varias cuentas.** Cada cuenta (cada `CLAUDE_CONFIG_DIR`) instala el plugin y corre `/orquesta:configurar` por separado. Las cuentas son `~/.claude` (la `cuenta1`) y los directorios `~/.claude-<etiqueta>`, o las rutas de `ORQUESTA_CUENTAS` separadas por `:`.

**Versiones.** El plugin declara `version`, y la rama `estable` avanza solo a versiones publicadas: una actualización llega cuando sale una versión, no con cada commit. Para recibirlas solas, activa la actualización automática: `/plugin`, pestaña Marketplaces, `orquesta`. Lo que trae cada versión está en `CHANGELOG.md`.

**Si lo instalaste antes de la 1.0.0**, tu marketplace sigue main y no pasa solo a `estable`. En cada cuenta, `claude plugin marketplace remove orquesta` y después el comando de instalación de arriba. Quitar el marketplace desinstala el plugin, pero no toca lo que dejó `configurar` ni la memoria.

## Uso

En cualquier sesión, basta con pedir. El director clasifica el pedido, elige el modo y el esfuerzo, delega y crea el worktree cuando hay que cambiar archivos.

| Comando | Qué hace |
|---|---|
| `tarea [-c <cuenta>] <nombre> ["<pedido>"]` | Terminal. Abre una sesión en el worktree `<nombre>`. Sin `-c` usa la cuenta con más cuota libre; con `-c` la de esa etiqueta. Si el worktree ya existe, retoma la conversación. |
| `tarea --traspasar <nombre> [-c <cuenta>]` | Terminal. Pasa la conversación de un worktree a otra cuenta, por ejemplo cuando a la actual se le acabó la cuota, y la retoma ahí con `claude --resume`. Sin `-c` elige la cuenta con más cuota libre, sin contar la de origen. Más abajo, en «Traspaso entre cuentas». |
| `tareas` | Terminal. Tablero de los worktrees enlazados del repo: rama, cambios sin commitear, commits por delante de `origin/<rama por defecto>`, PR (abierto, borrador, fusionado o cerrado), CI del PR (verde, rojo o en curso) y si hay un proceso adentro (`en uso`). Una sola llamada a `gh` para todos los PR; sin `gh` esas columnas muestran `—`. Con `--json` imprime los mismos datos como JSON. |
| `espera_ci <pr> [--sha <sha>] [--intervalo s] [--max-min m]` | Terminal. Espera el CI de un PR y sale con 0 si quedó verde, 1 si hubo fallas y 2 si se acabó el tiempo. Es lo que usa `orquesta:tarea` para esperar el CI. |
| `gasto [--desde 7d\|AAAA-MM-DD] [--proyecto <texto>] [--todas] [--json]` | Terminal. Tokens gastados por modelo, separando el director de los subagentes, calculados desde las conversaciones guardadas. |
| `memoria estado`, `memoria unir <cuenta-origen> <cuenta-central> [--simulacro]`, `memoria enlazar` | Terminal. Una sola memoria por proyecto, compartida entre cuentas. Más abajo, en «Memoria compartida entre cuentas». |
| `cuota` | Terminal. Muestra el uso de 5 horas y 7 días de cada cuenta de Claude (el `*` marca la actual; lo lee de lo que guarda la barra de estado) y la cuota de cada cuenta de Codex. |
| `formatos` | Terminal. Revisa que los formatos internos de Claude Code y de Codex sigan siendo los que Orquesta espera. Sale con 1 si algo no calza. Más abajo, en «Modo mixto con Codex». |
| `metricas informe [--desde 30d] [--json]` | Terminal. Ahorro y calidad medidos por implementador, Sonnet o Codex. Más abajo, en «Modo mixto con Codex». |
| `limpiar [--simulacro] [--remotas]` | Terminal. Corre la limpieza a mano. Con `--remotas` también borra en origin las ramas con PR fusionado. |
| `/orquesta:tarea <pedido>` | Dentro de una sesión, corre el procedimiento completo de un cambio. El director lo usa solo. |
| `/orquesta:a-fondo` | Sube el razonamiento al máximo por el resto del turno. El director lo usa solo en lo difícil. |
| `/orquesta:preparar` | Prepara el proyecto actual para el método. |
| `/orquesta:configurar` | Configura la cuenta actual. |

## Qué pasa solo

- **Reglas.** Al abrir una sesión (y en `/clear` y al compactar), un hook entrega al director sus reglas: clasificación, tabla de delegación, esfuerzo y cuota. Si una guía o una memoria del proyecto dice otra cosa, manda ella.
- **Guardia.** Bloquea las ediciones en el checkout principal de un repo con remoto, y el director pasa a un worktree. En un repo donde se trabaja directo: `git config orquesta.directo true`.
- **Copia estable.** Al abrir una sesión se refresca, si existe, la copia que `configurar` dejó en `<cuenta>/orquesta/` (barra, cuota, limpieza, el tablero, el traspaso, el gasto, la memoria, las métricas, la espera del CI, el chequeo de formatos, las bibliotecas que usan y las funciones de zsh), y el `Explore` de la cuenta mientras no lo hayas modificado.
- **Barra de estado.** Muestra el modelo y el esfuerzo, el worktree y la rama, el uso del contexto, el uso de 5 horas y de 7 días con la hora de reinicio, y el PR; en modo mixto, también la cuota de Codex. Además guarda la cuota en `<cuenta>/orquesta-cuota.json`, de donde la leen `cuota` y `tarea`, y cada 10 minutos, si cambió, una línea en el historial de las métricas.
- **Memoria compartida.** Si la cuenta tiene `<cuenta>/orquesta/memoria-central` (lo deja `memoria unir`), al abrir una sesión se enlazan en segundo plano los proyectos nuevos a la memoria central.
- **Limpieza (opcional).** Está apagada por defecto. Se activa con `git config --global orquesta.limpieza true` (o con `/orquesta:configurar --limpieza-automatica`), y en un repo se apaga con `git config orquesta.limpieza false`; la del repo manda. Activada, corre al abrir una sesión, en segundo plano y como mucho una vez cada 10 minutos por repo. A mano (`limpiar`) corre siempre.

### Qué borra la limpieza

- Worktrees cuya rama tiene el PR fusionado, junto con su rama y los contenedores y volúmenes de Docker con la etiqueta `orquesta.worktree=<nombre>`.
- Ramas locales sin worktree con PR fusionado o ya contenidas en la rama por defecto.
- Worktrees de comparación (`<tarea>--codex`) cuya tarea ya no existe, si Codex no está corriendo en ellos.
- Con `--remotas`, a mano, las ramas de origin con PR fusionado y sin PR abierto.
- Adelanta (solo `--ff-only`) el checkout principal si está en la rama por defecto. Si ahí corre un servidor de desarrollo, va a recargar con el código nuevo.

### Qué nunca borra

- Un worktree con cambios sin commitear, con algún proceso adentro, desligado o bloqueado (salvo el bloqueo de una sesión de Claude que ya terminó).
- Trabajo que no esté fusionado, ni worktrees con PR abierto.
- Las ramas `main`, `master`, `develop`, `staging` ni la rama por defecto del repo.
- Nada si no puede confirmar el merge: sin `gh` solo considera ramas ya contenidas cuyo remoto desapareció; sin `lsof` no borra ningún worktree.
- Nada en origin sin `--remotas`.

Para ver qué haría sin borrar: `limpiar --simulacro`.

## Traspaso entre cuentas

`tarea --traspasar <nombre> [-c <cuenta>]` corre `orquesta-traspasar`, que:

1. Busca el worktree `<nombre>` en `.claude/worktrees/` del repo.
2. Toma como origen la cuenta con la conversación más reciente de ese worktree. El destino es la cuenta de `-c` o, si no hay, la que `orquesta-cuota --elegir` ve con más cuota libre, sin contar la de origen y saltando las que no tienen sesión iniciada.
3. Copia al destino esa conversación, con su carpeta de subagentes y resultados de herramientas. No pisa archivos más nuevos que los del origen, y el origen queda intacto.
4. Abre `claude --resume <id>` en el worktree con la cuenta destino, con el mismo modelo y modo de permisos que `tarea` (`ORQUESTA_MODELO` y `ORQUESTA_PERMISOS`).

Si algún proceso sigue dentro del worktree avisa que la sesión anterior está abierta y conviene cerrarla, pero no se detiene. `orquesta-traspasar <nombre> [--a <etiqueta>] [--simulacro]` hace solo la copia: el resumen sale por stderr y la última línea de stdout es el id de la sesión. Con `--simulacro` dice qué copiaría.

## Memoria compartida entre cuentas

Cada cuenta guarda la memoria de un proyecto por separado, así que lo que una sesión aprende no lo ve la otra. `memoria` deja una sola memoria por proyecto, compartida entre las cuentas mediante enlaces:

- `memoria estado` muestra cómo está la memoria de cada cuenta respecto de la central.
- `memoria unir <cuenta-origen> <cuenta-central> [--simulacro]` une la memoria de la cuenta de origen con la de la central y deja enlaces. Antes respalda lo que reemplaza en `<cuenta>/orquesta/respaldo-memoria/`, y `<cuenta>/orquesta/memoria-central` guarda cuál es la central. Con `--simulacro` solo dice qué haría.
- `memoria enlazar` enlaza a la central los proyectos que todavía no lo están.

Una vez que se unió, cada sesión nueva (solo al abrir, no en `/clear` ni al compactar) corre `memoria enlazar --silencioso` en segundo plano si existe `<cuenta>/orquesta/memoria-central`; así los proyectos nuevos quedan enlazados solos.

## Modo mixto con Codex

Con `git config --global orquesta.modo mixto`, Codex puede implementar en lugar de Sonnet. Opus sigue dirigiendo, revisando e integrando, y las lecturas siguen en Haiku: una consulta trivial a Codex ya cuesta unos 26.000 tokens y varios segundos de arranque. Por defecto el modo es `claude` y nada cambia.

**Reparto.** Antes de delegar una implementación, el director corre `orquesta-cuota --recomendar <clase>`:

- `codex` si alguna cuenta de Codex tiene más cuota libre que la reserva (`orquesta.codexReserva`, 20 % por defecto), que queda para tu uso directo de Codex. Elige la cuenta con más cuota libre y, si empatan, la que se reinicia antes. Una ventana ya vencida cuenta como libre.
- `comparar` en lugar de `codex` mientras `orquesta.comparar` sea mayor que 0 (más abajo).
- `claude` si no hay Codex, no hay sesión o todas las cuentas están bajo la reserva.

| Fila de la tabla | Sonnet | Codex |
|---|---|---|
| Cambio mecánico | medium | medium |
| Implementación normal | high | high |
| Implementación difícil | max | xhigh |

El modelo es el de `orquesta.codexModelo` o, si no está, el del `config.toml` de la cuenta.

**Cuentas de Codex.** `~/.codex` y cada `~/.codex-<etiqueta>` con sesión iniciada, o las rutas de `ORQUESTA_CODEX_CUENTAS` (o de `orquesta.codexCuentas`) separadas por `:`. Para sumar una: `CODEX_HOME=~/.codex-2 codex login`.

**`orquesta-codex`.** Corre `codex exec` en el worktree de la tarea, en segundo plano:

- con las reglas del implementador más el encargo, que recibe por stdin (`--encargo -`) o de un archivo;
- con `--ignore-user-config`: sin tus servidores MCP ni tus ajustes de Codex, con el modelo y el esfuerzo que fija Orquesta;
- en un entorno aislado que solo escribe en el worktree, con red y sin pedir aprobaciones;
- con un tope de 40 minutos (`--tiempo-max`).

No commitea ni hace push: el entorno no le deja escribir en `.git`, y el director integra. Como tampoco escribe fuera del worktree, el director deja instaladas las dependencias antes de lanzarlo, o usa `--preparar "<comando>"`. Las correcciones retoman la misma sesión con `--continuar "<qué corregir>"`.

**Cuando se acaba la cuota.**

- **Una cuenta de Codex:** `orquesta-codex` copia el registro de la sesión a otra cuenta de Codex con cuota y la retoma ahí, con el mismo modelo y esfuerzo. Si no puede retomarla, empieza de nuevo en esa cuenta sobre lo que ya quedó en el worktree.
- **Todas las cuentas de Codex:** sale con 3 e indica con qué seguir: Sonnet con el esfuerzo equivalente (medium, high o max).
- **Claude, en modo mixto:** con 5 horas al 85 % o 7 días al 80 %, la recomendación pasa a Codex aunque esté bajo la reserva. Si Sonnet se corta por un límite, el director sigue con Codex.
- **La cuenta del director:** a eso no lo puede resolver solo, porque la sesión que dirige es la que se detiene. Avisa al 95 % y `tarea --traspasar` lleva la conversación entera a otra cuenta de Claude.

**Formatos internos.** Orquesta lee formatos de Claude Code y de Codex que no son una API estable. Cada fuente (lo que recibe la barra de estado, las conversaciones guardadas y los registros de sesión de Codex) se lee en uno de tres estados: *datos*, *sin datos* (no hay archivos, o la fuente dice que no hay: se muestra como siempre) y *formato desconocido* (hay archivos, pero sin las claves esperadas). Un formato desconocido nunca se convierte en 0 ni en «libre»: la barra muestra `?`; `cuota`, `orquesta-codex`, `gasto` y `metricas` dicen qué clave falta, y una cuenta de Codex en ese estado queda fuera del reparto. `orquesta-formatos` (`formatos` en la terminal) lo revisa contra las versiones instaladas, sin escribir nada, y sale con 1 si algo no calza. Córrelo después de actualizar Claude Code o Codex, o al ver un `?`.

**Métricas.** Se guardan en `~/.local/share/orquesta/` (o en `ORQUESTA_DATOS`) y nunca salen de la máquina:

- `orquesta-metricas verificar -- <comando>`: el director verifica así con cualquier implementador. Devuelve el código del comando y anota si pasó al primer intento.
- `orquesta-metricas cerrar …`: al cerrar una tarea delegada anota la clase, quién implementó, las rondas de corrección y los hallazgos de la revisión. El resultado del primer CI lo saca de `gh`.
- `metricas informe [--desde 30d] [--json]`, en la terminal, reúne:
  - **ahorro:** tokens de Claude por tarea (director e implementador, de las conversaciones de todas las cuentas), tokens y cuota de Codex por tarea, tokens de Sonnet evitados y el pico semanal de cuota de cada cuenta de Claude;
  - **calidad**, por implementador y clase: verificación al primer intento, rondas, hallazgos y CI al primer intento;
  - el tamaño de la muestra de cada cifra, con un aviso cuando es chica para concluir.

**Comparación pareada.** Para decidir con datos, `git config --global orquesta.comparar 6`: las próximas 6 implementaciones las hacen Sonnet y Codex a la vez, con el mismo encargo. Codex trabaja en `<worktree>--codex`. El director verifica los dos con los mismos comandos, revisa los dos diffs y se queda con el mejor: `orquesta-codex --adoptar` trae el de Codex y guarda el de Sonnet en un respaldo. El cierre anota el ganador, borra el worktree de Codex y descuenta una comparación. El informe compara cada par: verificación, hallazgos, tokens y minutos.

## Revisión del trabajo del implementador

El director no da por bueno lo que entrega el implementador. En el paso «Verificar» de `orquesta:tarea`:

1. **Revisa el diff con criterios fijos:**
   - cumple el encargo, y nada más;
   - es correcto en casos borde y errores;
   - sus pruebas prueban el comportamiento pedido;
   - es simple;
   - respeta las reglas del proyecto.

   Cada hallazgo queda como bloqueante o menor.
2. **Pide una segunda opinión** a un modelo distinto del que implementó, sin pasarle sus conclusiones. Va en toda tarea que no sea chica y es obligatoria en las complejas o riesgosas.
   - Si implementó Sonnet, revisa Codex: `orquesta-codex --revisar --encargo -` corre `codex exec review` en solo lectura, contra el mismo encargo que recibió Sonnet y los mismos criterios. El pedido lleva el diff completo y la lista de archivos tocados, con la consigna de leer solo eso y juntar las lecturas en pocos comandos. Con un diff de más de 150 KB, o si `git` falla, Codex busca los cambios por su cuenta, como antes.
   - Si implementó Codex, o Codex no puede revisar (sin cuota, sin cuenta o por tiempo), revisa `Explore` con Sonnet en `high`.
3. **Verifica cada hallazgo** contra el código. Los bloqueantes vuelven al mismo implementador, y después se verifica de nuevo, hasta 3 rondas.

Las métricas cuentan las rondas, los hallazgos del director y los que trajo la segunda opinión que el director no había visto (`--hallazgos-revisor`). En una prueba con un bug sembrado (`restar` que sumaba, con una prueba que no lo detectaba), `--revisar` lo marcó como bloqueante y señaló la prueba floja. Con el diff en el pedido, la revisión del bug sembrado bajó de 115 k a 31 k tokens de entrada sobre una copia de este repo, y de 2,2 M a 1,5 M en promedio sobre un diff de 690 líneas, con los mismos hallazgos. Sobre su propio PR, la segunda opinión encontró tres hallazgos bloqueantes en las instrucciones del director que la revisión del director había dejado pasar.

## Preparar un proyecto

`/orquesta:preparar` hace, con tus respuestas y por el procedimiento de `orquesta:tarea` (worktree y PR):

1. Crea o completa `.worktreeinclude` con los archivos ignorados que cada worktree necesita, por ejemplo `**/.env` de desarrollo. Nunca credenciales de producción ni respaldos.
2. Agrega `.claude/worktrees/` al `.gitignore` y a las exclusiones de despliegue que existan (`.gcloudignore`, `.dockerignore`, etc.), avisando si tocarlas dispara un despliegue.
3. Agrega una sección «Orquesta» al `CLAUDE.md` del proyecto: cómo se prueba, los envoltorios de comandos pesados, si hay que preguntar antes de commitear y el script de espera del CI, si existe.

## En equipo

Para que todos los del repo reciban el plugin, corre una vez en el repo:

```sh
claude plugin marketplace add fernandox2/orquesta#estable --scope project
claude plugin install orquesta@orquesta --scope project
```

Los dos comandos escriben el `.claude/settings.json` del proyecto; se commitea. Ese archivo no instala el plugin: cada persona corre en el repo los mismos dos comandos, que no lo cambian, y, como hoy, `/orquesta:configurar` en su cuenta.

**Si el repo ya lo declaraba sin `#estable`**, agrega `"ref": "estable"` al `source` de `orquesta` en `.claude/settings.json` y commitea. Cada persona corre `claude plugin marketplace remove orquesta` y después los dos comandos de arriba.

## Ajustes

| Qué | Dónde |
|---|---|
| Limpieza automática | `git config orquesta.limpieza true` o `false` (global o por repo) |
| Trabajo directo en el checkout principal, sin guardia | `git config orquesta.directo true` en el repo |
| Cuentas que ven `cuota`, `tarea` y `memoria` | `ORQUESTA_CUENTAS`, rutas separadas por `:` |
| Modo de permisos de `tarea` | `ORQUESTA_PERMISOS`, por ejemplo `plan` o `acceptEdits`; sin definirla no se pasa ninguno |
| Modelo de `tarea` | `ORQUESTA_MODELO`, `opus` por defecto |
| Cuántos PR consulta la limpieza (y `tareas`) | `ORQUESTA_LIMITE_PR`: 300 por defecto, 2000 con `--remotas` en la limpieza |
| Modo mixto con Codex | `git config --global orquesta.modo mixto`; `claude` por defecto |
| Cuota de Codex que queda para tu uso directo | `orquesta.codexReserva`, 20 por defecto |
| Modelo de Codex | `orquesta.codexModelo`; si no, el del `config.toml` de la cuenta |
| Cuentas de Codex | `ORQUESTA_CODEX_CUENTAS` u `orquesta.codexCuentas`, rutas separadas por `:` |
| Comparaciones pareadas pendientes | `orquesta.comparar`, 0 por defecto |
| Dónde se guardan las métricas | `ORQUESTA_DATOS`, `~/.local/share/orquesta` por defecto |

## Actualizar y desinstalar

Sin la actualización automática: `claude plugin update orquesta@orquesta` en la terminal, o `/plugin` y actualizar. Al abrir la siguiente sesión se refresca la copia estable.

Para desinstalar, primero deshaz lo que hizo `configurar` y después quita el plugin:

```
/orquesta:configurar --quitar
claude plugin uninstall orquesta
```

`--quitar` saca la barra de estado y el `Explore` si son nuestros, la línea del `.zshrc` y la carpeta `<cuenta>/orquesta/`. No toca `model` ni el esfuerzo de `settings.json` ni la config de git (para la limpieza: `git config --global --unset orquesta.limpieza`).

## Límites conocidos

- Un plugin no puede definir la barra de estado, el modelo ni el esfuerzo por defecto, y sus agentes no pueden reemplazar al `Explore` integrado. `configurar` lo cubre editando `settings.json` de la cuenta y copiando `Explore` a `<cuenta>/agents/`.
- Un `CLAUDE.md` dentro de un plugin no se carga. Las reglas llegan por un hook de SessionStart, con tope de 10.000 caracteres.
- Los comandos de `bin/` entran al PATH del Bash de Claude, no al de tu terminal. Por eso `configurar` deja una copia estable en `<cuenta>/orquesta/` y la carga desde el `.zshrc`.
- Los agentes de un plugin ignoran `permissionMode`, `hooks`, `mcpServers` e `initialPrompt`.
- Codex trabaja en un entorno aislado que no escribe fuera del worktree: ni en `.git` ni en las cachés de paquetes. Las dependencias se instalan antes de lanzarlo.
- Probado en macOS con Claude Code 2.1.337 y Codex CLI 0.174.

## Desarrollo

```sh
for t in test/*.test.sh; do bash "$t" || echo "FALLA $t"; done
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

Cada caso corre con y sin el plugin, y el resumen muestra la diferencia (`Δ`). Una pasada con 2 corridas cuesta alrededor de 12 USD de cuota. Lo que el entorno de evals no permite, como `EnterWorktree` y el modo plan, se prueba a mano. Más detalle en [`plugin/evals/LEEME.md`](plugin/evals/LEEME.md).

## Licencia

MIT. Ver [`LICENSE`](LICENSE).
