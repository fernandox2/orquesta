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

limpiar_cuentas
printf '{"five_hour":{"resets_at":%s},"seven_day":{"used_percentage":10,"resets_at":%s},"actualizado":%s}\n' \
  "$EN_UNA_HORA" "$EN_DOS_DIAS" "$AHORA" >"$CUENTA1/orquesta-cuota.json"
escribir_cuota "$CUENTA2" 41 "$EN_UNA_HORA" 62 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA3" 50 "$EN_UNA_HORA" 60 "$EN_DOS_DIAS"
comprobar "una ventana sin used_percentage se muestra como formato desconocido, no como 0%" \
  "  cuenta1   formato desconocido (falta five_hour.used_percentage) · revisa con orquesta-formatos" "$("$CUOTA" | sed -n 1p)"
comprobar "el 5h desconocido no se ordena como 0% al elegir cuenta" "$CUENTA2" "$("$CUOTA" --elegir)"
comprobar "una cuenta con formato desconocido queda detrás de las demás también con --excluir" "$CUENTA3" "$("$CUOTA" --elegir --excluir "$CUENTA2")"
comprobar "una única cuenta con formato desconocido se elige igual" "$CUENTA1" "$(ORQUESTA_CUENTAS="$CUENTA1" "$CUOTA" --elegir)"

escribir_cuota "$CUENTA1" 70 "$EN_UNA_HORA" 70 "$EN_DOS_DIAS"
printf '{"five_hour":{"used_percentage":5,"resets_at":%s},"seven_day":{"resets_at":%s},"actualizado":%s}\n' \
  "$EN_UNA_HORA" "$EN_DOS_DIAS" "$AHORA" >"$CUENTA2/orquesta-cuota.json"
comprobar "el 7d desconocido no se ordena como 0% al elegir cuenta" "$CUENTA3" "$("$CUOTA" --elegir)"

escribir_cuota "$CUENTA1" 10 "$EN_UNA_HORA" 91 "$EN_DOS_DIAS"
comprobar "una cuenta conocida al 91% semanal se prefiere a otra con la semana desconocida" "$CUENTA1" \
  "$(ORQUESTA_CUENTAS="$CUENTA1:$CUENTA2" "$CUOTA" --elegir)"
escribir_cuota "$CUENTA1" 10 "$EN_UNA_HORA" 95 "$EN_DOS_DIAS"
escribir_cuota "$CUENTA3" 20 "$EN_UNA_HORA" 91 "$EN_DOS_DIAS"
comprobar "con todas las conocidas sobre el umbral semanal gana la de menos semana, no la desconocida" "$CUENTA3" "$("$CUOTA" --elegir)"

printf '{"five_hour":{"used_percentage":10,"resets_at":%s},"seven_day":{"used_percentage":20,"resets_at":%s},"actualizado":%s,"formato":"desconocido","falta":["rate_limits.seven_day.used_percentage"]}\n' \
  "$EN_UNA_HORA" "$EN_DOS_DIAS" "$AHORA" >"$CUENTA1/orquesta-cuota.json"
comprobar "la marca de formato desconocido que dejó la barra gana sobre los porcentajes" \
  "  cuenta1   formato desconocido (falta rate_limits.seven_day.used_percentage) · revisa con orquesta-formatos" "$("$CUOTA" | sed -n 1p)"
echo '{"actualizado":1}' >"$CUENTA1/orquesta-cuota.json"
comprobar "un archivo de cuota sin ninguna ventana es formato desconocido" \
  "  cuenta1   formato desconocido (falta five_hour, seven_day) · revisa con orquesta-formatos" "$("$CUOTA" | sed -n 1p)"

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
  "['actualizado', 'five_hour', 'historial', 'seven_day'] {'used_percentage': 72, 'resets_at': $EN_UNA_HORA} {'used_percentage': 90, 'resets_at': $EN_DOS_DIAS} True" \
  "$resumen"
comprobar "sin archivos temporales sobrantes" "orquesta-cuota.json" "$(ls -A "$CUENTA2")"
comprobar "la cuota guardada alimenta a cuota" "* cuenta2   5h 72% (↻ $(hora_de "$EN_UNA_HORA")) · 7d 90% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" \
  "$("$CUOTA" | sed -n 2p)"

rm -f "$cache"
entrada='{"rate_limits":{"seven_day":{"used_percentage":30}}}'
comprobar "solo ventana de 7d" "7d 30%" "$(barra "$entrada")"
comprobar "caché con solo la ventana presente" "['actualizado', 'historial', 'seven_day']" \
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

rm -f "$cache"
entrada_5h_sin_uso="{\"rate_limits\":{\"five_hour\":{\"resets_at\":$EN_UNA_HORA},\"seven_day\":{\"used_percentage\":30}}}"
comprobar "una ventana sin used_percentage muestra ? y deja la otra" "5h ? · 7d 30%" "$(barra "$entrada_5h_sin_uso")"
comprobar "el caché guarda la ventana válida y marca el formato desconocido con lo que falta" \
  "['actualizado', 'falta', 'formato', 'historial', 'seven_day'] desconocido ['rate_limits.five_hour.used_percentage']" \
  "$(python3 -c '
import json, sys
c = json.load(open(sys.argv[1]))
print(sorted(c), c["formato"], c["falta"])' "$cache")"
comprobar "cuota muestra la cuenta de la barra con formato desconocido y lo que falta" \
  "* cuenta2   formato desconocido (falta rate_limits.five_hour.used_percentage) · revisa con orquesta-formatos" "$("$CUOTA" | sed -n 2p)"
barra '{"rate_limits":{"five_hour":{"used_percentage":10},"seven_day":{"used_percentage":30}}}' >/dev/null
comprobar "una lectura con el formato de siempre quita la marca del caché" "['actualizado', 'five_hour', 'historial', 'seven_day']" \
  "$(python3 -c 'import json,sys; print(sorted(json.load(open(sys.argv[1]))))' "$cache")"
comprobar "la ventana de 7d sin used_percentage muestra 7d ?" "5h 10% · 7d ?" "$(barra '{"rate_limits":{"five_hour":{"used_percentage":10},"seven_day":{}}}')"
comprobar "used_percentage que no es un número muestra ?" "5h ?" "$(barra '{"rate_limits":{"five_hour":{"used_percentage":"mucho"}}}')"
rm -f "$cache"
comprobar "rate_limits sin ninguna ventana muestra cuota ?" "cuota ?" "$(barra '{"rate_limits":{}}')"
comprobar "rate_limits sin ninguna ventana deja solo la marca en el caché" \
  "['actualizado', 'falta', 'formato'] ['rate_limits.five_hour', 'rate_limits.seven_day']" \
  "$(python3 -c '
import json, sys
c = json.load(open(sys.argv[1]))
print(sorted(c), c["falta"])' "$cache")"
rm -f "$cache"
comprobar "rate_limits que no es un objeto muestra cuota ?" "cuota ?" "$(barra '{"rate_limits":"mucho"}')"
comprobar "rate_limits que no es un objeto deja la marca con rate_limits" "['rate_limits']" \
  "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["falta"])' "$cache")"
rm -f "$cache"
comprobar "una ventana null sin la otra es sin datos: la barra no muestra cuota" "" "$(barra '{"rate_limits":{"five_hour":null}}')"
comprobar "una ventana null sin la otra es sin datos: no escribe el archivo" "no" "$([ -e "$cache" ] && echo si || echo no)"
comprobar "las dos ventanas null tampoco muestran cuota ni escriben el archivo" "|no" \
  "$(barra '{"rate_limits":{"five_hour":null,"seven_day":null}}')|$([ -e "$cache" ] && echo si || echo no)"
comprobar "una ventana null con la otra válida muestra solo la válida" "7d 30%" \
  "$(barra '{"rate_limits":{"five_hour":null,"seven_day":{"used_percentage":30}}}')"
comprobar "una ventana null con la otra válida no deja marca en el archivo" "['actualizado', 'historial', 'seven_day']" \
  "$(python3 -c 'import json,sys; print(sorted(json.load(open(sys.argv[1]))))' "$cache")"
rm -f "$cache"
barra "{\"rate_limits\":{\"five_hour\":{\"resets_at\":$EN_UNA_HORA}}}" >/dev/null
comprobar "el archivo marcado informa solo su falta: cuota no suma las ventanas que la barra no guardó" \
  "* cuenta2   formato desconocido (falta rate_limits.five_hour.used_percentage) · revisa con orquesta-formatos" "$("$CUOTA" | sed -n 2p)"
rm -f "$cache"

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

mkdir -p "$TMP/cwd"
cd "$TMP/cwd" || exit 1
export GIT_CONFIG_GLOBAL="$TMP/gitconfig"
export GIT_CONFIG_SYSTEM=/dev/null
: >"$GIT_CONFIG_GLOBAL"
export ORQUESTA_DATOS="$TMP/datos"

CODEX1="$TMP/codex/.codex"
CODEX2="$TMP/codex/.codex-2"
CODEX3="$TMP/codex/.codex-3"
export ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2"
printf '#!/bin/sh\nexit 0\n' >"$TMP/falso/codex"
chmod +x "$TMP/falso/codex"

contiene() {
  local descripcion="$1" texto="$2" fragmento="$3"
  case "$texto" in
    *"$fragmento"*) echo "ok   $descripcion" ;;
    *) echo "FALLA $descripcion (no contiene: $fragmento)"; fallos=$((fallos + 1)) ;;
  esac
}

no_contiene() {
  local descripcion="$1" texto="$2" fragmento="$3"
  case "$texto" in
    *"$fragmento"*) echo "FALLA $descripcion (contiene: $fragmento)"; fallos=$((fallos + 1)) ;;
    *) echo "ok   $descripcion" ;;
  esac
}

ventana_codex() {
  printf '{"used_percent":%s,"window_minutes":%s,"resets_at":%s}' "$1" "$2" "$3"
}

escribir_codex() {
  local home="$1" principal="$2" secundaria="${3:-null}"
  rm -rf "$home/sessions"
  mkdir -p "$home/sessions/2026/01/01"
  echo '{}' >"$home/auth.json"
  printf '{"timestamp":"2026-01-01T00:00:00.000Z","type":"event_msg","payload":{"type":"token_count","info":null,"rate_limits":{"primary":%s,"secondary":%s,"plan_type":"pro"}}}\n' \
    "$principal" "$secundaria" >"$home/sessions/2026/01/01/rollout-2026-01-01T00-00-00-id.jsonl"
}

git_global() {
  git config --file "$GIT_CONFIG_GLOBAL" "$@"
}

recomendar() {
  "$CUOTA" --recomendar "$1"
}

listar_con_tres_cuentas_de_codex() {
  ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2:$CODEX3" "$CUOTA"
}

limpiar_cuentas
escribir_codex "$CODEX1" "$(ventana_codex 26 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 10 300 "$EN_UNA_HORA")" "$(ventana_codex 40 10080 "$EN_DOS_DIAS")"
mkdir -p "$CODEX3"
echo '{}' >"$CODEX3/auth.json"
esperado="$(printf '  cuenta1   sin datos\n  cuenta2   sin datos\n  cuenta3   sin datos\n  codex     7d 26%% (↻ %s)\n  codex-2   5h 10%% (↻ %s) · 7d 40%% (↻ %s)\n  codex-3   sin datos' \
  "$(dia_y_hora_de "$EN_DOS_DIAS")" "$(hora_de "$EN_UNA_HORA")" "$(dia_y_hora_de "$EN_DOS_DIAS")")"
comprobar "las cuentas de Codex van tras las de Claude, sin marca" "$esperado" "$(listar_con_tres_cuentas_de_codex)"

escribir_codex "$CODEX1" "$(ventana_codex 95 10080 "$PASADO")"
comprobar "una ventana de Codex ya reiniciada cuenta como 0 y no muestra reinicio" "  codex     7d 0%" "$(listar_con_tres_cuentas_de_codex | sed -n 4p)"
escribir_codex "$CODEX1" "$(ventana_codex 5 60 "$EN_UNA_HORA")"
comprobar "una ventana de otra duración se nombra en minutos y sin día" "  codex     60min 5% (↻ $(hora_de "$EN_UNA_HORA"))" "$(listar_con_tres_cuentas_de_codex | sed -n 4p)"
escribir_codex "$CODEX1" "$(ventana_codex 26 10080 "$EN_DOS_DIAS")"
comprobar "sin modo mixto no hay línea de modo" "6" "$(listar_con_tres_cuentas_de_codex | wc -l | tr -d ' ')"
git_global orquesta.modo mixto
comprobar "en modo mixto la última línea resume reserva y comparaciones" "modo mixto · reserva 20% · comparaciones pendientes 0" "$(listar_con_tres_cuentas_de_codex | tail -n 1)"
git_global orquesta.codexReserva 35
git_global orquesta.comparar 3
comprobar "el resumen refleja la reserva y las comparaciones configuradas" "modo mixto · reserva 35% · comparaciones pendientes 3" "$(listar_con_tres_cuentas_de_codex | tail -n 1)"
git_global --unset orquesta.codexReserva
git_global --unset orquesta.comparar
git_global --unset orquesta.modo

mkdir -p "$TMP/sin-cuentas"
comprobar "sin cuentas de Codex la lista queda como antes" "3" "$(ORQUESTA_CODEX_CUENTAS="$TMP/sin-cuentas" "$CUOTA" | wc -l | tr -d ' ')"

registro_con_limites() {
  local home="$1" dia="$2" id="$3" limites="$4"
  mkdir -p "$home/sessions/$dia"
  echo '{}' >"$home/auth.json"
  printf '{"timestamp":"2026-01-01T00:00:00.000Z","type":"event_msg","payload":{"type":"token_count","info":null,"rate_limits":%s}}\n' \
    "$limites" >"$home/sessions/$dia/rollout-2026-01-01T00-00-00-$id.jsonl"
}

LIMITES_44="{\"primary\":$(ventana_codex 44 10080 "$EN_DOS_DIAS"),\"secondary\":null,\"plan_type\":\"pro\"}"
HOME_GRANDE="$TMP/codex-grande/.codex"
mkdir -p "$HOME_GRANDE/sessions/2026/01/01"
echo '{}' >"$HOME_GRANDE/auth.json"
python3 -B -c '
import json, sys
ruta, limites = sys.argv[1], json.loads(sys.argv[2])
with open(ruta, "w") as archivo:
    archivo.write(json.dumps({"timestamp": "2026-01-01T00:00:00.000Z", "type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": limites}}) + "\n")
    relleno = json.dumps({"timestamp": "2026-01-01T00:00:01.000Z", "type": "response_item", "payload": {"type": "message", "text": "x" * 1000}}) + "\n"
    for _ in range(700):
        archivo.write(relleno)
    archivo.write(json.dumps({"type": "response_item", "payload": {"text": "y" * 600000}}) + "\n")
    archivo.write(json.dumps({"timestamp": "2026-01-01T00:00:02.000Z", "type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": None}}) + "\n")
' "$HOME_GRANDE/sessions/2026/01/01/rollout-2026-01-01T00-00-00-grande.jsonl" "$LIMITES_44"
comprobar "lee la cuota al principio de un registro de más de un megabyte, saltando líneas enormes" \
  "  codex     7d 44% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" "$(ORQUESTA_CODEX_CUENTAS="$HOME_GRANDE" "$CUOTA" | grep '^  codex ')"

HOME_VARIOS="$TMP/codex-varios/.codex"
registro_con_limites "$HOME_VARIOS" 2026/01/15 antiguo "$LIMITES_44"
for dia in 02 03 04 05; do
  registro_con_limites "$HOME_VARIOS" "2026/02/$dia" "nulo-$dia" null
done
comprobar "busca hacia atrás hasta en 5 registros: el quinto todavía cuenta" "  codex     7d 44% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" \
  "$(ORQUESTA_CODEX_CUENTAS="$HOME_VARIOS" "$CUOTA" | grep '^  codex ')"
registro_con_limites "$HOME_VARIOS" 2026/02/06 nulo-06 null
comprobar "más allá de 5 registros no sigue buscando" "  codex     sin datos" "$(ORQUESTA_CODEX_CUENTAS="$HOME_VARIOS" "$CUOTA" | grep '^  codex ')"
registro_con_limites "$HOME_VARIOS" 2026/03/01 reciente "{\"primary\":$(ventana_codex 12 10080 "$EN_DOS_DIAS"),\"secondary\":null}"
comprobar "el registro más nuevo manda sobre los antiguos" "  codex     7d 12% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" \
  "$(ORQUESTA_CODEX_CUENTAS="$HOME_VARIOS" "$CUOTA" | grep '^  codex ')"

HOME_DESCUBRIR="$TMP/home-descubrir"
mkdir -p "$HOME_DESCUBRIR/.codex" "$HOME_DESCUBRIR/.codex-2" "$HOME_DESCUBRIR/.codex-sin-auth"
echo '{}' >"$HOME_DESCUBRIR/.codex/auth.json"
echo '{}' >"$HOME_DESCUBRIR/.codex-2/auth.json"
listar_codex_en() {
  env -u ORQUESTA_CODEX_CUENTAS HOME="$HOME_DESCUBRIR" ORQUESTA_CUENTAS="$CUENTA1" "$CUOTA" | tail -n +2
}
comprobar "sin configuración busca ~/.codex y ~/.codex-* con auth.json" "  codex     sin datos
  codex-2   sin datos" "$(listar_codex_en)"
git_global orquesta.codexCuentas "$HOME_DESCUBRIR/.codex-2"
comprobar "orquesta.codexCuentas manda sobre la búsqueda en HOME" "  codex-2   sin datos" "$(listar_codex_en)"
comprobar "ORQUESTA_CODEX_CUENTAS manda sobre orquesta.codexCuentas" "  codex     sin datos" \
  "$(HOME="$HOME_DESCUBRIR" ORQUESTA_CODEX_CUENTAS="$HOME_DESCUBRIR/.codex" ORQUESTA_CUENTAS="$CUENTA1" "$CUOTA" | tail -n +2)"
git_global --unset orquesta.codexCuentas

: >"$REGISTRO_DE_SESIONES"
comprobar "--recomendar en modo claude" 'claude motivo="orquesta.modo no es mixto"' "$(recomendar normal)"
comprobar "--recomendar sale con 0" "0" "$("$CUOTA" --recomendar normal >/dev/null; echo $?)"
git_global orquesta.modo mixto
comprobar "mixto con cuota libre recomienda la cuenta con más libre" "codex cuenta=codex modelo=predeterminado esfuerzo=high libre=74%" "$(recomendar normal)"
printf 'model = "gpt-de-config"\n' >"$CODEX1/config.toml"
comprobar "el modelo sale del config.toml de la cuenta" "codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=74%" "$(recomendar normal)"
git_global orquesta.codexModelo gpt-forzado
comprobar "orquesta.codexModelo manda sobre el config.toml" "codex cuenta=codex modelo=gpt-forzado esfuerzo=high libre=74%" "$(recomendar normal)"
git_global --unset orquesta.codexModelo
comprobar "mecánico es medium (acepta tilde)" "codex cuenta=codex modelo=gpt-de-config esfuerzo=medium libre=74%" "$(recomendar mecánico)"
comprobar "mecanico es medium" "codex cuenta=codex modelo=gpt-de-config esfuerzo=medium libre=74%" "$(recomendar mecanico)"
comprobar "difícil es xhigh (acepta tilde)" "codex cuenta=codex modelo=gpt-de-config esfuerzo=xhigh libre=74%" "$(recomendar difícil)"
comprobar "dificil es xhigh" "codex cuenta=codex modelo=gpt-de-config esfuerzo=xhigh libre=74%" "$(recomendar dificil)"
comprobar "--recomendar no consulta la sesión de Claude" "" "$(cat "$REGISTRO_DE_SESIONES")"

git_global orquesta.comparar 2
comprobar "con comparaciones pendientes recomienda comparar" "comparar cuenta=codex modelo=gpt-de-config esfuerzo=high libre=74%" "$(recomendar normal)"
git_global orquesta.comparar 0
comprobar "sin comparaciones pendientes vuelve a codex" "codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=74%" "$(recomendar normal)"
git_global --unset orquesta.comparar

escribir_codex "$CODEX1" "$(ventana_codex 90 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 85 10080 "$EN_DOS_DIAS")"
comprobar "bajo la reserva recomienda claude con el libre en el motivo" 'claude motivo="Codex tiene 15% libre, bajo la reserva de 20%"' "$(recomendar normal)"
git_global orquesta.codexReserva 10
comprobar "la reserva es estricta: solo cuentas con más libre que ella" "codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=15%" "$(recomendar normal)"
git_global orquesta.codexReserva 15
comprobar "libre igual a la reserva no alcanza" 'claude motivo="Codex tiene 15% libre, bajo la reserva de 15%"' "$(recomendar normal)"
git_global --unset orquesta.codexReserva

escribir_codex "$CODEX1" "$(ventana_codex 40 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 40 10080 "$EN_UNA_HORA")"
comprobar "con el mismo libre gana la que se reinicia antes" "codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=60%" "$(recomendar normal)"
escribir_codex "$CODEX1" "$(ventana_codex 40 10080 "$EN_UNA_HORA")"
escribir_codex "$CODEX2" "$(ventana_codex 40 10080 "$EN_DOS_DIAS")"
comprobar "el desempate por reinicio no depende del orden" "codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=60%" "$(recomendar normal)"
escribir_codex "$CODEX1" "$(ventana_codex 95 10080 "$PASADO")"
escribir_codex "$CODEX2" "$(ventana_codex 50 10080 "$EN_DOS_DIAS")"
comprobar "una ventana vencida cuenta como libre" "codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=100%" "$(recomendar normal)"
escribir_codex "$CODEX1" "$(ventana_codex 10 300 "$EN_UNA_HORA")" "$(ventana_codex 70 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 50 10080 "$EN_DOS_DIAS")"
comprobar "la ventana más usada de la cuenta manda sobre las demás" "codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=50%" "$(recomendar normal)"

mkdir -p "$TMP/herramientas"
ln -sf "$(command -v python3)" "$TMP/herramientas/python3"
ln -sf "$(command -v git)" "$TMP/herramientas/git"
comprobar "sin codex en el PATH recomienda claude" 'claude motivo="codex no está instalado"' "$(env PATH="$TMP/herramientas:/usr/bin:/bin" "$CUOTA" --recomendar normal)"
comprobar "sin cuentas de Codex con sesión recomienda claude" 'claude motivo="no hay cuentas de Codex con sesión iniciada"' "$(ORQUESTA_CODEX_CUENTAS="$TMP/sin-cuentas" recomendar normal)"
git_global --unset orquesta.modo
comprobar "volver a modo claude desactiva la recomendación" 'claude motivo="orquesta.modo no es mixto"' "$(recomendar normal)"

escribir_registro_de_codex() {
  local home="$1" dia="$2" id="$3"
  shift 3
  mkdir -p "$home/sessions/$dia"
  echo '{}' >"$home/auth.json"
  printf '%s\n' "$@" >"$home/sessions/$dia/rollout-${dia//\//-}T00-00-00-$id.jsonl"
}

solo_codex1() {
  ORQUESTA_CODEX_CUENTAS="$CODEX1" "$@"
}

git_global orquesta.modo mixto
FORMATO_DE_CODEX1='  codex     formato desconocido (falta rate_limits.primary.used_percent) · revisa con orquesta-formatos'
rm -rf "$CODEX1/sessions" "$CODEX2/sessions"
escribir_codex "$CODEX1" '{"usado":5,"window_minutes":10080}'
comprobar "rate_limits sin ninguna ventana válida se muestra como formato desconocido, no como sin datos" "$FORMATO_DE_CODEX1" \
  "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
comprobar "--recomendar no elige la única cuenta de Codex con formato desconocido" 'claude motivo="formato desconocido en la cuota de Codex"' \
  "$(solo_codex1 "$CUOTA" --recomendar normal)"
comprobar "--recomendar con formato desconocido sale con 0" "0" "$(solo_codex1 "$CUOTA" --recomendar normal >/dev/null; echo $?)"
escribir_cuota "$CUENTA2" 90 "$EN_UNA_HORA" 10 "$EN_DOS_DIAS"
comprobar "con Claude al límite y Codex desconocido tampoco se cuenta como libre" 'claude motivo="formato desconocido en la cuota de Codex"' \
  "$(solo_codex1 env CLAUDE_CONFIG_DIR="$CUENTA2" "$CUOTA" --recomendar normal)"
rm -f "$CUENTA2/orquesta-cuota.json"
escribir_codex "$CODEX2" "$(ventana_codex 40 10080 "$EN_DOS_DIAS")"
comprobar "con otra cuenta legible recomienda esa y deja fuera a la desconocida" "codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=60%" "$(recomendar normal)"
comprobar "el listado marca la desconocida y deja a la otra con su porcentaje" "$FORMATO_DE_CODEX1
  codex-2   7d 40% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" "$("$CUOTA" | grep '^  codex')"

rm -rf "$CODEX1/sessions" "$CODEX2/sessions"
registro_con_limites "$CODEX1" 2026/01/01 nulo null
comprobar "rate_limits null sigue siendo sin datos" "  codex     sin datos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
comprobar "una cuenta sin datos sigue contando como libre" "codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=100%" \
  "$(solo_codex1 "$CUOTA" --recomendar normal)"

rm -rf "$CODEX1/sessions"
escribir_registro_de_codex "$CODEX1" 2026/01/01 contexto \
  '{"timestamp":"2026-01-01T00:00:00.000Z","type":"turn_context","payload":{"model":"gpt-x"}}'
comprobar "turn_context sin ningún token_count es formato desconocido" \
  "  codex     formato desconocido (falta event_msg.token_count) · revisa con orquesta-formatos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
escribir_registro_de_codex "$CODEX1" 2026/01/02 contexto-y-conteo-nulo \
  '{"timestamp":"2026-01-02T00:00:00.000Z","type":"turn_context","payload":{"model":"gpt-x"}}' \
  '{"timestamp":"2026-01-02T00:00:01.000Z","type":"event_msg","payload":{"type":"token_count","info":null,"rate_limits":null}}'
comprobar "con un token_count sin datos en los registros recientes ya es sin datos" "  codex     sin datos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"

rm -rf "$CODEX1/sessions"
escribir_registro_de_codex "$CODEX1" 2026/01/01 sin-contexto \
  '{"timestamp":"2026-01-01T00:00:00.000Z","type":"session_meta","payload":{"id":"x"}}'
comprobar "un registro sin turn_context ni token_count es sin datos" "  codex     sin datos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"

rm -rf "$CODEX1/sessions"
escribir_codex "$CODEX1" "{\"used_percent\":5,\"resets_at\":$EN_DOS_DIAS}"
comprobar "una ventana sin window_minutes no es una ventana válida" \
  "  codex     formato desconocido (falta rate_limits.primary.window_minutes) · revisa con orquesta-formatos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
rm -rf "$CODEX1/sessions"
registro_con_limites "$CODEX1" 2026/01/01 extrano '"mucho"'
comprobar "rate_limits que no es un objeto es formato desconocido" \
  "  codex     formato desconocido (falta rate_limits) · revisa con orquesta-formatos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
rm -rf "$CODEX1/sessions"
registro_con_limites "$CODEX1" 2026/01/01 vacio '{"primary":null,"secondary":null}'
comprobar "rate_limits sin primary ni secondary es formato desconocido" \
  "  codex     formato desconocido (falta rate_limits.primary, rate_limits.secondary) · revisa con orquesta-formatos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
rm -rf "$CODEX1/sessions"
registro_con_limites "$CODEX1" 2026/01/15 antiguo "$LIMITES_44"
registro_con_limites "$CODEX1" 2026/02/01 nuevo '{"primary":{"usado":1,"window_minutes":10080},"secondary":null}'
comprobar "un registro reciente con datos manda sobre uno nuevo sin ventanas válidas" "  codex     7d 44% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" \
  "$(solo_codex1 "$CUOTA" | grep '^  codex ')"

rm -rf "$CODEX1/sessions" "$CODEX2/sessions"
escribir_registro_de_codex "$CODEX1" 2026/01/01 sin-limites \
  '{"timestamp":"2026-01-01T00:00:00.000Z","type":"event_msg","payload":{"type":"token_count","info":null}}'
comprobar "un token_count sin la clave rate_limits es formato desconocido, no sin datos" \
  "  codex     formato desconocido (falta rate_limits) · revisa con orquesta-formatos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
comprobar "--recomendar no elige la cuenta cuyo token_count perdió rate_limits" 'claude motivo="formato desconocido en la cuota de Codex"' \
  "$(solo_codex1 "$CUOTA" --recomendar normal)"
escribir_codex "$CODEX2" "$(ventana_codex 40 10080 "$EN_DOS_DIAS")"
comprobar "con otra cuenta legible recomienda esa y no la que perdió rate_limits" "codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=60%" \
  "$(recomendar normal)"

rm -rf "$CODEX1/sessions" "$CODEX2/sessions"
escribir_registro_de_codex "$CODEX1" 2026/01/01 sin-payload \
  '{"timestamp":"2026-01-01T00:00:00.000Z","type":"turn_context","data":{"model":"gpt-x"}}' \
  '{"timestamp":"2026-01-01T00:00:01.000Z","type":"event_msg","data":{"type":"token_count","info":null,"rate_limits":null}}'
comprobar "eventos sin payload son formato desconocido, no sin datos" \
  "  codex     formato desconocido (falta payload) · revisa con orquesta-formatos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"

rm -rf "$CODEX1/sessions" "$CODEX2/sessions"
escribir_registro_de_codex "$CODEX1" 2026/01/01 valido-y-luego-sin-payload \
  "{\"timestamp\":\"2026-01-01T00:00:00.000Z\",\"type\":\"event_msg\",\"payload\":{\"type\":\"token_count\",\"info\":null,\"rate_limits\":{\"primary\":$(ventana_codex 44 10080 "$EN_DOS_DIAS"),\"secondary\":null,\"plan_type\":\"pro\"}}}" \
  '{"timestamp":"2026-01-01T00:00:01.000Z","type":"turn_context","data":{"model":"gpt-x"}}' \
  '{"timestamp":"2026-01-01T00:00:02.000Z","type":"event_msg","data":{"type":"token_count","info":null,"rate_limits":null}}'
comprobar "un conteo sin payload después de uno válido no reusa el anterior: la cuota es formato desconocido" \
  "  codex     formato desconocido (falta payload) · revisa con orquesta-formatos" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
rm -rf "$CODEX1/sessions"
registro_con_limites "$CODEX1" 2026/01/01 antiguo "$LIMITES_44"
escribir_registro_de_codex "$CODEX1" 2026/01/02 reciente-sin-payload \
  '{"timestamp":"2026-01-02T00:00:00.000Z","type":"turn_context","data":{"model":"gpt-x"}}' \
  '{"timestamp":"2026-01-02T00:00:01.000Z","type":"event_msg","data":{"type":"token_count","info":null,"rate_limits":null}}'
comprobar "entre archivos sigue igual: un registro más viejo con datos manda sobre uno nuevo ilegible" \
  "  codex     7d 44% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" "$(solo_codex1 "$CUOTA" | grep '^  codex ')"
rm -rf "$CODEX1/sessions" "$CODEX2/sessions"
escribir_codex "$CODEX1" "$(ventana_codex 26 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 70 10080 "$EN_DOS_DIAS")"
git_global --unset orquesta.modo

recomendar_con_claude() {
  CLAUDE_CONFIG_DIR="$CUENTA2" "$CUOTA" --recomendar "$1"
}

git_global orquesta.modo mixto
limpiar_cuentas
escribir_codex "$CODEX1" "$(ventana_codex 90 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 85 10080 "$EN_DOS_DIAS")"
escribir_cuota "$CUENTA2" 50 "$EN_UNA_HORA" 50 "$EN_DOS_DIAS"
comprobar "Claude con cuota y Codex bajo la reserva: claude, como siempre" 'claude motivo="Codex tiene 15% libre, bajo la reserva de 20%"' "$(recomendar_con_claude normal)"
escribir_cuota "$CUENTA2" 85 "$EN_UNA_HORA" 10 "$EN_DOS_DIAS"
comprobar "Claude con 5 h al 85% y Codex bajo la reserva: codex, con el motivo" \
  'codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=15% motivo="claude al límite"' "$(recomendar_con_claude normal)"
escribir_cuota "$CUENTA2" 84 "$EN_UNA_HORA" 79 "$EN_DOS_DIAS"
comprobar "5 h al 84% y 7 d al 79% todavía no es el límite" 'claude motivo="Codex tiene 15% libre, bajo la reserva de 20%"' "$(recomendar_con_claude normal)"
escribir_cuota "$CUENTA2" 10 "$EN_UNA_HORA" 80 "$EN_DOS_DIAS"
comprobar "7 d al 80% es el límite" 'codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=15% motivo="claude al límite"' "$(recomendar_con_claude normal)"
escribir_cuota "$CUENTA2" 95 "$PASADO" 90 "$PASADO"
comprobar "ventanas de Claude ya reiniciadas no cuentan" 'claude motivo="Codex tiene 15% libre, bajo la reserva de 20%"' "$(recomendar_con_claude normal)"
escribir_cuota "$CUENTA2" 95 "$PASADO" 80 "$EN_DOS_DIAS"
comprobar "la ventana vencida no tapa a la vigente" 'codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=15% motivo="claude al límite"' "$(recomendar_con_claude normal)"
rm -f "$CUENTA2/orquesta-cuota.json"
comprobar "sin datos de cuota de Claude no se asume el límite" 'claude motivo="Codex tiene 15% libre, bajo la reserva de 20%"' "$(recomendar_con_claude normal)"

escribir_cuota "$CUENTA2" 90 "$EN_UNA_HORA" 10 "$EN_DOS_DIAS"
escribir_codex "$CODEX1" "$(ventana_codex 88 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 92 10080 "$EN_DOS_DIAS")"
comprobar "con Claude al límite elige la cuenta de Codex con más libre" 'codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=12% motivo="claude al límite"' "$(recomendar_con_claude normal)"
escribir_codex "$CODEX1" "$(ventana_codex 98 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 95 10080 "$EN_DOS_DIAS")"
comprobar "con Claude al límite basta 5% libre en Codex" 'codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=5% motivo="claude al límite"' "$(recomendar_con_claude normal)"
escribir_codex "$CODEX2" "$(ventana_codex 96 10080 "$EN_DOS_DIAS")"
comprobar "con menos de 5% libre en Codex y Claude al límite: claude, con el motivo de ambos" 'claude motivo="claude y codex al límite"' "$(recomendar_con_claude normal)"
comprobar "el motivo de ambos al límite sale también con la salida 0" "0" "$(CLAUDE_CONFIG_DIR="$CUENTA2" "$CUOTA" --recomendar normal >/dev/null; echo $?)"

escribir_codex "$CODEX2" "$(ventana_codex 85 10080 "$EN_DOS_DIAS")"
git_global orquesta.comparar 2
comprobar "con Claude al límite nunca se recomienda comparar" 'codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=15% motivo="claude al límite"' "$(recomendar_con_claude normal)"
escribir_codex "$CODEX1" "$(ventana_codex 26 10080 "$EN_DOS_DIAS")"
comprobar "con Codex sobre la reserva se compara aunque Claude esté al límite, sin motivo" 'comparar cuenta=codex modelo=gpt-de-config esfuerzo=high libre=74%' "$(recomendar_con_claude normal)"
git_global --unset orquesta.comparar
comprobar "con Codex sobre la reserva se recomienda codex aunque Claude esté al límite, sin motivo" 'codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=74%' "$(recomendar_con_claude normal)"

escribir_codex "$CODEX1" "$(ventana_codex 90 10080 "$EN_DOS_DIAS")"
comprobar "la cuota de Claude es la de CLAUDE_CONFIG_DIR" 'claude motivo="Codex tiene 15% libre, bajo la reserva de 20%"' \
  "$(CLAUDE_CONFIG_DIR="$CUENTA3" "$CUOTA" --recomendar normal)"
mkdir -p "$HOME/.claude"
escribir_cuota "$HOME/.claude" 90 "$EN_UNA_HORA" 10 "$EN_DOS_DIAS"
comprobar "sin CLAUDE_CONFIG_DIR la cuota de Claude es la de ~/.claude" 'codex cuenta=codex-2 modelo=predeterminado esfuerzo=high libre=15% motivo="claude al límite"' "$("$CUOTA" --recomendar normal)"
rm -f "$HOME/.claude/orquesta-cuota.json"
comprobar "con Claude al límite pero sin codex en el PATH sigue siendo claude" 'claude motivo="codex no está instalado"' \
  "$(CLAUDE_CONFIG_DIR="$CUENTA2" env PATH="$TMP/herramientas:/usr/bin:/bin" "$CUOTA" --recomendar normal)"
git_global --unset orquesta.modo
comprobar "con Claude al límite pero en modo claude no cambia nada" 'claude motivo="orquesta.modo no es mixto"' "$(recomendar_con_claude normal)"

comprobar "clase inválida sale con 64" "64" "$("$CUOTA" --recomendar enorme >/dev/null 2>&1; echo $?)"
comprobar "clase ausente sale con 64" "64" "$("$CUOTA" --recomendar >/dev/null 2>&1; echo $?)"
comprobar "clase de más sale con 64" "64" "$("$CUOTA" --recomendar normal dificil >/dev/null 2>&1; echo $?)"
comprobar "el uso va por stderr" "" "$("$CUOTA" --recomendar enorme 2>/dev/null)"
contiene "el uso nombra --recomendar" "$("$CUOTA" --recomendar enorme 2>&1 >/dev/null)" "--recomendar <mecanico|normal|dificil>"

lineas_de_historial() {
  python3 -c '
import json, sys
try:
    lineas = open(sys.argv[1], encoding="utf-8").read().splitlines()
except OSError:
    lineas = []
print(len([l for l in lineas if l.strip()]))' "$ORQUESTA_DATOS/cuota.jsonl"
}

campo_de_historial() {
  python3 -c '
import json, sys
lineas = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8").read().splitlines() if l.strip()]
d = lineas[int(sys.argv[2])]
print(eval(sys.argv[3], {"d": d}))' "$ORQUESTA_DATOS/cuota.jsonl" "$1" "$2"
}

envejecer_historial() {
  python3 -c '
import json, sys
ruta = sys.argv[1]
datos = json.load(open(ruta))
datos["historial"]["en"] -= int(sys.argv[2])
json.dump(datos, open(ruta, "w"))' "$1/orquesta-cuota.json" "$2"
}

limpiar_cuentas
rm -rf "$ORQUESTA_DATOS"
export CLAUDE_CONFIG_DIR="$CUENTA2"
entrada_de_cuota() {
  printf '{"rate_limits":{"five_hour":{"used_percentage":%s,"resets_at":%s},"seven_day":{"used_percentage":%s,"resets_at":%s}}}' \
    "$1" "$EN_UNA_HORA" "$2" "$EN_DOS_DIAS"
}
barra "$(entrada_de_cuota 72 90)" >/dev/null
comprobar "la primera lectura abre el historial" "1" "$(lineas_de_historial)"
comprobar "la línea lleva versión, plataforma y cuenta" "1 claude cuenta2" "$(campo_de_historial 0 'str(d["v"]) + " " + d["plataforma"] + " " + d["cuenta"]')"
comprobar "la línea lleva las ventanas con su uso y reinicio" "{'five_hour': {'used_percentage': 72, 'resets_at': $EN_UNA_HORA}, 'seven_day': {'used_percentage': 90, 'resets_at': $EN_DOS_DIAS}}" "$(campo_de_historial 0 'd["ventanas"]')"
comprobar "la línea lleva la hora en UTC con Z" "si" "$(campo_de_historial 0 '"si" if __import__("re").fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", d["ts"]) else "no"')"
comprobar "el historial vive en el directorio de datos, no en la cuenta" "orquesta-cuota.json" "$(ls -A "$CUENTA2")"
barra "$(entrada_de_cuota 72 90)" >/dev/null
comprobar "sin cambios no agrega líneas" "1" "$(lineas_de_historial)"
barra "$(entrada_de_cuota 73 90)" >/dev/null
comprobar "un cambio antes de 10 minutos no agrega líneas" "1" "$(lineas_de_historial)"
envejecer_historial "$CUENTA2" 585
barra "$(entrada_de_cuota 73 90)" >/dev/null
comprobar "a poco menos de 10 minutos todavía no" "1" "$(lineas_de_historial)"
envejecer_historial "$CUENTA2" 30
barra "$(entrada_de_cuota 73 90)" >/dev/null
comprobar "pasados los 10 minutos y con cambios agrega una línea" "2" "$(lineas_de_historial)"
comprobar "la nueva línea trae el uso nuevo" "73" "$(campo_de_historial 1 'd["ventanas"]["five_hour"]["used_percentage"]')"
envejecer_historial "$CUENTA2" 700
barra "$(entrada_de_cuota 73 90)" >/dev/null
comprobar "pasados los 10 minutos pero sin cambios no agrega líneas" "2" "$(lineas_de_historial)"
envejecer_historial "$CUENTA2" 700
barra "$(entrada_de_cuota 5 91)" >/dev/null
comprobar "un reinicio de ventana también cuenta como cambio" "3" "$(lineas_de_historial)"
barra '{"model":{"display_name":"Opus"}}' >/dev/null
comprobar "sin rate_limits no agrega líneas" "3" "$(lineas_de_historial)"
comprobar "el historial no se lee entero: el estado vive en el caché de la cuenta" "5 91" \
  "$(python3 -c 'import json,sys; h=json.load(open(sys.argv[1]))["historial"]["ventanas"]; print(h["five_hour"]["used_percentage"], h["seven_day"]["used_percentage"])' "$CUENTA2/orquesta-cuota.json")"
unset CLAUDE_CONFIG_DIR
mkdir -p "$HOME/.claude"
rm -f "$HOME/.claude/orquesta-cuota.json"
barra "$(entrada_de_cuota 1 2)" >/dev/null
comprobar "sin CLAUDE_CONFIG_DIR la cuenta es cuenta1" "cuenta1" "$(campo_de_historial 3 'd["cuenta"]')"

limpiar_cuentas
rm -rf "$ORQUESTA_DATOS"
export CLAUDE_CONFIG_DIR="$CUENTA2"
barra "{\"rate_limits\":{\"five_hour\":{\"resets_at\":1},\"seven_day\":{\"used_percentage\":50,\"resets_at\":$EN_DOS_DIAS}}}" >/dev/null
comprobar "con una ventana desconocida el historial guarda solo la válida" "{'seven_day': {'used_percentage': 50, 'resets_at': $EN_DOS_DIAS}}" \
  "$(campo_de_historial 0 'd["ventanas"]')"
barra '{"rate_limits":{}}' >/dev/null
comprobar "sin ninguna ventana válida no se agregan líneas al historial" "1" "$(lineas_de_historial)"
unset CLAUDE_CONFIG_DIR

limpiar_cuentas
export CLAUDE_CONFIG_DIR="$CUENTA2"
escribir_codex "$CODEX1" "$(ventana_codex 26 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 70 10080 "$EN_DOS_DIAS")"
entrada_con_5h='{"rate_limits":{"five_hour":{"used_percentage":10}}}'
comprobar "sin modo mixto la barra no muestra Codex" "5h 10%" "$(barra "$entrada_con_5h")"
comprobar "sin modo mixto no se escribe el caché de Codex" "no" "$([ -e "$CUENTA2/orquesta-codex-cuota.json" ] && echo si || echo no)"
git_global orquesta.modo mixto
comprobar "en modo mixto suma el uso de la mejor cuenta de Codex" "5h 10% │ codex 26%" "$(barra "$entrada_con_5h")"
comprobar "el caché de Codex guarda el uso" "26" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["usado"])' "$CUENTA2/orquesta-codex-cuota.json")"
escribir_codex "$CODEX1" "$(ventana_codex 80 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 72 10080 "$EN_DOS_DIAS")"
comprobar "durante 60 s la barra usa el caché de Codex" "5h 10% │ codex 26%" "$(barra "$entrada_con_5h")"
python3 -c '
import json, sys, time
ruta = sys.argv[1]
datos = json.load(open(ruta))
datos["actualizado"] = time.time() - 61
json.dump(datos, open(ruta, "w"))' "$CUENTA2/orquesta-codex-cuota.json"
comprobar "vencido el caché recalcula y colorea como la cuota de Claude (70%)" "5h 10% │ codex ${AMARILLO}72%${REINICIO}" "$(barra "$entrada_con_5h")"
python3 -c '
import json, sys, time
ruta = sys.argv[1]
datos = json.load(open(ruta))
datos["actualizado"] = time.time() - 61
json.dump(datos, open(ruta, "w"))' "$CUENTA2/orquesta-codex-cuota.json"
escribir_codex "$CODEX2" "$(ventana_codex 90 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX1" "$(ventana_codex 88 10080 "$EN_DOS_DIAS")"
comprobar "desde 85% se pinta en rojo" "5h 10% │ codex ${ROJO}88%${REINICIO}" "$(barra "$entrada_con_5h")"
comprobar "sin archivos temporales sobrantes con el caché de Codex" "orquesta-codex-cuota.json
orquesta-cuota.json" "$(ls -A "$CUENTA2")"
rm -f "$CUENTA2/orquesta-codex-cuota.json"
comprobar "el segmento va entre la cuota de Claude y el PR" "5h 10% │ codex ${ROJO}88%${REINICIO} │ PR #7" \
  "$(barra '{"rate_limits":{"five_hour":{"used_percentage":10}},"pr":{"number":7}}')"
rm -f "$CUENTA2/orquesta-codex-cuota.json"
comprobar "sin cuentas de Codex no hay segmento" "5h 10%" "$(ORQUESTA_CODEX_CUENTAS="$TMP/sin-cuentas" barra "$entrada_con_5h")"
comprobar "sin cuentas de Codex no se escribe caché" "no" "$([ -e "$CUENTA2/orquesta-codex-cuota.json" ] && echo si || echo no)"

escribir_codex "$CODEX1" '{"usado":5,"window_minutes":10080}'
rm -f "$CUENTA2/orquesta-codex-cuota.json"
comprobar "con la única cuenta de Codex en formato desconocido la barra muestra codex ?" "5h 10% │ codex ?" \
  "$(ORQUESTA_CODEX_CUENTAS="$CODEX1" barra "$entrada_con_5h")"
comprobar "un formato desconocido no se guarda en el caché de la barra" "no" "$([ -e "$CUENTA2/orquesta-codex-cuota.json" ] && echo si || echo no)"
comprobar "el segmento codex ? ocupa su lugar entre la cuota de Claude y el PR" "5h 10% │ codex ? │ PR #7" \
  "$(ORQUESTA_CODEX_CUENTAS="$CODEX1" barra '{"rate_limits":{"five_hour":{"used_percentage":10}},"pr":{"number":7}}')"
escribir_codex "$CODEX2" "$(ventana_codex 70 10080 "$EN_DOS_DIAS")"
comprobar "con una cuenta legible y otra desconocida la barra muestra la legible" "5h 10% │ codex ${AMARILLO}70%${REINICIO}" \
  "$(ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2" barra "$entrada_con_5h")"
comprobar "la lectura legible sí se guarda en el caché" "70" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["usado"])' "$CUENTA2/orquesta-codex-cuota.json")"
rm -f "$CUENTA2/orquesta-codex-cuota.json"
escribir_codex "$CODEX1" "$(ventana_codex 88 10080 "$EN_DOS_DIAS")"
escribir_codex "$CODEX2" "$(ventana_codex 90 10080 "$EN_DOS_DIAS")"

git_global --unset orquesta.modo
git init -q "$TMP/repo-mixto"
git -C "$TMP/repo-mixto" config orquesta.modo mixto
git init -q "$TMP/repo-claude"
escribir_codex "$CODEX1" "$(ventana_codex 26 10080 "$EN_DOS_DIAS")"
rm -f "$CUENTA2/orquesta-codex-cuota.json"
entrada_repo_mixto="{\"workspace\":{\"current_dir\":\"$TMP/repo-mixto\"},\"rate_limits\":{\"five_hour\":{\"used_percentage\":10}}}"
entrada_repo_claude="{\"workspace\":{\"current_dir\":\"$TMP/repo-claude\"},\"rate_limits\":{\"five_hour\":{\"used_percentage\":10}}}"
linea_repo_mixto="$(barra "$entrada_repo_mixto")"
linea_repo_claude="$(barra "$entrada_repo_claude")"
contiene "el modo se lee en el directorio de la sesión (repo mixto)" "$linea_repo_mixto" "5h 10% │ codex 26%"
no_contiene "el modo se lee en el directorio de la sesión (repo sin modo)" "$linea_repo_claude" "codex"
contiene "la línea de un repo sin modo conserva la cuota de Claude" "$linea_repo_claude" "5h 10%"
git_global orquesta.modo mixto
rm -f "$CUENTA2/orquesta-codex-cuota.json"
entrada_sin_repo="{\"workspace\":{\"current_dir\":\"$TMP/cwd\"},\"rate_limits\":{\"five_hour\":{\"used_percentage\":10}}}"
contiene "el modo global se aplica aunque el directorio de la sesión no sea un repo" "$(barra "$entrada_sin_repo")" "codex 26%"
rm -f "$CUENTA2/orquesta-codex-cuota.json"
entrada_sin_directorio="{\"workspace\":{\"current_dir\":\"$TMP/ya-no-existe\"},\"rate_limits\":{\"five_hour\":{\"used_percentage\":10}}}"
contiene "si el directorio de la sesión ya no existe usa el directorio actual" "$(barra "$entrada_sin_directorio")" "codex 26%"
git_global --unset orquesta.modo
rm -f "$CUENTA2/orquesta-codex-cuota.json"

CUENTA_ESTABLE="$TMP/.claude-estable"
mkdir -p "$CUENTA_ESTABLE"
python3 -B -c '
import sys
sys.path.insert(0, sys.argv[1] + "/lib")
import orquesta_cuenta
orquesta_cuenta.sincronizar_copia_estable(sys.argv[1], sys.argv[2], True)' "$AQUI/plugin" "$CUENTA_ESTABLE"
ESTABLE="$CUENTA_ESTABLE/orquesta"
for relativo in lib/orquesta_codex.py lib/orquesta_cuenta.py lib/orquesta_registro.py bin/orquesta-cuota bin/orquesta-barra; do
  comprobar "la copia estable lleva $relativo" "" "$(diff "$AQUI/plugin/$relativo" "$ESTABLE/$relativo")"
done
git_global orquesta.modo mixto
rm -rf "$ORQUESTA_DATOS"
CLAUDE_CONFIG_DIR="$CUENTA_ESTABLE" "$ESTABLE/bin/orquesta-barra" <<<"$entrada_con_5h" >"$TMP/linea-estable"
comprobar "la barra de la copia estable encuentra lib/ (segmento de Codex)" "5h 10% │ codex 26%" "$(cat "$TMP/linea-estable")"
comprobar "la barra de la copia estable escribe el historial" "1" "$(lineas_de_historial)"
comprobar "la copia estable usa la misma etiqueta de cuenta" "estable" "$(campo_de_historial 0 'd["cuenta"]')"
comprobar "cuota de la copia estable lista las cuentas de Codex" "  codex     7d 26% (↻ $(dia_y_hora_de "$EN_DOS_DIAS"))" "$("$ESTABLE/bin/orquesta-cuota" | grep '^  codex ')"
comprobar "--recomendar de la copia estable" "codex cuenta=codex modelo=gpt-de-config esfuerzo=high libre=74%" "$("$ESTABLE/bin/orquesta-cuota" --recomendar normal)"
rm -rf "$ESTABLE/lib"
rm -f "$CUENTA_ESTABLE/orquesta-codex-cuota.json" "$CUENTA_ESTABLE/orquesta-cuota.json"
CLAUDE_CONFIG_DIR="$CUENTA_ESTABLE" "$ESTABLE/bin/orquesta-barra" <<<"$entrada_con_5h" >"$TMP/linea-sin-lib" 2>"$TMP/error-sin-lib"
comprobar "sin lib/ la barra imprime la línea de siempre" "5h 10%" "$(cat "$TMP/linea-sin-lib")"
comprobar "sin lib/ la barra no avisa por stderr" "" "$(cat "$TMP/error-sin-lib")"
comprobar "sin lib/ la barra sigue guardando la cuota" "['actualizado', 'five_hour']" "$(python3 -c 'import json,sys; print(sorted(json.load(open(sys.argv[1]))))' "$CUENTA_ESTABLE/orquesta-cuota.json")"
rm -f "$CUENTA_ESTABLE/orquesta-cuota.json"
CLAUDE_CONFIG_DIR="$CUENTA_ESTABLE" "$ESTABLE/bin/orquesta-barra" <<<'{"rate_limits":{"five_hour":{"resets_at":1893456000}}}' >"$TMP/linea-sin-lib-desconocida" 2>"$TMP/error-sin-lib-desconocida"
comprobar "sin lib/ una ventana sin used_percentage no rompe la barra ni escribe nada" "||no" \
  "$(cat "$TMP/linea-sin-lib-desconocida")|$(cat "$TMP/error-sin-lib-desconocida")|$([ -e "$CUENTA_ESTABLE/orquesta-cuota.json" ] && echo si || echo no)"
git_global --unset orquesta.modo
unset CLAUDE_CONFIG_DIR

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
