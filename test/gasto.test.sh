#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
GASTO="$AQUI/plugin/bin/orquesta-gasto"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
unset CLAUDE_CONFIG_DIR
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
mkdir -p "$HOME"

CUENTA1="$HOME/.claude"
CUENTA2="$HOME/.claude-cuenta2"
unset ORQUESTA_CUENTAS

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

hace_dias() {
  python3 -c "
import sys, datetime
d = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=float(sys.argv[1]))
print(d.strftime('%Y-%m-%dT%H:%M:%S.000Z'))" "$1"
}

linea() {
  local fecha="$1" pedido="$2" modelo="$3" entrada="$4" escrita="$5" leida="$6" salida="$7" bloque="${8:-0}"
  printf '{"type":"assistant","timestamp":"%s","requestId":"%s","apiBlockIndex":%s,"message":{"id":"msg_%s","model":"%s","usage":{"input_tokens":%s,"cache_creation_input_tokens":%s,"cache_read_input_tokens":%s,"output_tokens":%s,"service_tier":"standard"}}}\n' \
    "$fecha" "$pedido" "$bloque" "$pedido" "$modelo" "$entrada" "$escrita" "$leida" "$salida"
}

json_de() {
  python3 -c "
import json, sys
d = json.load(sys.stdin)
print(eval(sys.argv[1], {'d': d}))" "$1"
}

HOY="$(hace_dias 0.1)"
AYER="$(hace_dias 1)"
HACE_DIEZ="$(hace_dias 10)"

PROYECTO_A="$CUENTA1/projects/-work-alfa"
PROYECTO_B="$CUENTA1/projects/-work-beta"
mkdir -p "$PROYECTO_A/sesion1/subagents" "$PROYECTO_B"

{
  linea "$HOY" req1 modelo-grande 2 100 1000 50 0
  linea "$HOY" req1 modelo-grande 2 100 1000 50 1
  linea "$HOY" req1 modelo-grande 2 100 1000 50 2
  linea "$AYER" req2 modelo-chico 1 10 20 5
  echo 'esto no es json {{{'
  echo '{"type":"user","message":{"content":"hola"}}'
  linea "$HACE_DIEZ" req_viejo modelo-grande 999 999 999 999
  echo '{"type":"assistant","timestamp":"nunca","message":{"model":"x","usage":{}}}'
} >"$PROYECTO_A/sesion1.jsonl"

{
  linea "$HOY" sub1 modelo-chico 3 30 300 7
  linea "$HOY" sub2 modelo-chico 4 40 400 8
} >"$PROYECTO_A/sesion1/subagents/agent-a1.jsonl"
echo '{"agentType":"Explore"}' >"$PROYECTO_A/sesion1/subagents/agent-a1.meta.json"

linea "$HOY" sub3 modelo-grande 5 50 500 9 >"$PROYECTO_A/sesion1/subagents/agent-a2.jsonl"
echo '{}' >"$PROYECTO_A/sesion1/subagents/agent-a2.meta.json"

linea "$HOY" sub4 modelo-grande 6 60 600 10 >"$PROYECTO_A/sesion1/subagents/agent-a3.jsonl"

linea "$HOY" req3 modelo-grande 20 200 2000 100 >"$PROYECTO_B/sesion2.jsonl"

mkdir -p "$CUENTA2/projects/-work-alfa"
linea "$HOY" req4 modelo-grande 1 1 1 1 >"$CUENTA2/projects/-work-alfa/sesion3.jsonl"

salida="$("$GASTO" --desde 7d --json)"
comprobar "cuenta actual: pedidos del director sin duplicar por bloques" 3 \
  "$(echo "$salida" | json_de "d['director']['total']['pedidos']")"
comprobar "cuenta actual: entrada del director" 23 \
  "$(echo "$salida" | json_de "d['director']['total']['entrada']")"
comprobar "el bloque repetido cuenta una sola vez" 1000 \
  "$(echo "$salida" | json_de "d['director']['modelos']['modelo-grande']['cache_leida'] - 2000")"
comprobar "una respuesta fuera de la fecha no cuenta" 3 \
  "$(echo "$salida" | json_de "d['director']['total']['pedidos']")"
comprobar "subagente con meta usa su tipo" 2 \
  "$(echo "$salida" | json_de "d['subagentes']['Explore']['total']['pedidos']")"
comprobar "subagentes con meta vacía o sin meta son subagente" 2 \
  "$(echo "$salida" | json_de "d['subagentes']['subagente']['total']['pedidos']")"
comprobar "el total suma director y subagentes" 7 \
  "$(echo "$salida" | json_de "d['total']['total']['pedidos']")"
comprobar "el total suma la salida" 189 \
  "$(echo "$salida" | json_de "d['total']['total']['salida']")"
comprobar "sin --todas no mira las otras cuentas" "cuenta1" \
  "$(echo "$salida" | json_de "','.join(d['cuentas'])")"

salida="$("$GASTO" --desde 7d --proyecto beta --json)"
comprobar "--proyecto filtra por subcadena del slug" 1 \
  "$(echo "$salida" | json_de "d['total']['total']['pedidos']")"

salida="$("$GASTO" --desde 30d --json)"
comprobar "--desde 30d incluye la respuesta de hace diez días" 8 \
  "$(echo "$salida" | json_de "d['total']['total']['pedidos']")"

FECHA_FUTURA="$(date -v+1d +%Y-%m-%d 2>/dev/null || date -d tomorrow +%Y-%m-%d)"
salida="$("$GASTO" --desde "$FECHA_FUTURA" --json)"
comprobar "--desde con fecha futura no deja nada" 0 \
  "$(echo "$salida" | json_de "d['total']['total']['pedidos']")"

FECHA_ANTIGUA="$(date -v-20d +%Y-%m-%d 2>/dev/null || date -d '20 days ago' +%Y-%m-%d)"
salida="$("$GASTO" --desde "$FECHA_ANTIGUA" --json)"
comprobar "--desde con fecha AAAA-MM-DD" 8 \
  "$(echo "$salida" | json_de "d['total']['total']['pedidos']")"

salida="$("$GASTO" --desde 7d --todas --json)"
comprobar "--todas suma las demás cuentas" 8 \
  "$(echo "$salida" | json_de "d['total']['total']['pedidos']")"
comprobar "--todas lista las etiquetas" "cuenta1,cuenta2" \
  "$(echo "$salida" | json_de "','.join(d['cuentas'])")"

export CLAUDE_CONFIG_DIR="$CUENTA2"
salida="$("$GASTO" --desde 7d --json)"
comprobar "CLAUDE_CONFIG_DIR elige la cuenta actual" 1 \
  "$(echo "$salida" | json_de "d['total']['total']['pedidos']")"
unset CLAUDE_CONFIG_DIR

texto="$("$GASTO" --desde 7d)"
comprobar "la tabla trae la sección del director" "director" "$(echo "$texto" | grep -x director)"
comprobar "la tabla trae la sección del tipo de subagente" "subagentes · Explore" \
  "$(echo "$texto" | grep -x 'subagentes · Explore')"
comprobar "la tabla muestra el modelo con sus pedidos" "1" \
  "$(echo "$texto" | grep modelo-chico | head -1 | awk '{print $2}')"

"$GASTO" --desde nunca >/dev/null 2>&1
comprobar "--desde inválido es error de uso" 64 $?
"$GASTO" --otra >/dev/null 2>&1
comprobar "opción desconocida es error de uso" 64 $?

CLAUDE_CONFIG_DIR="$TMP/vacia" "$GASTO" --desde 7d >/dev/null 2>&1
comprobar "cuenta sin conversaciones no falla" 0 $?

comprobar "sin respuestas desconocidas el JSON no trae la clave formato" "False" \
  "$("$GASTO" --desde 7d --json | json_de "'formato' in d")"
comprobar "sin respuestas desconocidas el texto no trae aviso" "0" "$("$GASTO" --desde 7d | grep -c '^Aviso')"

linea_sin_entrada() {
  local fecha="$1" pedido="$2" bloque="${3:-0}"
  printf '{"type":"assistant","timestamp":"%s","requestId":"%s","apiBlockIndex":%s,"message":{"id":"msg_%s","model":"modelo-grande","usage":{"cache_creation_input_tokens":7,"cache_read_input_tokens":0,"output_tokens":5}}}\n' \
    "$fecha" "$pedido" "$bloque" "$pedido"
}

PARCIAL="$TMP/formato-parcial"
mkdir -p "$PARCIAL/projects/-work-gamma/sesion/subagents"
{
  linea "$HOY" bueno modelo-grande 5 50 500 9 0
  linea_sin_entrada "$HOY" malo 0
  linea_sin_entrada "$HOY" malo 1
} >"$PARCIAL/projects/-work-gamma/sesion1.jsonl"
linea_sin_entrada "$HOY" sub-malo >"$PARCIAL/projects/-work-gamma/sesion/subagents/agent-g1.jsonl"
echo '{"agentType":"Explore"}' >"$PARCIAL/projects/-work-gamma/sesion/subagents/agent-g1.meta.json"

salida="$(CLAUDE_CONFIG_DIR="$PARCIAL" "$GASTO" --desde 7d --json)"
comprobar "las respuestas sin input_tokens no se suman como si fueran cero: el director cuenta solo la buena" 1 \
  "$(echo "$salida" | json_de "d['director']['total']['pedidos']")"
comprobar "las respuestas sin input_tokens no suman sus otros tokens" 64 \
  "$(echo "$salida" | json_de "d['director']['total']['cache_escrita'] + d['director']['total']['entrada'] + d['director']['total']['salida']")"
comprobar "el JSON cuenta las respuestas desconocidas sin repetir los bloques de una misma" 2 \
  "$(echo "$salida" | json_de "d['formato']['total']['respuestas']")"
comprobar "el JSON dice qué clave falta" "['message.usage.input_tokens']" \
  "$(echo "$salida" | json_de "d['formato']['total']['falta']")"
comprobar "el JSON separa lo desconocido por rol" "1 1" \
  "$(echo "$salida" | json_de "str(d['formato']['por_rol']['director']['respuestas']) + ' ' + str(d['formato']['por_rol']['Explore']['respuestas'])")"
comprobar "un tipo de subagente con solo respuestas desconocidas aparece con cero pedidos" 0 \
  "$(echo "$salida" | json_de "d['subagentes']['Explore']['total']['pedidos']")"
texto="$(CLAUDE_CONFIG_DIR="$PARCIAL" "$GASTO" --desde 7d)"
comprobar "el texto avisa cuántas respuestas tienen formato desconocido y qué falta" \
  "Aviso: 2 respuestas con formato desconocido (falta message.usage.input_tokens) · revisa con orquesta-formatos" \
  "$(echo "$texto" | grep '^Aviso')"
comprobar "el grupo con solo respuestas desconocidas no dice sin uso" \
  "formato desconocido (falta message.usage.input_tokens) · revisa con orquesta-formatos" \
  "$(echo "$texto" | grep -A1 -x 'subagentes · Explore' | tail -n 1 | sed 's/^ *//')"
comprobar "el grupo con respuestas buenas y desconocidas sigue mostrando su tabla" "1" \
  "$(echo "$texto" | grep -A3 -x director | grep modelo-grande | head -1 | awk '{print $2}')"

TOTAL="$TMP/formato-total"
mkdir -p "$TOTAL/projects/-work-delta"
linea_sin_entrada "$HOY" solo-malo >"$TOTAL/projects/-work-delta/sesion1.jsonl"
texto="$(CLAUDE_CONFIG_DIR="$TOTAL" "$GASTO" --desde 7d)"
comprobar "si todas las respuestas del director son desconocidas no dice sin uso" \
  "formato desconocido (falta message.usage.input_tokens) · revisa con orquesta-formatos" \
  "$(echo "$texto" | grep -A1 -x director | tail -n 1 | sed 's/^ *//')"
comprobar "el total tampoco dice sin uso" "0" "$(echo "$texto" | grep -c 'sin uso')"
comprobar "con una sola respuesta el aviso va en singular" \
  "Aviso: 1 respuesta con formato desconocido (falta message.usage.input_tokens) · revisa con orquesta-formatos" \
  "$(echo "$texto" | grep '^Aviso')"
printf '{"type":"assistant","timestamp":"%s","requestId":"sin-usage","message":{"id":"msg_x","model":"modelo-grande"}}\n' "$HOY" >>"$TOTAL/projects/-work-delta/sesion1.jsonl"
comprobar "una respuesta sin message.usage también es formato desconocido y lo dice" \
  "Aviso: 2 respuestas con formato desconocido (falta message.usage.input_tokens, message.usage) · revisa con orquesta-formatos" \
  "$(CLAUDE_CONFIG_DIR="$TOTAL" "$GASTO" --desde 7d | grep '^Aviso')"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
