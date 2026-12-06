ORQUESTA_DIR="${ORQUESTA_DIR:-${${(%):-%x}:A:h:h}}"

_orquesta_etiqueta_de_cuenta() {
  if [[ "$1" == "$HOME/.claude" ]]; then
    print "cuenta1"
  else
    print "${${1:t}#.claude-}"
  fi
}

_orquesta_nombre_valido() {
  [[ "$1" =~ '^[A-Za-z0-9][A-Za-z0-9._-]*$' ]]
}

_orquesta_directorio_principal() {
  local primera_linea
  primera_linea="$(git worktree list --porcelain | head -n 1)"
  print -r -- "${primera_linea#worktree }"
}

_orquesta_lanzar() {
  local cuenta="$1" nombre="$2"

  if ! _orquesta_nombre_valido "$nombre"; then
    print -u2 "uso: tarea [-c <cuenta>] <nombre> [\"<pedido>\"]"
    print -u2 "el nombre empieza con letra o número y solo admite letras, números, . _ -"
    return 2
  fi
  if ! git rev-parse --show-toplevel >/dev/null 2>&1; then
    print -u2 "tarea: hay que estar dentro de un repo git"
    return 1
  fi
  shift 2
  local pedido="$*"
  if [[ -z "$cuenta" ]]; then
    cuenta="$("$ORQUESTA_DIR/bin/orquesta-cuota" --elegir)" || return 1
  fi

  local principal etiqueta
  principal="$(_orquesta_directorio_principal)"
  etiqueta="$(_orquesta_etiqueta_de_cuenta "$cuenta")"

  (
    cd "$principal" || exit 1
    if [[ "$cuenta" == "$HOME/.claude" ]]; then
      unset CLAUDE_CONFIG_DIR
    else
      export CLAUDE_CONFIG_DIR="$cuenta"
    fi
    print "tarea $nombre en $etiqueta"
    local -a argumentos=(-w "$nombre" -n "$nombre" --model "${ORQUESTA_MODELO:-opus}")
    [[ -n "$ORQUESTA_PERMISOS" ]] && argumentos+=(--permission-mode "$ORQUESTA_PERMISOS")
    if [[ -d "$principal/.claude/worktrees/$nombre" ]]; then
      argumentos+=(--continue)
      [[ -n "$pedido" ]] && argumentos+=("$pedido")
    else
      [[ -n "$pedido" ]] && argumentos+=("/orquesta:tarea $pedido")
    fi
    claude "${argumentos[@]}"
  )
}

tarea() {
  local cuenta=""
  if [[ "$1" == "-c" ]]; then
    if [[ -z "$2" ]]; then
      print -u2 "uso: tarea [-c <cuenta>] <nombre> [\"<pedido>\"]"
      return 2
    fi
    cuenta="$("$ORQUESTA_DIR/bin/orquesta-cuota" --ruta "$2")" || return 1
    shift 2
  fi
  _orquesta_lanzar "$cuenta" "$@"
}

limpiar() { "$ORQUESTA_DIR/bin/orquesta-limpiar" "$@"; }
cuota() { "$ORQUESTA_DIR/bin/orquesta-cuota" "$@"; }
