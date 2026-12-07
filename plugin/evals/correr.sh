#!/bin/bash
set -e
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Una sesión con Orquesta le pasa al agente evaluado los bin/ de otra versión: se sacan del PATH.
limpio=""
viejo_ifs="$IFS"
IFS=:
for dir in $PATH; do
  [ -n "$dir" ] || continue
  [ -x "$dir/orquesta-cuota" ] && continue
  limpio="${limpio:+$limpio:}$dir"
done
IFS="$viejo_ifs"
PATH="$limpio"
export PATH

exec claude plugin eval . --scaffold --trust-plugin --model opus \
  --allow-tools Bash Edit Write Agent Skill EnterPlanMode ExitPlanMode \
  --no-publish "$@"
