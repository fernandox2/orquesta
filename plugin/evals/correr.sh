#!/bin/bash
set -e

USO="uso: correr.sh --json <ruta> [--idioma es|en [--ajuste]] [argumentos de claude plugin eval]"
DESDE="$PWD"
AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

json=""
idioma=""
ajuste=0
resto=()
while [ $# -gt 0 ]; do
  case "$1" in
    --json|--idioma)
      [ $# -ge 2 ] || { echo "$USO" >&2; exit 64; }
      case "$2" in
        ""|--*) echo "$USO" >&2; exit 64 ;;
      esac
      if [ "$1" = --json ]; then json="$2"; else idioma="$2"; fi
      shift 2
      ;;
    --json=*|--idioma=*)
      valor="${1#*=}"
      case "$valor" in
        ""|--*) echo "$USO" >&2; exit 64 ;;
      esac
      if [ "${1%%=*}" = --json ]; then json="$valor"; else idioma="$valor"; fi
      shift
      ;;
    --ajuste)
      ajuste=1
      shift
      ;;
    *)
      resto+=("$1")
      shift
      ;;
  esac
done

[ -n "$json" ] || { echo "$USO" >&2; exit 64; }
case "$idioma" in
  ""|es|en) ;;
  *) echo "$USO" >&2; exit 64 ;;
esac
if [ "$ajuste" = 1 ] && [ -z "$idioma" ]; then
  echo "$USO" >&2
  exit 64
fi
case "$json" in
  /*) ;;
  *) json="$DESDE/$json" ;;
esac

cd "$AQUI/.."

# Una sesión con Orquesta le pasa al agente evaluado los bin/ de otra versión (el de 1.x trae orquesta-cuota; el de 2.0, orquesta): se sacan del PATH.
limpio=""
viejo_ifs="$IFS"
IFS=:
for dir in $PATH; do
  [ -n "$dir" ] || continue
  [ -x "$dir/orquesta-cuota" ] && continue
  [ -f "$dir/orquesta" ] && [ -x "$dir/orquesta" ] && continue
  limpio="${limpio:+$limpio:}$dir"
done
IFS="$viejo_ifs"
PATH="$limpio"
export PATH

objetivo="."
if [ -n "$idioma" ]; then
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  args=(--idioma "$idioma")
  [ "$ajuste" = 1 ] && args+=(--ajuste)
  objetivo="$(python3 "$AQUI/idiomas.py" preparar "${args[@]}" --origen "$PWD" --destino "$tmp")"
fi

codigo=0
claude plugin eval "$objetivo" --scaffold --trust-plugin --model opus \
  --allow-tools Bash Edit Write Agent Skill EnterPlanMode ExitPlanMode \
  --no-publish --keep-temp --json "$json" ${resto[@]+"${resto[@]}"} || codigo=$?

if [ -f "$json" ]; then
  python3 "$AQUI/trazas.py" "$json" || true
fi
exit "$codigo"
