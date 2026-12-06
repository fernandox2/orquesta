#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
TRASPASAR="$AQUI/plugin/bin/orquesta-traspasar"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
PID_DE_ESPERA=""
trap '[ -n "$PID_DE_ESPERA" ] && { kill "$PID_DE_ESPERA"; wait "$PID_DE_ESPERA"; } 2>/dev/null; rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
unset CLAUDE_CONFIG_DIR
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null
mkdir -p "$HOME"

CUENTA1="$TMP/.claude"
CUENTA2="$TMP/.claude-segunda"
CUENTA3="$TMP/.claude-tercera"
export ORQUESTA_CUENTAS="$CUENTA1:$CUENTA2:$CUENTA3"
mkdir -p "$CUENTA1" "$CUENTA2" "$CUENTA3"

mkdir -p "$TMP/falso"
cat >"$TMP/falso/claude" <<'FALSO'
#!/bin/sh
case ":${CUENTAS_SIN_SESION:-}:" in
  *":${CLAUDE_CONFIG_DIR-SIN_DEFINIR}:"*) echo '{"loggedIn": false}' ;;
  *) echo '{"loggedIn": true}' ;;
esac
FALSO
chmod +x "$TMP/falso/claude"
export PATH="$TMP/falso:$PATH"

REPO="$TMP/repo"
git init -q -b main "$REPO"
git -C "$REPO" -c user.name=t -c user.email=t@t commit -q --allow-empty -m inicial
git -C "$REPO" worktree add -q "$REPO/.claude/worktrees/tarea-uno" -b feat/uno
RUTA="$(cd "$REPO/.claude/worktrees/tarea-uno" && pwd -P)"
SLUG="$(printf '%s' "$RUTA" | sed 's/[^A-Za-z0-9]/-/g')"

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

contiene() {
  case "$2" in
    *"$3"*) echo "ok   $1" ;;
    *) echo "FALLA $1 (no contiene: $3)"; echo "  obtenido: $2"; fallos=$((fallos + 1)) ;;
  esac
}

sesion() {
  local cuenta="$1" id="$2" marca="$3"
  mkdir -p "$cuenta/projects/$SLUG/$id/subagents" "$cuenta/projects/$SLUG/$id/tool-results"
  echo "conversación $id" >"$cuenta/projects/$SLUG/$id.jsonl"
  echo "agente" >"$cuenta/projects/$SLUG/$id/subagents/agent-1.jsonl"
  echo "resultado" >"$cuenta/projects/$SLUG/$id/tool-results/r1.txt"
  touch -t "$marca" "$cuenta/projects/$SLUG/$id.jsonl" "$cuenta/projects/$SLUG/$id/subagents/agent-1.jsonl" \
    "$cuenta/projects/$SLUG/$id/tool-results/r1.txt"
}

traspasar() {
  (cd "$REPO" && "$TRASPASAR" "$@")
}

sesion "$CUENTA1" vieja 202601010000
sesion "$CUENTA1" reciente 202601020000
sesion "$CUENTA2" otra 202512310000

salida="$(traspasar tarea-uno --a segunda 2>"$TMP/error")"
comprobar "imprime solo el id de la sesión más reciente" "reciente" "$salida"
contiene "el resumen va a stderr con origen y destino" "$(cat "$TMP/error")" "cuenta1 → segunda, sesión reciente (copiados 3 archivos)"
comprobar "copia el jsonl" "conversación reciente" "$(cat "$CUENTA2/projects/$SLUG/reciente.jsonl")"
comprobar "copia subagents" "agente" "$(cat "$CUENTA2/projects/$SLUG/reciente/subagents/agent-1.jsonl")"
comprobar "copia tool-results" "resultado" "$(cat "$CUENTA2/projects/$SLUG/reciente/tool-results/r1.txt")"
comprobar "no copia las conversaciones más viejas" "no" "$([ -e "$CUENTA2/projects/$SLUG/vieja.jsonl" ] && echo si || echo no)"
comprobar "no toca el origen" "conversación reciente" "$(cat "$CUENTA1/projects/$SLUG/reciente.jsonl")"
comprobar "sin archivos temporales sobrantes" "0" "$(find "$CUENTA2" -name '.orquesta-*' | wc -l | tr -d ' ')"

echo "ya continuada en destino" >"$CUENTA2/projects/$SLUG/reciente.jsonl"
traspasar tarea-uno --a segunda >/dev/null 2>&1
comprobar "no pisa un archivo más nuevo en el destino" "ya continuada en destino" "$(cat "$CUENTA2/projects/$SLUG/reciente.jsonl")"

sesion "$CUENTA3" mas-nueva 203501010000
echo "ignorada" >"$CUENTA3/projects/$SLUG/no-es-sesion.txt"
simulacro="$(traspasar tarea-uno --a segunda --simulacro 2>&1)"
contiene "con simulacro el origen es la cuenta con el jsonl más reciente" "$simulacro" "tercera → segunda, sesión mas-nueva"
contiene "el simulacro dice que copiaría" "$simulacro" "se copiarían 3 archivos"
comprobar "el simulacro no copia" "no" "$([ -e "$CUENTA2/projects/$SLUG/mas-nueva.jsonl" ] && echo si || echo no)"

salida="$(traspasar tarea-uno --a segunda --con-destino 2>/dev/null)"
comprobar "--con-destino imprime la cuenta destino y luego el id" "$CUENTA2
mas-nueva" "$salida"

rm -rf "$CUENTA2/projects/$SLUG/mas-nueva" "$CUENTA2/projects/$SLUG/mas-nueva.jsonl"
salida="$(traspasar tarea-uno 2>/dev/null)"
comprobar "sin --a elige la cuenta de más cuota libre excluyendo el origen (empate: la primera)" "mas-nueva" "$salida"
comprobar "el destino elegido recibe la conversación" "conversación mas-nueva" "$(cat "$CUENTA1/projects/$SLUG/mas-nueva.jsonl")"

rm -rf "$CUENTA1/projects/$SLUG/mas-nueva" "$CUENTA1/projects/$SLUG/mas-nueva.jsonl"
salida="$(CUENTAS_SIN_SESION="$CUENTA1" traspasar tarea-uno 2>/dev/null)"
comprobar "sin --a salta las cuentas sin sesión" "mas-nueva" "$salida"
comprobar "y la copia llega a la que sí tiene sesión" "conversación mas-nueva" "$(cat "$CUENTA2/projects/$SLUG/mas-nueva.jsonl")"

comprobar "mismo origen y destino es un error" "1" "$(traspasar tarea-uno --a tercera >/dev/null 2>&1; echo $?)"
comprobar "etiqueta inexistente es un error" "1" "$(traspasar tarea-uno --a nadie >/dev/null 2>&1; echo $?)"
comprobar "worktree inexistente es un error" "1" "$(traspasar no-existe --a segunda >/dev/null 2>&1; echo $?)"
contiene "worktree inexistente lo explica" "$(traspasar no-existe --a segunda 2>&1)" "no existe el worktree"
comprobar "nombre con barra es un error" "1" "$(traspasar ../etc --a segunda >/dev/null 2>&1; echo $?)"
comprobar "sin nombre es un error de uso" "2" "$(traspasar >/dev/null 2>&1; echo $?)"
comprobar "fuera de un repo es un error" "1" "$(cd "$TMP" && "$TRASPASAR" tarea-uno --a segunda >/dev/null 2>&1; echo $?)"

git -C "$REPO" worktree add -q "$REPO/.claude/worktrees/sin-chat" -b feat/sin-chat
contiene "sin conversaciones en ninguna cuenta lo dice" "$(traspasar sin-chat --a segunda 2>&1)" "ninguna cuenta tiene conversaciones"

(cd "$RUTA" && exec sleep 300) &
PID_DE_ESPERA=$!
sleep 1
if command -v lsof >/dev/null 2>&1; then
  contiene "avisa si un proceso sigue dentro del worktree" "$(traspasar tarea-uno --a segunda 2>&1)" "la sesión anterior sigue abierta"
  comprobar "el aviso no cambia el código de salida" "0" "$(traspasar tarea-uno --a segunda >/dev/null 2>&1; echo $?)"
fi

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
