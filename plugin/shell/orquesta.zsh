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

_orquesta_aplicar_cuenta() {
  if [[ "$1" == "$HOME/.claude" ]]; then
    unset CLAUDE_CONFIG_DIR
  else
    export CLAUDE_CONFIG_DIR="$1"
  fi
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
    _orquesta_aplicar_cuenta "$cuenta"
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

_orquesta_traspasar() {
  local nombre="$1" etiqueta_destino="$2"

  if ! _orquesta_nombre_valido "$nombre"; then
    print -u2 "uso: tarea --traspasar <nombre> [-c <cuenta>]"
    return 2
  fi
  if ! git rev-parse --show-toplevel >/dev/null 2>&1; then
    print -u2 "tarea: hay que estar dentro de un repo git"
    return 1
  fi
  local -a opciones=(--con-destino)
  [[ -n "$etiqueta_destino" ]] && opciones+=(--a "$etiqueta_destino")
  local salida
  salida="$("$ORQUESTA_DIR/bin/orquesta-traspasar" "$nombre" "${opciones[@]}")" || return 1
  local -a lineas=("${(@f)salida}")
  local cuenta="${lineas[1]}" sesion="${lineas[-1]}"

  (
    cd "$(_orquesta_directorio_principal)/.claude/worktrees/$nombre" || exit 1
    _orquesta_aplicar_cuenta "$cuenta"
    print "tarea $nombre en $(_orquesta_etiqueta_de_cuenta "$cuenta")"
    local -a argumentos=(--resume "$sesion" --model "${ORQUESTA_MODELO:-opus}")
    [[ -n "$ORQUESTA_PERMISOS" ]] && argumentos+=(--permission-mode "$ORQUESTA_PERMISOS")
    claude "${argumentos[@]}"
  )
}

tarea() {
  if [[ "$1" == "--traspasar" ]]; then
    local etiqueta_destino=""
    if [[ "$3" == "-c" && -n "$4" && -z "$5" ]]; then
      etiqueta_destino="$4"
    elif [[ -n "$3" ]]; then
      print -u2 "uso: tarea --traspasar <nombre> [-c <cuenta>]"
      return 2
    fi
    _orquesta_traspasar "$2" "$etiqueta_destino"
    return
  fi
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
formatos() { "$ORQUESTA_DIR/bin/orquesta-formatos" "$@"; }
tareas() { "$ORQUESTA_DIR/bin/orquesta-tareas" "$@"; }
gasto() { "$ORQUESTA_DIR/bin/orquesta-gasto" "$@"; }
memoria() { "$ORQUESTA_DIR/bin/orquesta-memoria" "$@"; }
espera_ci() { "$ORQUESTA_DIR/bin/orquesta-espera-ci" "$@"; }
metricas() { "$ORQUESTA_DIR/bin/orquesta-metricas" "$@"; }
