# Orquesta

Método de trabajo para Claude Code, empaquetado como plugin.

- **Opus dirige.** La sesión principal clasifica el pedido, planifica y revisa.
- **Haiku lee.** El agente `Explore` ubica y explica código sin cambiar nada.
- **Sonnet implementa.** El agente `orquesta:implementador` ejecuta el plan aprobado y reporta.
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

## Requisitos

- Claude Code 2.1.292 o más reciente.
- `git`, `python3` y `bash`.
- Opcionales: `gh` (la limpieza detecta PR fusionados con squash; `tareas` y `espera_ci` lo usan para los PR y el CI), `lsof` (sin él la limpieza no borra ningún worktree y `tareas` no sabe qué worktrees están en uso), `docker` (limpia contenedores y volúmenes etiquetados) y `zsh` (para los comandos de terminal: `tarea`, `tareas`, `cuota`, `limpiar`, `gasto`, `memoria` y `espera_ci`).

## Instalación

```sh
claude plugin install orquesta --marketplace fernandox2/orquesta
```

O, dentro de una sesión:

```
/plugin marketplace add fernandox2/orquesta
/plugin install orquesta@orquesta
```

Después corre `/orquesta:configurar`. Muestra lo que haría, pregunta y aplica. Un plugin no puede definir la barra de estado ni el modelo, ni reemplazar al `Explore` integrado, ni agregar comandos a la terminal: de eso se encarga `configurar`, sin pisar lo que ya tengas. Abre una terminal nueva al terminar.

**Varias cuentas.** Cada cuenta (cada `CLAUDE_CONFIG_DIR`) instala el plugin y corre `/orquesta:configurar` por separado. Las cuentas son `~/.claude` (la `cuenta1`) y los directorios `~/.claude-<etiqueta>`, o las rutas de `ORQUESTA_CUENTAS` separadas por `:`.

**Actualización automática.** Como el plugin no declara `version`, los usuarios siguen los commits. Para recibirlos solos: `/plugin`, pestaña Marketplaces, `orquesta`, y activa la actualización automática.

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
| `cuota` | Terminal. Muestra el uso de 5 horas y 7 días de cada cuenta. El `*` marca la actual. Lee lo que guarda la barra de estado. |
| `limpiar [--simulacro] [--remotas]` | Terminal. Corre la limpieza a mano. Con `--remotas` también borra en origin las ramas con PR fusionado. |
| `/orquesta:tarea <pedido>` | Dentro de una sesión, corre el procedimiento completo de un cambio. El director lo usa solo. |
| `/orquesta:a-fondo` | Sube el razonamiento al máximo por el resto del turno. El director lo usa solo en lo difícil. |
| `/orquesta:preparar` | Prepara el proyecto actual para el método. |
| `/orquesta:configurar` | Configura la cuenta actual. |

## Qué pasa solo

- **Reglas.** Al abrir una sesión (y en `/clear` y al compactar), un hook entrega al director sus reglas: clasificación, tabla de delegación, esfuerzo y cuota. Si una guía o una memoria del proyecto dice otra cosa, manda ella.
- **Guardia.** Bloquea las ediciones en el checkout principal de un repo con remoto, y el director pasa a un worktree. En un repo donde se trabaja directo: `git config orquesta.directo true`.
- **Copia estable.** Al abrir una sesión se refresca, si existe, la copia que `configurar` dejó en `<cuenta>/orquesta/` (barra, cuota, limpieza, el tablero, el traspaso, el gasto, la memoria, la espera del CI y las funciones de zsh), y el `Explore` de la cuenta mientras no lo hayas modificado.
- **Barra de estado.** Muestra el modelo y el esfuerzo, el worktree y la rama, el uso del contexto, el uso de 5 horas y de 7 días con la hora de reinicio, y el PR. Además guarda la cuota en `<cuenta>/orquesta-cuota.json`, de donde la leen `cuota` y `tarea`.
- **Memoria compartida.** Si la cuenta tiene `<cuenta>/orquesta/memoria-central` (lo deja `memoria unir`), al abrir una sesión se enlazan en segundo plano los proyectos nuevos a la memoria central.
- **Limpieza (opcional).** Está apagada por defecto. Se activa con `git config --global orquesta.limpieza true` (o con `/orquesta:configurar --limpieza-automatica`), y en un repo se apaga con `git config orquesta.limpieza false`; la del repo manda. Activada, corre al abrir una sesión, en segundo plano y como mucho una vez cada 10 minutos por repo. A mano (`limpiar`) corre siempre.

### Qué borra la limpieza

- Worktrees cuya rama tiene el PR fusionado, junto con su rama y los contenedores y volúmenes de Docker con la etiqueta `orquesta.worktree=<nombre>`.
- Ramas locales sin worktree con PR fusionado o ya contenidas en la rama por defecto.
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

## Preparar un proyecto

`/orquesta:preparar` hace, con tus respuestas y por el procedimiento de `orquesta:tarea` (worktree y PR):

1. Crea o completa `.worktreeinclude` con los archivos ignorados que cada worktree necesita, por ejemplo `**/.env` de desarrollo. Nunca credenciales de producción ni respaldos.
2. Agrega `.claude/worktrees/` al `.gitignore` y a las exclusiones de despliegue que existan (`.gcloudignore`, `.dockerignore`, etc.), avisando si tocarlas dispara un despliegue.
3. Agrega una sección «Orquesta» al `CLAUDE.md` del proyecto: cómo se prueba, los envoltorios de comandos pesados, si hay que preguntar antes de commitear y el script de espera del CI, si existe.

## En equipo

Para que todos los del repo reciban el plugin, en `.claude/settings.json` del proyecto:

```json
{
  "extraKnownMarketplaces": {
    "orquesta": {
      "source": { "source": "github", "repo": "fernandox2/orquesta" }
    }
  },
  "enabledPlugins": {
    "orquesta@orquesta": true
  }
}
```

Cada persona sigue corriendo `/orquesta:configurar` en su cuenta.

## Ajustes

| Qué | Dónde |
|---|---|
| Limpieza automática | `git config orquesta.limpieza true` o `false` (global o por repo) |
| Trabajo directo en el checkout principal, sin guardia | `git config orquesta.directo true` en el repo |
| Cuentas que ven `cuota`, `tarea` y `memoria` | `ORQUESTA_CUENTAS`, rutas separadas por `:` |
| Modo de permisos de `tarea` | `ORQUESTA_PERMISOS`, por ejemplo `plan` o `acceptEdits`; sin definirla no se pasa ninguno |
| Modelo de `tarea` | `ORQUESTA_MODELO`, `opus` por defecto |
| Cuántos PR consulta la limpieza (y `tareas`) | `ORQUESTA_LIMITE_PR`: 300 por defecto, 2000 con `--remotas` en la limpieza |

## Actualizar y desinstalar

Con la actualización automática activada no hay nada que hacer; si no, `/plugin` y actualizar. Al abrir la siguiente sesión se refresca la copia estable.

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
- Probado en macOS con Claude Code 2.1.337.

## Desarrollo

```sh
for t in test/*.test.sh; do bash "$t" || echo "FALLA $t"; done
claude plugin validate .
claude plugin validate plugin
claude --plugin-dir ./plugin
```

Las pruebas corren en directorios temporales, con un `gh` falso y cuentas de prueba, y nunca tocan tus cuentas ni tus repos. Más detalle en [`CLAUDE.md`](CLAUDE.md).

### Evals del director

`plugin/evals/` mide las decisiones del director con pedidos de ejemplo sobre un repo de juguete:
- que una consulta no abra worktree ni edite;
- que un cambio pase por `orquesta:tarea` y nunca edite el checkout principal;
- que un pedido riesgoso no implemente sin aprobación.

```sh
cd plugin
claude plugin eval . --scaffold --trust-plugin --runs 1 --model opus \
  --allow-tools Bash Edit Write Agent Skill EnterWorktree ExitWorktree EnterPlanMode ExitPlanMode \
  --max-cost-usd 5 --no-publish
```

Cada caso corre con y sin el plugin, y el reporte muestra la diferencia (`Δ`). Una pasada completa cuesta alrededor de 1,5 USD de cuota. En el entorno de evals no existen `EnterWorktree` ni el modo plan, y `.git` es de solo lectura. Por eso la creación del worktree y la delegación en `orquesta:implementador` se verifican a mano, con `claude --plugin-dir ./plugin`.

## Licencia

MIT. Ver [`LICENSE`](LICENSE).
