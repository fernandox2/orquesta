#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1

if ! command -v zsh >/dev/null 2>&1; then
  echo "sin zsh: se omiten las pruebas de las funciones de terminal"
  exit 0
fi

export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null
mkdir -p "$HOME"
unset CLAUDE_CONFIG_DIR ORQUESTA_PERMISOS ORQUESTA_MODELO

PLUGIN="$TMP/plugin"
mkdir -p "$PLUGIN/bin" "$PLUGIN/shell" "$TMP/falso"
cp "$AQUI/plugin/shell/orquesta.zsh" "$PLUGIN/shell/orquesta.zsh"
for nombre in tareas gasto memoria espera-ci metricas formatos; do
  printf '#!/bin/sh\necho "%s $*"\n' "$nombre" >"$PLUGIN/bin/orquesta-$nombre"
done
cat >"$PLUGIN/bin/orquesta-traspasar" <<'FALSO'
#!/bin/sh
echo "traspasar $*" >>"$REGISTRO_DE_TRASPASO"
[ -n "${FALSO_TRASPASO_FALLA:-}" ] && exit 1
echo "$DESTINO_FALSO"
echo "id-de-sesion"
FALSO
cat >"$TMP/falso/claude" <<'FALSO'
#!/bin/sh
echo "$PWD|${CLAUDE_CONFIG_DIR-SIN_DEFINIR}|$*" >>"$REGISTRO_DE_CLAUDE"
FALSO
chmod +x "$PLUGIN"/bin/* "$TMP/falso/claude"
export PATH="$TMP/falso:$PATH"
export REGISTRO_DE_TRASPASO="$TMP/registro-traspaso"
export REGISTRO_DE_CLAUDE="$TMP/registro-claude"

REPO="$TMP/repo"
git init -q -b main "$REPO"
mkdir -p "$REPO/.claude/worktrees/mi-tarea"
RUTA="$(cd "$REPO/.claude/worktrees/mi-tarea" && pwd -P)"

fallos=0

comprobar() {
  local descripcion="$1" esperado="$2" obtenido="$3"
  if [ "$esperado" = "$obtenido" ]; then
    echo "ok   $descripcion"
  else
    echo "FALLA $descripcion"
    echo "  esperado: $esperado"
    echo "  obtenido: $obtenido"
    fallos=$((fallos + 1))
  fi
}

en_zsh() {
  (cd "$REPO" && ORQUESTA_DIR="$PLUGIN" zsh -c 'source "$ORQUESTA_DIR/shell/orquesta.zsh"; "$@"' zsh "$@")
}

comprobar "tareas llama a orquesta-tareas" "tareas --json" "$(en_zsh tareas --json)"
comprobar "gasto llama a orquesta-gasto" "gasto --todas" "$(en_zsh gasto --todas)"
comprobar "memoria llama a orquesta-memoria" "memoria estado" "$(en_zsh memoria estado)"
comprobar "espera_ci llama a orquesta-espera-ci" "espera-ci 12 --max-min 5" "$(en_zsh espera_ci 12 --max-min 5)"
comprobar "metricas llama a orquesta-metricas" "metricas informe --desde 7d" "$(en_zsh metricas informe --desde 7d)"
comprobar "formatos llama a orquesta-formatos" "formatos --algo" "$(en_zsh formatos --algo)"

: >"$REGISTRO_DE_TRASPASO"
: >"$REGISTRO_DE_CLAUDE"
DESTINO_FALSO="$HOME/.claude-segunda" en_zsh tarea --traspasar mi-tarea -c segunda >"$TMP/salida"
comprobar "--traspasar con -c pasa la etiqueta al traspaso" "traspasar mi-tarea --con-destino --a segunda" "$(cat "$REGISTRO_DE_TRASPASO")"
comprobar "--traspasar retoma la sesión en el worktree con la cuenta destino" \
  "$RUTA|$HOME/.claude-segunda|--resume id-de-sesion --model opus" "$(cat "$REGISTRO_DE_CLAUDE")"
comprobar "--traspasar anuncia la tarea y la cuenta" "tarea mi-tarea en segunda" "$(cat "$TMP/salida")"

: >"$REGISTRO_DE_TRASPASO"
: >"$REGISTRO_DE_CLAUDE"
DESTINO_FALSO="$HOME/.claude" ORQUESTA_PERMISOS=plan ORQUESTA_MODELO=sonnet CLAUDE_CONFIG_DIR="$HOME/.claude-otra" \
  en_zsh tarea --traspasar mi-tarea >/dev/null
comprobar "--traspasar sin -c no pasa etiqueta" "traspasar mi-tarea --con-destino" "$(cat "$REGISTRO_DE_TRASPASO")"
comprobar "--traspasar a cuenta1 quita CLAUDE_CONFIG_DIR y respeta modelo y permisos" \
  "$RUTA|SIN_DEFINIR|--resume id-de-sesion --model sonnet --permission-mode plan" "$(cat "$REGISTRO_DE_CLAUDE")"

: >"$REGISTRO_DE_CLAUDE"
comprobar "si el traspaso falla no lanza claude" "1|0" \
  "$(FALSO_TRASPASO_FALLA=1 en_zsh tarea --traspasar mi-tarea >/dev/null 2>&1; echo "$?|$(wc -c <"$REGISTRO_DE_CLAUDE" | tr -d ' ')")"
comprobar "--traspasar sin nombre es un error de uso" "2" "$(en_zsh tarea --traspasar >/dev/null 2>&1; echo $?)"
comprobar "--traspasar con un argumento sobrante es un error de uso" "2" "$(en_zsh tarea --traspasar mi-tarea otro >/dev/null 2>&1; echo $?)"
comprobar "--traspasar con -c sin cuenta es un error de uso" "2" "$(en_zsh tarea --traspasar mi-tarea -c >/dev/null 2>&1; echo $?)"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
