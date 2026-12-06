#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
GUARDIA="$AQUI/plugin/bin/orquesta-guardia"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null
export GIT_AUTHOR_NAME=prueba GIT_AUTHOR_EMAIL=prueba@example.com
export GIT_COMMITTER_NAME=prueba GIT_COMMITTER_EMAIL=prueba@example.com
mkdir -p "$HOME"

fallos=0

verificar() {
  local esperado="$1" descripcion="$2" entrada="$3" obtenido
  printf '%s' "$entrada" | "$GUARDIA" >/dev/null 2>&1
  obtenido=$?
  if [ "$obtenido" = "$esperado" ]; then
    echo "ok   $descripcion"
  else
    echo "FALLA $descripcion (esperado $esperado, obtenido $obtenido)"
    fallos=$((fallos + 1))
  fi
}

entrada_edicion() {
  printf '{"tool_name":"Edit","tool_input":{"file_path":"%s"},"cwd":"%s"}' "$1" "${2:-$TMP}"
}

crear_repo() {
  local ruta="$1"
  git init -q "$ruta"
  printf 'ignorado.txt\n' >"$ruta/.gitignore"
  printf 'hola\n' >"$ruta/versionado.txt"
  git -C "$ruta" add -A
  git -C "$ruta" commit -q -m inicial
}

git init -q --bare "$TMP/origin.git"
crear_repo "$TMP/principal"
git -C "$TMP/principal" remote add origin "$TMP/origin.git"
git -C "$TMP/principal" worktree add -q -b tarea "$TMP/worktree"

crear_repo "$TMP/sin-origin"

crear_repo "$TMP/directo"
git -C "$TMP/directo" remote add origin "$TMP/origin.git"
git -C "$TMP/directo" config orquesta.directo true

mkdir -p "$TMP/fuera"
printf 'x\n' >"$TMP/fuera/archivo.txt"

verificar 2 "archivo versionado en el principal" "$(entrada_edicion "$TMP/principal/versionado.txt")"
verificar 2 "archivo nuevo en el principal" "$(entrada_edicion "$TMP/principal/nuevo.txt")"
verificar 2 "archivo nuevo en un directorio inexistente del principal" "$(entrada_edicion "$TMP/principal/a/b/nuevo.txt")"
verificar 2 "ruta relativa resuelta contra cwd" "$(entrada_edicion "versionado.txt" "$TMP/principal")"
verificar 2 "notebook_path en el principal" "$(printf '{"tool_name":"NotebookEdit","tool_input":{"notebook_path":"%s"},"cwd":"%s"}' "$TMP/principal/n.ipynb" "$TMP")"
verificar 0 "archivo en el worktree enlazado" "$(entrada_edicion "$TMP/worktree/versionado.txt")"
verificar 0 "archivo nuevo en el worktree enlazado" "$(entrada_edicion "$TMP/worktree/nuevo.txt")"
verificar 0 "archivo ignorado en el principal" "$(entrada_edicion "$TMP/principal/ignorado.txt")"
verificar 0 "repo sin origin" "$(entrada_edicion "$TMP/sin-origin/versionado.txt")"
verificar 0 "repo con orquesta.directo" "$(entrada_edicion "$TMP/directo/versionado.txt")"
verificar 0 "ruta fuera de git" "$(entrada_edicion "$TMP/fuera/archivo.txt")"
verificar 0 "entrada sin ruta" '{"tool_name":"Edit","tool_input":{},"cwd":"/"}'
verificar 0 "entrada sin tool_input" '{"tool_name":"Edit"}'
verificar 0 "JSON roto" '{"tool_name": '
verificar 0 "stdin vacío" ''

salida="$(printf '%s' "$(entrada_edicion "$TMP/principal/versionado.txt")" | "$GUARDIA" 2>&1 >/dev/null)"
case "$salida" in
  *"checkout principal"*"EnterWorktree"*"orquesta.directo true"*) echo "ok   mensaje de bloqueo por stderr" ;;
  *) echo "FALLA mensaje de bloqueo: $salida"; fallos=$((fallos + 1)) ;;
esac

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
