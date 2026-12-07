#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
TAREAS="$AQUI/plugin/bin/orquesta-tareas"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
PID_DE_ESPERA=""
trap '[ -n "$PID_DE_ESPERA" ] && { kill "$PID_DE_ESPERA"; wait "$PID_DE_ESPERA"; } 2>/dev/null; rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null
mkdir -p "$HOME"

BIN_FALSO="$TMP/bin-falso"
mkdir -p "$BIN_FALSO"
cat >"$BIN_FALSO/gh" <<'FALSO'
#!/bin/bash
[ "${FALSO_GH_FALLA:-0}" = 1 ] && exit 1
cat "$FALSO_GH_PRS"
FALSO
chmod +x "$BIN_FALSO/gh"
export PATH="$BIN_FALSO:$PATH"
export FALSO_GH_PRS="$TMP/prs.json"

git init -q --bare "$TMP/origen.git"
REPO="$TMP/repo"
git init -q -b main "$REPO"
GIT="git -C $REPO -c user.name=t -c user.email=t@t"
$GIT commit -q --allow-empty -m inicial
$GIT remote add origin "$TMP/origen.git"
$GIT push -q origin main
$GIT fetch -q origin
$GIT remote set-head origin main >/dev/null

for nombre in abierta borrador fusionada sin-pr cerrada; do
  $GIT worktree add -q "$REPO/.claude/worktrees/$nombre" -b "feat/$nombre"
done
$GIT worktree add -q --detach "$REPO/.claude/worktrees/abierta--codex" HEAD
$GIT worktree lock --reason orquesta-comparacion "$REPO/.claude/worktrees/abierta--codex"
$GIT commit -q --allow-empty -m cambio
git -C "$REPO/.claude/worktrees/abierta" -c user.name=t -c user.email=t@t commit -q --allow-empty -m uno
git -C "$REPO/.claude/worktrees/abierta" -c user.name=t -c user.email=t@t commit -q --allow-empty -m dos
echo sucio >"$REPO/.claude/worktrees/sin-pr/archivo.txt"
RUTA_ABIERTA="$(cd "$REPO/.claude/worktrees/abierta" && pwd -P)"

cat >"$FALSO_GH_PRS" <<'JSON'
[
  {"number": 5, "state": "CLOSED", "isDraft": false, "headRefName": "feat/abierta", "statusCheckRollup": []},
  {"number": 7, "state": "OPEN", "isDraft": false, "headRefName": "feat/abierta",
   "statusCheckRollup": [
     {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
     {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"},
     {"__typename": "StatusContext", "state": "SUCCESS"}]},
  {"number": 8, "state": "OPEN", "isDraft": true, "headRefName": "feat/borrador",
   "statusCheckRollup": [
     {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
     {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""}]},
  {"number": 9, "state": "MERGED", "isDraft": false, "headRefName": "feat/fusionada",
   "statusCheckRollup": [
     {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
     {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}]},
  {"number": 10, "state": "CLOSED", "isDraft": false, "headRefName": "feat/cerrada", "statusCheckRollup": null},
  {"number": 11, "state": "OPEN", "isDraft": false, "headRefName": "otra-rama", "statusCheckRollup": []}
]
JSON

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

tareas() {
  (cd "$REPO" && "$TAREAS" "$@")
}

fila() {
  tareas | grep "^$1 "
}

campos() {
  fila "$1" | tr -s ' ' | sed 's/ $//'
}

comprobar "encabezado" "TAREA RAMA CAMBIOS ADELANTE PR CI USO" "$(tareas | head -n 1 | tr -s ' ' | sed 's/ $//')"
comprobar "una fila por worktree enlazado, sin el principal" "5" "$(tareas | tail -n +2 | wc -l | tr -d ' ')"
comprobar "el worktree aparte de comparación no se lista como tarea" "0" "$(tareas | grep -c -- '--codex')"
comprobar "el worktree aparte de comparación tampoco sale en --json" "0" "$(tareas --json | grep -c -- '--codex')"
comprobar "el aparte sigue existiendo en git" "1" "$(git -C "$REPO" worktree list | grep -c -- '--codex')"
comprobar "PR abierto con CI verde, commits por delante y el PR más reciente de la rama" \
  "abierta feat/abierta no 2 #7 abierto verde" "$(campos abierta)"
comprobar "PR en borrador con CI en curso" "borrador feat/borrador no 0 #8 borrador en curso" "$(campos borrador)"
comprobar "PR fusionado con CI rojo" "fusionada feat/fusionada no 0 #9 fusionado rojo" "$(campos fusionada)"
comprobar "cambios sin commitear y sin PR" "sin-pr feat/sin-pr sí 0 sin PR —" "$(campos sin-pr)"
comprobar "PR cerrado sin datos de CI" "cerrada feat/cerrada no 0 #10 cerrado —" "$(campos cerrada)"

(cd "$RUTA_ABIERTA" && exec sleep 300) &
PID_DE_ESPERA=$!
sleep 1
if command -v lsof >/dev/null 2>&1; then
  comprobar "marca en uso al worktree con un proceso adentro" "abierta feat/abierta no 2 #7 abierto verde en uso" "$(campos abierta)"
  comprobar "los demás no están en uso" "borrador feat/borrador no 0 #8 borrador en curso" "$(campos borrador)"
fi

salida_sin_gh="$(FALSO_GH_FALLA=1 tareas)"
comprobar "si gh falla, PR y CI muestran —" "borrador feat/borrador no 0 — —" \
  "$(printf '%s\n' "$salida_sin_gh" | grep '^borrador ' | tr -s ' ' | sed 's/ $//')"
comprobar "sin gh en el PATH, PR y CI muestran —" "borrador feat/borrador no 0 — —" \
  "$(rm "$BIN_FALSO/gh"; tareas | grep '^borrador ' | tr -s ' ' | sed 's/ $//')"

cat >"$BIN_FALSO/gh" <<'FALSO'
#!/bin/bash
cat "$FALSO_GH_PRS"
FALSO
chmod +x "$BIN_FALSO/gh"

json="$(tareas --json)"
comprobar "--json lista los worktrees con sus campos" "abierta|feat/abierta|False|2|7|abierto|verde" \
  "$(printf '%s' "$json" | python3 -c '
import json, sys
filas = {fila["nombre"]: fila for fila in json.load(sys.stdin)}
a = filas["abierta"]
print("|".join(str(x) for x in (a["nombre"], a["rama"], a["cambios"], a["adelante"], a["pr"]["numero"], a["pr"]["estado"], a["ci"])))
')"
comprobar "--json deja pr en null si la rama no tiene PR" "None|True" \
  "$(printf '%s' "$json" | python3 -c '
import json, sys
filas = {fila["nombre"]: fila for fila in json.load(sys.stdin)}
print(filas["sin-pr"]["pr"], filas["sin-pr"]["cambios"], sep="|")
')"

comprobar "argumento desconocido es un error de uso" "2" "$(tareas --nada >/dev/null 2>&1; echo $?)"
comprobar "fuera de un repo sale con 1" "1" "$(cd "$TMP" && "$TAREAS" >/dev/null 2>&1; echo $?)"

REPO_SIN_WORKTREES="$TMP/solo"
git init -q -b main "$REPO_SIN_WORKTREES"
comprobar "sin worktrees enlazados lo dice" "no hay worktrees enlazados" "$(cd "$REPO_SIN_WORKTREES" && "$TAREAS")"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
