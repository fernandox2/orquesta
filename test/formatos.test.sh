#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
FORMATOS="$AQUI/plugin/bin/orquesta-formatos"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
unset CLAUDE_CONFIG_DIR
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null
mkdir -p "$HOME"

CLAUDE="$TMP/.claude-prueba"
CODEX="$TMP/.codex-prueba"
export ORQUESTA_CUENTAS="$CLAUDE"
export ORQUESTA_CODEX_CUENTAS="$CODEX"

mkdir -p "$TMP/falso"
printf '#!/bin/sh\necho "9.9.9 (Claude Code)"\n' >"$TMP/falso/claude"
printf '#!/bin/sh\necho "codex-cli 9.9.9"\n' >"$TMP/falso/codex"
chmod +x "$TMP/falso/claude" "$TMP/falso/codex"
export PATH="$TMP/falso:$PATH"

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
  local descripcion="$1" texto="$2" fragmento="$3"
  case "$texto" in
    *"$fragmento"*) echo "ok   $descripcion" ;;
    *) echo "FALLA $descripcion (no contiene: $fragmento)"; fallos=$((fallos + 1)) ;;
  esac
}

ESCRIBIR="$TMP/escribir.py"
cat >"$ESCRIBIR" <<'PY'
import json, os, shutil, sys

claude, codex, mutaciones = sys.argv[1], sys.argv[2], [m for m in sys.argv[3:] if m]
for carpeta in (claude, codex):
    shutil.rmtree(carpeta, ignore_errors=True)


def renombrar(documento, ruta):
    *camino, clave = ruta.split(".")
    actual = documento
    for parte in camino:
        actual = actual.get(parte) if isinstance(actual, dict) else None
    if isinstance(actual, dict) and clave in actual:
        actual[clave + "_cambiado"] = actual.pop(clave)


def mutado(tipo, documento):
    for mutacion in mutaciones:
        destino, _, ruta = mutacion.partition(":")
        if destino == tipo:
            renombrar(documento, ruta)
    return documento


def escribir(ruta, lineas, momento=None):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w") as archivo:
        for linea in lineas:
            archivo.write((linea if isinstance(linea, str) else json.dumps(linea)) + "\n")
    if momento is not None:
        os.utime(ruta, (momento, momento))


def respuesta(pedido, modelo="modelo-x", **uso):
    base = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3, "output_tokens": 4}
    base.update(uso)
    return mutado("respuesta", {
        "type": "assistant", "timestamp": "2026-01-02T00:00:00.000Z", "requestId": pedido,
        "message": {"id": "msg_" + pedido, "model": modelo, "usage": base},
    })


proyecto = os.path.join(claude, "projects", "-proyecto")
escribir(os.path.join(proyecto, "sesion.jsonl"), [
    {"type": "user", "message": {"content": "hola"}},
    {"type": "assistant", "timestamp": "2026-01-01T00:00:00.000Z", "requestId": "viejo",
     "message": {"id": "msg_viejo", "model": "modelo-x", "usage": {}}},
    respuesta("nuevo"),
    {"type": "assistant", "timestamp": "2026-01-02T00:00:01.000Z", "requestId": "sintetico",
     "message": {"id": "msg_sintetico", "model": "<synthetic>", "usage": {}}},
], 2000000000)
subagentes = os.path.join(proyecto, "sesion", "subagents")
escribir(os.path.join(subagentes, "agent-a1.jsonl"), [respuesta("sub1")], 1900000000)
escribir(os.path.join(subagentes, "agent-a1.meta.json"), [mutado("meta", {"agentType": "Explore"})], 1900000000)
escribir(os.path.join(claude, "orquesta-cuota.json"), [mutado("cuota", {
    "five_hour": {"used_percentage": 10, "resets_at": 1893456000},
    "seven_day": {"used_percentage": 20, "resets_at": 1893456000},
    "actualizado": 1,
})])


def contexto():
    return mutado("contexto", {"model": "gpt-x", "effort": "high"})


def conteo(usado, *tipos):
    documento = {
        "type": "token_count",
        "info": {"total_token_usage": {"input_tokens": 10, "cached_input_tokens": 5, "output_tokens": 3,
                                       "reasoning_output_tokens": 1, "total_tokens": 13}},
        "rate_limits": {"primary": {"used_percent": usado, "window_minutes": 10080, "resets_at": 1893456000},
                        "secondary": None, "plan_type": "pro"},
    }
    for tipo in ("conteo", *tipos):
        mutado(tipo, documento)
    return documento


def sesion(identificador, **extra):
    if "id-raro" in mutaciones:
        return mutado("sesion", {"id": [identificador], **{clave: [valor] for clave, valor in extra.items()}})
    return mutado("sesion", {"id": identificador, **extra})


sin_payload = "sin-payload" in mutaciones
escenario = next((m.partition(":")[2] for m in mutaciones if m.startswith("escenario:")), "base")


def linea(tipo, payload):
    return {"timestamp": "2026-01-01T00:00:00.000Z", "type": tipo, ("data" if sin_payload else "payload"): payload}


def registro(dia, identificador, lineas, hora="00-00-00"):
    nombre = "rollout-2026-01-%sT%s-%s.jsonl" % (dia, hora, identificador)
    escribir(os.path.join(codex, "sessions", "2026", "01", dia, nombre), lineas)


def sesion_normal(dia, identificador, hora="00-00-00", *tipos):
    registro(dia, identificador, [linea("session_meta", sesion(identificador)), linea("turn_context", contexto()),
                                  linea("event_msg", conteo(30.0, *tipos))], hora)


def padre_de_revision(dia):
    registro(dia, "padre-de-revision", [linea("session_meta", sesion("revision"))])


def hija_de_revision(dia):
    registro(dia, "hija", [linea("session_meta", sesion("hija", parent_thread_id="revision")),
                           linea("turn_context", contexto()), linea("event_msg", conteo(31.0, "conteo-hija"))])


os.makedirs(codex, exist_ok=True)
with open(os.path.join(codex, "auth.json"), "w") as archivo:
    archivo.write("{}\n")
if escenario == "base":
    sin_conteo = "sin-conteo" in mutaciones
    registro("01", "padre", [linea("session_meta", sesion("padre")), linea("turn_context", contexto()),
                             linea("event_msg", conteo(30.0)), linea("event_msg", {"type": "token_count", "info": None, "rate_limits": None})])
    registro("02", "hija", [linea("session_meta", sesion("hija", parent_thread_id="padre")), linea("turn_context", contexto()),
                            linea("event_msg", conteo(31.0))])
    actual = [linea("session_meta", sesion("actual")), linea("turn_context", contexto())]
    registro("03", "actual", actual if sin_conteo else actual + [linea("event_msg", conteo(32.0))])
elif escenario == "revision-reciente":
    sesion_normal("01", "normal", "00-00-00", "conteo-normal")
    padre_de_revision("02")
    hija_de_revision("03")
elif escenario == "hija-lejana":
    padre_de_revision("01")
    hija_de_revision("02")
    for orden in range(55):
        sesion_normal("03", "normal%02d" % orden, "10-00-%02d" % orden)
elif escenario == "solo-revision":
    padre_de_revision("01")
    hija_de_revision("02")
PY

escribir() {
  python3 -B "$ESCRIBIR" "$CLAUDE" "$CODEX" "$@"
}

lineas_de_chequeo() {
  printf '%s\n' "$1" | grep '^  '
}

estado_de() {
  find "$TMP" -path "$TMP/falso" -prune -o -type f -exec cksum {} + | sort
  find "$TMP" -path "$TMP/falso" -prune -o -print | sort
}

escribir ""
salida="$("$FORMATOS" 2>"$TMP/error")"
codigo=$?
comprobar "con el formato vigente sale con 0" "0" "$codigo"
comprobar "con el formato vigente no escribe por stderr" "" "$(cat "$TMP/error")"
comprobar "con el formato vigente todas las líneas dicen ok" "" "$(lineas_de_chequeo "$salida" | grep -v ': ok$')"
comprobar "hay un chequeo por fuente: 3 de Claude y 5 de Codex" "8" "$(lineas_de_chequeo "$salida" | wc -l | tr -d ' ')"
contiene "imprime la versión de claude" "$salida" "claude: 9.9.9 (Claude Code)"
contiene "imprime la versión de codex" "$salida" "codex: codex-cli 9.9.9"
contiene "agrupa por cuenta de Claude" "$salida" "Claude · prueba"
contiene "agrupa por cuenta de Codex" "$salida" "Codex · codex-prueba"
contiene "el último evento de la respuesta manda: uno viejo con otro formato no cuenta" "$salida" "  última respuesta: ok"

antes="$(estado_de)"
"$FORMATOS" >/dev/null 2>&1
comprobar "no escribe nada: ni archivos nuevos ni cambios" "" "$(diff <(echo "$antes") <(estado_de))"

SUBAGENTES="$CLAUDE/projects/-proyecto/sesion/subagents"
sed 's/"input_tokens"/"entrada"/' "$SUBAGENTES/agent-a1.jsonl" >"$SUBAGENTES/agent-a1.jsonl.nuevo"
mv "$SUBAGENTES/agent-a1.jsonl.nuevo" "$SUBAGENTES/agent-a1.jsonl"
touch -t 203001010000 "$SUBAGENTES/agent-a1.jsonl"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "una transcripción más vieja con otro formato no cuenta" "0" "$codigo"
touch -t 203501010000 "$SUBAGENTES/agent-a1.jsonl"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "la transcripción más reciente por fecha es la que manda: sale con 1" "1" "$codigo"
contiene "la transcripción más reciente por fecha es la que manda: dice qué falta" "$salida" \
  "  última respuesta: formato desconocido: falta message.usage.input_tokens"

escribir ""
echo '{}' >"$SUBAGENTES/agent-a2.meta.json"
touch -t 202901010000 "$SUBAGENTES/agent-a2.meta.json"
comprobar "una meta más vieja sin agentType no cuenta" "0" "$("$FORMATOS" >/dev/null 2>&1; echo $?)"
touch -t 203501010000 "$SUBAGENTES/agent-a2.meta.json"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "la meta más reciente por fecha es la que manda: sale con 1" "1" "$codigo"
contiene "la meta más reciente por fecha es la que manda: dice qué falta" "$salida" "  subagente (agent-*.meta.json): formato desconocido: falta agentType"

escribir ""
ANTIGUO="$CODEX/sessions/2026/01/01/rollout-2026-01-01T00-00-00-padre.jsonl"
sed 's/"used_percent"/"usado"/' "$ANTIGUO" >"$ANTIGUO.nuevo"
mv "$ANTIGUO.nuevo" "$ANTIGUO"
comprobar "un registro de Codex viejo con otro formato no cuenta: solo se miran el más reciente y la hija" "0" "$("$FORMATOS" >/dev/null 2>&1; echo $?)"

escribir "sin-payload"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "eventos de Codex sin payload: sale con 1" "1" "$codigo"
contiene "eventos de Codex sin payload: el turn_context ilegible se marca" "$salida" "  turn_context: formato desconocido: falta turn_context.model"
contiene "eventos de Codex sin payload: sin token_count legible dice qué evento falta" "$salida" \
  "  token_count: formato desconocido: falta event_msg.token_count"

escribir "id-raro"
salida="$("$FORMATOS" 2>"$TMP/error")"
codigo=$?
comprobar "un id que no es texto no rompe el chequeo: sale con 1 y sin traza" "1|" "$codigo|$(cat "$TMP/error")"
contiene "un id que no es texto se marca en la sesión" "$salida" "  session_meta: formato desconocido: falta session_meta.id"

escribir "escenario:revision-reciente"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "después de una revisión, con el formato vigente, sale con 0 y todo dice ok" "0 " "$codigo $(lineas_de_chequeo "$salida" | grep -v ': ok$')"
escribir "escenario:revision-reciente" "conteo-normal:rate_limits.primary.used_percent"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "el chequeo principal revisa la sesión normal y no el padre de la revisión: con su token_count roto sale con 1" "1" "$codigo"
contiene "el chequeo principal revisa la sesión normal: dice qué falta" "$salida" \
  "  token_count: formato desconocido: falta rate_limits.primary.used_percent"
comprobar "la sesión hija de la revisión se revisa aparte y sigue ok" "  sesión hija de revisión · token_count: ok" \
  "$(printf '%s\n' "$salida" | grep 'hija de revisión · token_count')"

escribir "escenario:hija-lejana"
salida="$("$FORMATOS" 2>/dev/null)"
comprobar "una hija con más de 50 rollouts después se encuentra" "  sesión hija de revisión · session_meta: ok" \
  "$(printf '%s\n' "$salida" | grep 'hija de revisión · session_meta')"
escribir "escenario:hija-lejana" "conteo-hija:info.total_token_usage.input_tokens"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "una hija lejana con el formato roto sale con 1" "1" "$codigo"
contiene "una hija lejana con el formato roto dice qué falta" "$salida" \
  "  sesión hija de revisión · token_count: formato desconocido: falta info.total_token_usage.input_tokens"
comprobar "con una hija lejana el principal sigue siendo la sesión más reciente" "  token_count: ok" \
  "$(printf '%s\n' "$salida" | grep '^  token_count')"

escribir "escenario:solo-revision"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "con solo una revisión el principal es el rollout más reciente: sale con 0 y todo dice ok" "0 " \
  "$codigo $(lineas_de_chequeo "$salida" | grep -v ': ok$')"

escribir ""
printf '%s' '{"rate_limits":{"five_hour":{"resets_at":1893456000}}}' | CLAUDE_CONFIG_DIR="$CLAUDE" "$AQUI/plugin/bin/orquesta-barra" >/dev/null
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "el archivo que marcó la barra informa solo su falta guardada: sale con 1" "1" "$codigo"
comprobar "el archivo que marcó la barra no suma las ventanas que no guardó a propósito" \
  "  orquesta-cuota.json: formato desconocido: falta rate_limits.five_hour.used_percentage" \
  "$(printf '%s\n' "$salida" | grep 'orquesta-cuota.json')"

escribir ""
echo '{"five_hour":null,"seven_day":null,"actualizado":1}' >"$CLAUDE/orquesta-cuota.json"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "un archivo de cuota con todas las ventanas null es sin datos y sale con 0" "0|  orquesta-cuota.json: sin datos" \
  "$codigo|$(printf '%s\n' "$salida" | grep 'orquesta-cuota.json')"

RENOMBRADOS=(
  "conteo:rate_limits.primary.used_percent|  token_count: formato desconocido: falta rate_limits.primary.used_percent"
  "conteo:info.total_token_usage.input_tokens|  token_count: formato desconocido: falta info.total_token_usage.input_tokens"
  "conteo:rate_limits|  token_count: formato desconocido: falta rate_limits"
  "conteo:info|  token_count: formato desconocido: falta info"
  "respuesta:message.usage.input_tokens|  última respuesta: formato desconocido: falta message.usage.input_tokens"
  "cuota:five_hour.used_percentage|  orquesta-cuota.json: formato desconocido: falta five_hour.used_percentage"
  "meta:agentType|  subagente (agent-*.meta.json): formato desconocido: falta agentType"
  "contexto:model|  turn_context: formato desconocido: falta turn_context.model"
  "sesion:id|  session_meta: formato desconocido: falta session_meta.id"
  "respuesta:message.model|  última respuesta: formato desconocido: falta message.model"
  "respuesta:timestamp|  última respuesta: formato desconocido: falta timestamp"
)
for caso in "${RENOMBRADOS[@]}"; do
  mutacion="${caso%%|*}"
  esperado="${caso#*|}"
  escribir "$mutacion"
  salida="$("$FORMATOS" 2>/dev/null)"
  codigo=$?
  comprobar "clave renombrada ($mutacion): sale con 1" "1" "$codigo"
  contiene "clave renombrada ($mutacion): dice qué falta" "$salida" "$esperado"
  contiene "clave renombrada ($mutacion): avisa cuántos chequeos no calzan" "$salida" "con formato desconocido"
done

escribir "cuota:five_hour.used_percentage"
salida="$("$FORMATOS" 2>/dev/null)"
comprobar "una clave renombrada deja en ok el resto de los chequeos" "1" "$(lineas_de_chequeo "$salida" | grep -c 'formato desconocido')"

escribir "sin-conteo"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "turn_context sin ningún token_count sale con 1" "1" "$codigo"
contiene "turn_context sin ningún token_count nombra el evento que falta" "$salida" "  token_count: formato desconocido: falta event_msg.token_count"

escribir ""
rm -rf "$CODEX/sessions/2026/01/03" "$CODEX/sessions/2026/01/02"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "sin sesión hija de revisión sale con 0" "0" "$codigo"
comprobar "sin sesión hija de revisión su session_meta dice sin datos" "  sesión hija de revisión · session_meta: sin datos" \
  "$(printf '%s\n' "$salida" | grep 'hija de revisión · session_meta')"
comprobar "sin sesión hija de revisión su token_count dice sin datos" "  sesión hija de revisión · token_count: sin datos" \
  "$(printf '%s\n' "$salida" | grep 'hija de revisión · token_count')"
comprobar "sin sesión hija de revisión el resto sigue en ok" "" "$(lineas_de_chequeo "$salida" | grep -v 'hija de revisión' | grep -v ': ok$')"

rm -rf "$CLAUDE" "$CODEX"
mkdir -p "$CLAUDE" "$CODEX"
echo '{}' >"$CODEX/auth.json"
salida="$("$FORMATOS" 2>"$TMP/error")"
codigo=$?
comprobar "sin archivos sale con 0" "0" "$codigo"
comprobar "sin archivos todas las líneas dicen sin datos" "" "$(lineas_de_chequeo "$salida" | grep -v ': sin datos$')"
comprobar "sin archivos hay las mismas líneas de chequeo" "8" "$(lineas_de_chequeo "$salida" | wc -l | tr -d ' ')"

rm -rf "$CODEX"
salida="$("$FORMATOS" 2>/dev/null)"
codigo=$?
comprobar "sin cuentas de Codex sale con 0" "0" "$codigo"
contiene "sin cuentas de Codex lo dice" "$salida" "Codex · sin cuentas con sesión iniciada"

SOLO_LO_BASICO="$TMP/basico"
mkdir -p "$SOLO_LO_BASICO"
ln -s "$(command -v python3)" "$SOLO_LO_BASICO/python3"
ln -s "$(command -v git)" "$SOLO_LO_BASICO/git"
salida="$(env PATH="$SOLO_LO_BASICO:/usr/bin:/bin" "$FORMATOS" 2>/dev/null)"
if ! env PATH="$SOLO_LO_BASICO:/usr/bin:/bin" sh -c 'command -v claude >/dev/null || command -v codex >/dev/null'; then
  contiene "sin claude instalado lo dice" "$salida" "claude: no instalado"
  contiene "sin codex instalado lo dice" "$salida" "codex: no instalado"
fi

comprobar "con argumentos es un error de uso" "64" "$("$FORMATOS" --algo >/dev/null 2>&1; echo $?)"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
