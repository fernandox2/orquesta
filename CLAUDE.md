# Orquesta: desarrollo

Plugin de Claude Code con su marketplace. Esta guía es para quien desarrolla Orquesta; las reglas que recibe el director viven en `plugin/reglas.md`.

## Estructura

| Ruta | Qué es |
|---|---|
| `.claude-plugin/marketplace.json` | El marketplace; apunta a `./plugin` |
| `plugin/.claude-plugin/plugin.json` | El manifiesto. Sin `version`, para que los usuarios sigan los commits |
| `plugin/reglas.md` | Las reglas del director. Un `CLAUDE.md` dentro del plugin no se carga, así que `bin/orquesta-inicio` las entrega con SessionStart (tope de 10.000 caracteres) |
| `plugin/agents/`, `plugin/skills/`, `plugin/hooks/hooks.json` | Lo que Claude Code carga del plugin |
| `plugin/extras/Explore.md` | El lector; un plugin no puede reemplazar al `Explore` integrado, así que `orquesta-configurar` lo copia a la cuenta |
| `plugin/bin/` | Los comandos `orquesta-*`; entran al PATH del Bash de Claude |
| `plugin/lib/orquesta_cuenta.py` | Copia estable (la lista de `bin/` que lleva está en `ARCHIVOS_ESTABLES`) y Explore, compartidos por `orquesta-configurar` y `orquesta-inicio` |
| `plugin/shell/orquesta.zsh` | `tarea`, `tareas`, `cuota`, `limpiar`, `gasto`, `memoria` y `espera_ci` para la terminal; se carga desde la copia estable en `<cuenta>/orquesta/` |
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

## Para probar a mano

`claude --plugin-dir ./plugin` carga el plugin sin instalarlo. Una cuenta de prueba aparte: `CLAUDE_CONFIG_DIR=<carpeta temporal> claude --plugin-dir ./plugin`.
