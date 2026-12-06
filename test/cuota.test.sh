#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
CUOTA="$AQUI/plugin/bin/orquesta-cuota"
BARRA="$AQUI/plugin/bin/orquesta-barra"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
unset CLAUDE_CONFIG_DIR
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
mkdir -p "$HOME"

CUENTA1="$TMP/.claude"
CUENTA2="$TMP/.claude-cuenta2"
CUENTA3="$TMP/.claude-cuenta3"
export ORQUESTA_CUENTAS="$CUENTA1:$CUENTA2:$CUENTA3"

mkdir -p "$TMP/falso"
cat >"$TMP/falso/claude" <<'FALSO'
#!/bin/sh
echo "${CLAUDE_CONFIG_DIR-SIN_DEFINIR}" >>"$REGISTRO_DE_SESIONES"
[ "$*" = "auth status --json" ] || exit 2
[ -n "${FALSO_FALLA:-}" ] && exit 1
case ":${CUENTAS_SIN_SESION:-}:" in
  *":${CLAUDE_CONFIG_DIR-SIN_DEFINIR}:"*) echo '{"loggedIn": false}' ;;
  *) echo '{"loggedIn": true}' ;;
esac
FALSO
chmod +x "$TMP/falso/claude"
export PATH="$TMP/falso:$PATH"
export REGISTRO_DE_SESIONES="$TMP/registro-de-sesiones"
: >"$REGISTRO_DE_SESIONES"
unset CUENTAS_SIN_SESION FALSO_FALLA

AHORA="$(date +%s)"
PASADO=$((AHORA - 600))
EN_UNA_HORA=$((AHORA + 3600))
EN_DOS_DIAS=$((AHORA + 172800))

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

limpiar_cuentas() {
  rm -rf "$CUENTA1" "$CUENTA2" "$CUENTA3"
  mkdir -p "$CUENTA1" "$CUENTA2" "$CUENTA3"
}

escribir_cuota() {
  local cuenta="$1" cinco="$2" reinicio_cinco="$3" siete="$4" reinicio_siete="$5"
  printf '{"five_hour":{"used_percentage":%s,"resets_at":%s},"seven_day":{"used_percentage":%s,"resets_at":%s},"actualizado":%s}\n' \
    "$cinco" "$reinicio_cinco" "$siete" "$reinicio_siete" "$AHORA" >"$cuenta/orquesta-cuota.json"
}

fecha_de() {
  date -r "$1" "+$2" 2>/dev/null || date -d "@$1" "+$2"
}

hora_de() { fecha_de "$1" %H:%M; }

dia_y_hora_de() {
  local dias=(x lun mar mié jue vie sáb dom)
  echo "${dias[$(fecha_de "$1" %u)]} $(fecha_de "$1" %H:%M)"
}

limpiar_cuentas
escribir_cuota "$CUENTA1" 95 "$PASADO" 50 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA2" 41 "$EN_UNA_HORA" 62 "$EN_DOS_DIAS"
comprobar "elige la sin datos si empata en 5h y gana en 7d (reinicio de 5h ya pasado en cuenta1)" "$CUENTA3" "$("$CUOTA" --elegir)"

escribir_cuota "$CUENTA1" 95 "$PASADO" 0 "$EN_DOS_DIAS"
comprobar "a igualdad 0/0 gana la que tiene datos sobre la que no tiene" "$CUENTA1" "$("$CUOTA" --elegir)"

escribir_cuota "$CUENTA1" 95 "$PASADO" 50 "$PASADO"
escribir_cuota "$CUENTA2" 41 "$EN_UNA_HORA" 62 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA3" 30 "$EN_UNA_HORA" 60 "$EN_DOS_DIAS"
comprobar "ventana de 7d ya reiniciada cuenta como 0 y 5h bajo gana" "$CUENTA1" "$("$CUOTA" --elegir)"

escribir_cuota "$CUENTA1" 10 "$EN_UNA_HORA" 95 "$EN_DOS_DIAS"
comprobar "descarta la cuenta con 7d en 90 o más aunque tenga el 5h más bajo" "$CUENTA3" "$("$CUOTA" --elegir)"

escribir_cuota "$CUENTA2" 30 "$EN_UNA_HORA" 70 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA3" 30 "$EN_UNA_HORA" 40 "$EN_DOS_DIAS"
comprobar "empate en 5h lo decide el menor 7d" "$CUENTA3" "$("$CUOTA" --elegir)"

escribir_cuota "$CUENTA1" 10 "$EN_UNA_HORA" 97 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA2" 10 "$EN_UNA_HORA" 92 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA3" 10 "$EN_UNA_HORA" 95 "$EN_DOS_DIAS"
comprobar "todas con 7d en 90 o más: la de menor 7d" "$CUENTA2" "$("$CUOTA" --elegir)"

escribir_cuota "$CUENTA1" 80 "$EN_UNA_HORA" 20 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA2" 80 "$EN_UNA_HORA" 20 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA3" 80 "$EN_UNA_HORA" 20 "$EN_DOS_DIAS"
comprobar "empate total: la primera" "$CUENTA1" "$("$CUOTA" --elegir)"

rm -f "$CUENTA1/orquesta-cuota.json" "$CUENTA2/orquesta-cuota.json" "$CUENTA3/orquesta-cuota.json"
comprobar "sin ningún dato: la primera" "$CUENTA1" "$("$CUOTA" --elegir)"

limpiar_cuentas
escribir_cuota "$CUENTA1" 95 "$PASADO" 50 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA2" 41 "$EN_UNA_HORA" 62 "$EN_DOS_DIAS"
esperado="$(printf '  cuenta1   5h 0%% · 7d 50%% (↻ %s)\n  cuenta2   5h 41%% (↻ %s) · 7d 62%% (↻ %s)\n  cuenta3   sin datos' \
  "$(dia_y_hora_de "$EN_DOS_DIAS")" "$(hora_de "$EN_UNA_HORA")" "$(dia_y_hora_de "$EN_DOS_DIAS")")"
comprobar "salida normal sin cuenta actual entre las listadas" "$esperado" "$("$CUOTA")"

actual_por_defecto="$(HOME="$TMP" "$CUOTA" | cut -c1-2 | tr '\n' '|')"
comprobar "sin CLAUDE_CONFIG_DIR la actual es ~/.claude (HOME=\$TMP marca cuenta1)" "* |  |  |" "$actual_por_defecto"
comprobar "CLAUDE_CONFIG_DIR marca la cuenta 2" "  |* |  |" "$(CLAUDE_CONFIG_DIR="$CUENTA2" "$CUOTA" | cut -c1-2 | tr '\n' '|')"
comprobar "CLAUDE_CONFIG_DIR marca la cuenta 3" "  |  |* |" "$(CLAUDE_CONFIG_DIR="$CUENTA3" "$CUOTA" | cut -c1-2 | tr '\n' '|')"
ln -s "$CUENTA3" "$TMP/enlace-cuenta3"
comprobar "compara rutas resueltas (enlace simbólico)" "  |  |* |" "$(CLAUDE_CONFIG_DIR="$TMP/enlace-cuenta3" "$CUOTA" | cut -c1-2 | tr '\n' '|')"
comprobar "--ruta imprime la ruta de la cuenta con esa etiqueta" "$CUENTA2" "$("$CUOTA" --ruta cuenta2)"
comprobar "--ruta entiende la etiqueta cuenta1" "$CUENTA1" "$("$CUOTA" --ruta cuenta1)"
comprobar "--ruta con etiqueta inexistente sale con 1" "1" "$("$CUOTA" --ruta nadie >/dev/null 2>&1; echo $?)"
comprobar "--ruta con etiqueta inexistente explica por stderr" "cuota: no hay una cuenta con la etiqueta nadie" "$("$CUOTA" --ruta nadie 2>&1 >/dev/null)"
comprobar "--elegir no lleva marca" "$CUENTA3" "$(CLAUDE_CONFIG_DIR="$CUENTA2" "$CUOTA" --elegir)"

limpiar_cuentas
escribir_cuota "$CUENTA1" 95 "$PASADO" 50 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA2" 41 "$EN_UNA_HORA" 62 "$EN_DOS_DIAS"
comprobar "con sesión en todas, la sin datos sigue ganando" "$CUENTA3" "$("$CUOTA" --elegir)"
comprobar "--elegir salta la cuenta sin sesión aunque tenga la cuota más libre" "$CUENTA1" \
  "$(CUENTAS_SIN_SESION="$CUENTA3" "$CUOTA" --elegir)"
comprobar "estado desconocido (el comando falla) no excluye" "$CUENTA3" \
  "$(FALSO_FALLA=1 CUENTAS_SIN_SESION="$CUENTA3" "$CUOTA" --elegir)"
sin_claude="$(PATH=/usr/bin:/bin; command -v claude >/dev/null && echo hay || echo no)"
if [ "$sin_claude" = "no" ]; then
  comprobar "sin claude en el PATH el estado es desconocido y no excluye" "$CUENTA3" \
    "$(env PATH=/usr/bin:/bin CUENTAS_SIN_SESION="$CUENTA3" "$CUOTA" --elegir)"
fi
CUENTAS_SIN_SESION="$CUENTA1:$CUENTA2:$CUENTA3" "$CUOTA" --elegir >"$TMP/salida-sin-sesion" 2>"$TMP/error-sin-sesion"
comprobar "todas sin sesión: exit 1" "1" "$(CUENTAS_SIN_SESION="$CUENTA1:$CUENTA2:$CUENTA3" "$CUOTA" --elegir >/dev/null 2>&1; echo $?)"
comprobar "todas sin sesión: stdout vacío" "" "$(cat "$TMP/salida-sin-sesion")"
comprobar "todas sin sesión: mensaje por stderr" \
  "ninguna cuenta tiene sesión iniciada: claude auth login con la cuenta que quieras usar" "$(cat "$TMP/error-sin-sesion")"

esperado="$(printf '  cuenta1   5h 0%% · 7d 50%% (↻ %s)\n  cuenta2   5h 41%% (↻ %s) · 7d 62%% (↻ %s)\n* cuenta3   sin sesión' \
  "$(dia_y_hora_de "$EN_DOS_DIAS")" "$(hora_de "$EN_UNA_HORA")" "$(dia_y_hora_de "$EN_DOS_DIAS")")"
comprobar "salida normal muestra sin sesión y conserva la marca" "$esperado" \
  "$(CUENTAS_SIN_SESION="$CUENTA3" CLAUDE_CONFIG_DIR="$CUENTA3" "$CUOTA")"

: >"$REGISTRO_DE_SESIONES"
ORQUESTA_CUENTAS="$HOME/.claude:$CUENTA2" CLAUDE_CONFIG_DIR="$CUENTA2" "$CUOTA" --elegir >/dev/null
comprobar "~/.claude se consulta sin CLAUDE_CONFIG_DIR y las demás con el suyo" "$CUENTA2
SIN_DEFINIR" "$(sort "$REGISTRO_DE_SESIONES")"

limpiar_cuentas
escribir_cuota "$CUENTA1" 10 "$EN_UNA_HORA" 20 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA2" 30 "$EN_UNA_HORA" 20 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA3" 50 "$EN_UNA_HORA" 20 "$EN_DOS_DIAS"
comprobar "--excluir deja fuera a la mejor cuenta" "$CUENTA2" "$("$CUOTA" --elegir --excluir "$CUENTA1")"
ln -s "$CUENTA1" "$TMP/enlace-cuenta1"
comprobar "--excluir compara rutas resueltas" "$CUENTA2" "$("$CUOTA" --elegir --excluir "$TMP/enlace-cuenta1")"
comprobar "--excluir de otra cuenta no cambia la elección" "$CUENTA1" "$("$CUOTA" --elegir --excluir "$CUENTA3")"
comprobar "--excluir con todas las cuentas sale con 1" "1" \
  "$(ORQUESTA_CUENTAS="$CUENTA1" "$CUOTA" --elegir --excluir "$CUENTA1" >/dev/null 2>&1; echo $?)"
comprobar "--excluir salta la cuenta sin sesión de las restantes" "$CUENTA3" \
  "$(CUENTAS_SIN_SESION="$CUENTA2" "$CUOTA" --elegir --excluir "$CUENTA1")"
comprobar "--excluir sin ruta es un error de uso" "2" "$("$CUOTA" --elegir --excluir >/dev/null 2>&1; echo $?)"
comprobar "--excluir sin --elegir es un error de uso" "2" "$("$CUOTA" --excluir "$CUENTA1" >/dev/null 2>&1; echo $?)"

barra() {
  printf '%s' "$1" | "$BARRA"
}

ROJO=$'\033[31m'
AMARILLO=$'\033[33m'
REINICIO=$'\033[0m'

limpiar_cuentas
export CLAUDE_CONFIG_DIR="$CUENTA2"
entrada="{\"model\":{\"display_name\":\"Opus\"},\"effort\":{\"level\":\"high\"},\"worktree\":{\"name\":\"mi-tarea\",\"branch\":\"feat/x\"},\"context_window\":{\"used_percentage\":42.4},\"rate_limits\":{\"five_hour\":{\"used_percentage\":72,\"resets_at\":$EN_UNA_HORA},\"seven_day\":{\"used_percentage\":90,\"resets_at\":$EN_DOS_DIAS}},\"pr\":{\"number\":12}}"
esperado="Opus · high │ mi-tarea (feat/x) │ ctx 42% │ 5h ${AMARILLO}72%${REINICIO} ↻$(hora_de "$EN_UNA_HORA") · 7d ${ROJO}90%${REINICIO} │ PR #12"
comprobar "barra completa" "$esperado" "$(barra "$entrada")"

cache="$CUENTA2/orquesta-cuota.json"
resumen="$(python3 -c '
import json, sys, time
c = json.load(open(sys.argv[1]))
print(sorted(c), c["five_hour"], c["seven_day"], abs(c["actualizado"] - time.time()) < 60)
' "$cache")"
comprobar "caché escrita en CLAUDE_CONFIG_DIR" \
  "['actualizado', 'five_hour', 'seven_day'] {'used_percentage': 72, 'resets_at': $EN_UNA_HORA} {'used_percentage': 90, 'resets_at': $EN_DOS_DIAS} True" \
  "$resumen"
comprobar "sin archivos temporales sobrantes" "orquesta-cuota.json" "$(ls -A "$CUENTA2")"
comprobar "la cuota guardada alimenta a cuota" "* cuenta2   5h 72% (↻ $(hora_de "$EN_UNA_HORA")) · 7d 90% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" \
  "$("$CUOTA" | sed -n 2p)"

rm -f "$cache"
entrada='{"rate_limits":{"seven_day":{"used_percentage":30}}}'
comprobar "solo ventana de 7d" "7d 30%" "$(barra "$entrada")"
comprobar "caché con solo la ventana presente" "['actualizado', 'seven_day']" \
  "$(python3 -c 'import json,sys; print(sorted(json.load(open(sys.argv[1]))))' "$cache")"

rm -f "$cache"
comprobar "sin rate_limits no escribe caché" "no" "$(barra '{"model":{"display_name":"Sonnet"}}' >/dev/null; [ -e "$cache" ] && echo si || echo no)"
comprobar "rate_limits null no escribe caché" "no" "$(barra '{"rate_limits":null}' >/dev/null; [ -e "$cache" ] && echo si || echo no)"
comprobar "objeto vacío imprime nada" "" "$(barra '{}')"
comprobar "JSON roto imprime nada" "" "$(barra '{"model":')"
comprobar "campos null se omiten" "Opus" "$(barra '{"model":{"display_name":"Opus"},"effort":null,"worktree":null,"context_window":{"used_percentage":null},"pr":null}')"
comprobar "70 amarillo y 85 rojo" "5h ${AMARILLO}70%${REINICIO} · 7d ${ROJO}85%${REINICIO}" \
  "$(barra '{"rate_limits":{"five_hour":{"used_percentage":70},"seven_day":{"used_percentage":85}}}')"
comprobar "69 sin color" "5h 69%" "$(barra '{"rate_limits":{"five_hour":{"used_percentage":69}}}')"

git init -q -b rama-prueba "$TMP/repo-de-prueba"
entrada_directorio="$(printf '{"workspace":{"current_dir":"%s"}}' "$TMP/repo-de-prueba")"
comprobar "lugar y rama desde el directorio actual" "repo-de-prueba (rama-prueba)" "$(barra "$entrada_directorio")"
entrada_cwd="$(printf '{"cwd":"%s"}' "$HOME")"
comprobar "directorio sin git" "home" "$(barra "$entrada_cwd")"
entrada_worktree="$(printf '{"workspace":{"git_worktree":"otro-worktree","current_dir":"%s"}}' "$TMP/repo-de-prueba")"
comprobar "workspace.git_worktree antes del directorio" "otro-worktree (rama-prueba)" "$(barra "$entrada_worktree")"

unset CLAUDE_CONFIG_DIR
comprobar "sin CLAUDE_CONFIG_DIR escribe en ~/.claude" "orquesta-cuota.json" \
  "$(mkdir -p "$HOME/.claude"; barra '{"rate_limits":{"five_hour":{"used_percentage":5}}}' >/dev/null; ls "$HOME/.claude")"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
