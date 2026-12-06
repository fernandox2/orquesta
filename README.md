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
- Opcionales: `gh` (la limpieza detecta PR fusionados con squash), `lsof` (sin él la limpieza no borra ningún worktree), `docker` (limpia contenedores y volúmenes etiquetados) y `zsh` (para `tarea`, `cuota` y `limpiar` en la terminal).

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
| `cuota` | Terminal. Muestra el uso de 5 horas y 7 días de cada cuenta. El `*` marca la actual. Lee lo que guarda la barra de estado. |
| `limpiar [--simulacro] [--remotas]` | Terminal. Corre la limpieza a mano. Con `--remotas` también borra en origin las ramas con PR fusionado. |
| `/orquesta:tarea <pedido>` | Dentro de una sesión, corre el procedimiento completo de un cambio. El director lo usa solo. |
| `/orquesta:a-fondo` | Sube el razonamiento al máximo por el resto del turno. El director lo usa solo en lo difícil. |
| `/orquesta:preparar` | Prepara el proyecto actual para el método. |
| `/orquesta:configurar` | Configura la cuenta actual. |

## Qué pasa solo

- **Reglas.** Al abrir una sesión (y en `/clear` y al compactar), un hook entrega al director sus reglas: clasificación, tabla de delegación, esfuerzo y cuota. Si una guía o una memoria del proyecto dice otra cosa, manda ella.
- **Guardia.** Bloquea las ediciones en el checkout principal de un repo con remoto, y el director pasa a un worktree. En un repo donde se trabaja directo: `git config orquesta.directo true`.
- **Copia estable.** Al abrir una sesión se refresca, si existe, la copia que `configurar` dejó en `<cuenta>/orquesta/` (barra, cuota, limpieza y funciones de zsh), y el `Explore` de la cuenta mientras no lo hayas modificado.
- **Barra de estado.** Muestra el modelo y el esfuerzo, el worktree y la rama, el uso del contexto, el uso de 5 horas y de 7 días con la hora de reinicio, y el PR. Además guarda la cuota en `<cuenta>/orquesta-cuota.json`, de donde la leen `cuota` y `tarea`.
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
| Cuentas que ven `cuota` y `tarea` | `ORQUESTA_CUENTAS`, rutas separadas por `:` |
| Modo de permisos de `tarea` | `ORQUESTA_PERMISOS`, por ejemplo `plan` o `acceptEdits`; sin definirla no se pasa ninguno |
| Modelo de `tarea` | `ORQUESTA_MODELO`, `opus` por defecto |
| Cuántos PR consulta la limpieza | `ORQUESTA_LIMITE_PR`: 300 por defecto, 2000 con `--remotas` |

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

## Licencia

MIT. Ver [`LICENSE`](LICENSE).
