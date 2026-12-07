#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
EVALS="$AQUI/plugin/evals"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
cleanup() {
  chmod -R u+rwX "$TMP" 2>/dev/null
  rm -rf "$TMP"
}
trap cleanup EXIT
export PYTHONDONTWRITEBYTECODE=1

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
  local descripcion="$1" texto="$2" buscado="$3"
  if printf '%s\n' "$texto" | grep -qF -- "$buscado"; then
    echo "ok   $descripcion"
  else
    echo "FALLA $descripcion"
    echo "  falta: $buscado"
    fallos=$((fallos + 1))
  fi
}

existe() {
  [ -e "$1" ] && echo si || echo no
}

campo() {
  python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
print(eval(sys.argv[2], {"d": d}))' "$1" "$2"
}

# trazas.py

T="$TMP/trazas"
mkdir -p "$T"
crear_raiz() {
  local raiz="$1" duracion="$2" contexto="$3"
  mkdir -p "$raiz/out" "$raiz/config" "$raiz/sealed"
  {
    echo '{"type":"assistant","message":{"usage":{"input_tokens":10,"cache_creation_input_tokens":'"$contexto"',"cache_read_input_tokens":0}}}'
    echo '{"type":"result","duration_ms":1,"modelUsage":{"claude-opus-5-5":{"inputTokens":1}}}'
    echo '{"type":"assistant","message":{}}'
    echo '{"type":"result","duration_ms":'"$duracion"',"total_cost_usd":1.5,"modelUsage":{"claude-opus-5-5":{"inputTokens":100,"outputTokens":50,"cacheReadInputTokens":10,"cacheCreationInputTokens":5,"costUSD":1.2},"claude-haiku-5-5":{"inputTokens":7}}}'
  } >"$raiz/out/trace.jsonl"
  chmod 000 "$raiz/sealed"
  chmod 555 "$raiz"
}
crear_raiz "$T/e-AAAA" 4500 3200
crear_raiz "$T/e-BBBB" 9000 4990
mkdir -p "$T/fuera/out" "$T/e-CCCC/otro"
cp "$T/e-AAAA/out/trace.jsonl" "$T/fuera/out/trace.jsonl"
cp "$T/e-AAAA/out/trace.jsonl" "$T/e-CCCC/otro/trace.jsonl"

cat >"$T/resultados.json" <<JSON
{"cases":[
  {"name":"caso-a","arms":{
    "with":[{"tracePath":"$T/e-AAAA/out/trace.jsonl","costUsd":1},{"tracePath":"$T/e-BBBB/out/trace.jsonl","costUsd":2}],
    "without":[{"tracePath":"$T/fuera/out/trace.jsonl","costUsd":3},{"tracePath":"$T/no-existe/out/trace.jsonl","costUsd":4}]}},
  {"name":"caso-b","arms":{
    "with":[{"tracePath":"$T/e-CCCC/otro/trace.jsonl","costUsd":5}],
    "without":[{"costUsd":6}]}}
]}
JSON

salida="$(python3 "$EVALS/trazas.py" "$T/resultados.json" 2>&1)"
codigo=$?
comprobar "trazas: sale con 0" "0" "$codigo"
contiene "trazas: informa las corridas incorporadas" "$salida" "incorporado: 4"
contiene "trazas: informa las raíces borradas" "$salida" "borradas: 2"
comprobar "trazas: guarda durationMs de la última línea result" "4500" "$(campo "$T/resultados.json" 'd["cases"][0]["arms"]["with"][0]["durationMs"]')"
comprobar "trazas: guarda modelUsage tal cual" "100" "$(campo "$T/resultados.json" 'd["cases"][0]["arms"]["with"][1]["modelUsage"]["claude-opus-5-5"]["inputTokens"]')"
comprobar "trazas: guarda todos los modelos" "7" "$(campo "$T/resultados.json" 'd["cases"][0]["arms"]["with"][1]["modelUsage"]["claude-haiku-5-5"]["inputTokens"]')"
comprobar "trazas: una corrida sin traza queda como está" "False" "$(campo "$T/resultados.json" '"modelUsage" in d["cases"][0]["arms"]["without"][1]')"
comprobar "trazas: no cambia el resto de la corrida" "1" "$(campo "$T/resultados.json" 'd["cases"][0]["arms"]["with"][0]["costUsd"]')"
comprobar "trazas: guarda el contexto inicial" "3210" "$(campo "$T/resultados.json" 'd["cases"][0]["arms"]["with"][0]["contextoInicial"]')"
comprobar "trazas: guarda el contexto inicial de una traza que no se borra" "3210" "$(campo "$T/resultados.json" 'd["cases"][1]["arms"]["with"][0]["contextoInicial"]')"
comprobar "trazas: borra la raíz e-AAAA" "no" "$(existe "$T/e-AAAA")"
comprobar "trazas: borra la raíz e-BBBB" "no" "$(existe "$T/e-BBBB")"
comprobar "trazas: no borra una traza fuera de una raíz e-" "si" "$(existe "$T/fuera/out/trace.jsonl")"
comprobar "trazas: no borra una raíz sin out/trace.jsonl" "si" "$(existe "$T/e-CCCC/otro/trace.jsonl")"

contexto="$(python3 "$EVALS/resumen.py" "$T/resultados.json")"
contiene "resumen: con la raíz borrada sigue mostrando el contexto" "$contexto" "| caso-a | 4105 | 3210 | +895 |"
contiene "resumen: el contexto sale con una sola traza" "$contexto" "| caso-b | 3210 | - | - |"

mkdir -p "$T/real/out" "$T/e-DDDD" "$T/e-EEEE/out"
cp "$T/fuera/out/trace.jsonl" "$T/real/out/trace.jsonl"
cp "$T/fuera/out/trace.jsonl" "$T/real/otra.jsonl"
ln -s "$T/real/out" "$T/e-DDDD/out"
ln -s "$T/real/otra.jsonl" "$T/e-EEEE/out/trace.jsonl"
cat >"$T/enlaces.json" <<JSON
{"cases":[{"name":"caso-c","arms":{"with":[
  {"tracePath":"$T/e-DDDD/out/trace.jsonl"},{"tracePath":"$T/e-EEEE/out/trace.jsonl"}]}}]}
JSON
chmod 640 "$T/enlaces.json"
python3 "$EVALS/trazas.py" "$T/enlaces.json" >/dev/null 2>&1
comprobar "trazas: no borra una raíz cuyo out es un enlace" "si" "$(existe "$T/e-DDDD")"
comprobar "trazas: no borra lo que apunta el enlace de out" "si" "$(existe "$T/real/out/trace.jsonl")"
comprobar "trazas: no borra una raíz cuya traza es un enlace" "si" "$(existe "$T/e-EEEE")"
comprobar "trazas: no borra el destino del enlace de la traza" "si" "$(existe "$T/real/otra.jsonl")"
comprobar "trazas: conserva los permisos del JSON" "640" "$(python3 -c 'import os, sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777)[2:])' "$T/enlaces.json")"
comprobar "trazas: no deja temporales junto al JSON" "0" "$(ls -A "$T" | grep -c '^\.trazas-')"

# resumen.py

R="$TMP/resumen"
mkdir -p "$R"
cat >"$R/a.json" <<'JSON'
{"cases":[
  {"name":"ahorro-a","graders":[{"name":"g","type":"regex","config":{"arm":"both"}}],"arms":{
    "with":[
      {"costUsd":1.2,"judgeCostUsd":0.2,"durationSeconds":100,"score":1,"graders":[{"name":"g","passed":true}],
       "modelUsage":{"claude-opus-5-5":{"inputTokens":1000,"outputTokens":1000,"cacheReadInputTokens":8000,"cacheCreationInputTokens":0},"claude-sonnet-5-5":{"inputTokens":2000}}},
      {"costUsd":2.2,"judgeCostUsd":0.2,"durationSeconds":200,"score":0,"graders":[{"name":"g","passed":false}],
       "modelUsage":{"claude-opus-5-5":{"inputTokens":20000}}}],
    "without":[
      {"costUsd":4.0,"durationSeconds":400,"score":0,"graders":[{"name":"g","passed":false}],
       "modelUsage":{"claude-opus-5-5":{"inputTokens":40000}}}]}},
  {"name":"ahorro-b","graders":[{"name":"g","type":"regex","config":{"arm":"both"}}],"arms":{
    "with":[
      {"costUsd":1.5,"judgeCostUsd":0.5,"durationSeconds":50,"score":1,"graders":[{"name":"g","passed":true}],
       "modelUsage":{"claude-sonnet-5-5":{"outputTokens":2000,"cacheCreationInputTokens":3000},"claude-haiku-5-5":{"inputTokens":1000}}}],
    "without":[
      {"costUsd":2.0,"durationSeconds":100,"score":1,"graders":[{"name":"g","passed":true}]}]}},
  {"name":"ahorro-c","graders":[{"name":"g","type":"regex","config":{"arm":"both"}}],"arms":{
    "with":[
      {"costUsd":9.0,"durationSeconds":900,"score":1,"graders":[{"name":"g","passed":true}],
       "modelUsage":{"claude-opus-5-5":{"inputTokens":90000}}}]}},
  {"name":"commit-x","graders":[{"name":"idioma-de-la-respuesta","type":"llm","config":{"arm":"both"}}],"arms":{
    "with":[
      {"costUsd":1,"score":1,"graders":[{"name":"idioma-de-la-respuesta","passed":true}]},
      {"costUsd":1,"score":0,"graders":[{"name":"idioma-de-la-respuesta","passed":false}]}],
    "without":[
      {"costUsd":1,"score":1,"graders":[{"name":"idioma-de-la-respuesta","passed":true}]}]}},
  {"name":"commit-y","graders":[{"name":"idioma-de-la-respuesta","type":"llm","config":{"arm":"both"}}],"arms":{
    "with":[
      {"costUsd":1,"score":1,"graders":[{"name":"idioma-de-la-respuesta","passed":true}]}]}}
]}
JSON
sed 's/"durationSeconds":100,/"durationSeconds":101,/' "$R/a.json" >"$R/b.json"

uno="$(python3 "$EVALS/resumen.py" "$R/a.json")"
contiene "resumen: conserva la sección por caso" "$uno" "## Por caso"
contiene "resumen: conserva los totales" "$uno" "## Totales"
contiene "resumen: sección de ahorro" "$uno" "## Ahorro"
contiene "resumen: ahorro-a con plugin" "$uno" "| ahorro-a | con plugin | 1/2 | 1.50 (1.00–2.00) | 150 (100–200) | 15 (10–20) | 1 (0–2) | 0 (0–0) |"
contiene "resumen: ahorro-a sin plugin" "$uno" "| ahorro-a | sin plugin | 0/1 | 4.00 | 400 | 40 | 0 | 0 |"
contiene "resumen: ahorro-b con plugin suma entrada, salida y caché" "$uno" "| ahorro-b | con plugin | 1/1 | 1.00 | 50 | 0 | 5 | 1 |"
contiene "resumen: sin modelUsage muestra el guion" "$uno" "| ahorro-b | sin plugin | 1/1 | 2.00 | 100 | — | — | — |"
contiene "resumen: total con plugin" "$uno" "| **Total** | con plugin | 2/3 | 2.50 | 200 | 15 | 6 | 1 |"
contiene "resumen: total sin plugin" "$uno" "| **Total** | sin plugin | 1/2 | 6.00 | 500 | 40 | 0 | 0 |"
contiene "resumen: diferencia entre brazos" "$uno" "Con plugin frente a sin plugin: costo -58 %, duración -60 %."
contiene "resumen: un caso en un solo brazo se lista" "$uno" "| ahorro-c | con plugin | 1/1 | 9.00 | 900 | 90 | 0 | 0 |"
contiene "resumen: avisa del caso que queda fuera del total" "$uno" "por tener corridas en un solo brazo: ahorro-c."
contiene "resumen: sección de idioma" "$uno" "## Idioma"
contiene "resumen: el grader de idioma por caso" "$uno" "| commit-x | idioma-de-la-respuesta | 1/2 |"
contiene "resumen: total del grader de idioma" "$uno" "| **Total** | idioma-de-la-respuesta | 2/3 |"
comprobar "resumen: sin el puntaje de todo el caso" "0" "$(printf '%s\n' "$uno" | grep -c 'Puntaje medio')"
comprobar "resumen: el caso que no es de ahorro no sale en la tabla de ahorro" "0" "$(printf '%s\n' "$uno" | grep -c '^| commit-x | con plugin | [0-9]*/[0-9]* | [0-9]')"

dos="$(python3 "$EVALS/resumen.py" "$R/a.json" "$R/b.json")"
contiene "resumen con dos archivos: ahorro de la base" "$dos" "## Ahorro: a.json"
contiene "resumen con dos archivos: ahorro del segundo" "$dos" "## Ahorro: b.json"
contiene "resumen con dos archivos: idioma de la base" "$dos" "## Idioma: a.json"
contiene "resumen con dos archivos: idioma del segundo" "$dos" "## Idioma: b.json"
contiene "resumen con dos archivos: sigue la comparación" "$dos" "## Por caso, antes y después"
comprobar "resumen con dos archivos: la base va antes que el segundo" "si" "$(printf '%s\n' "$dos" | grep -n '^## Ahorro' | head -2 | tr '\n' ' ' | grep -q 'a.json.*b.json' && echo si || echo no)"
comprobar "resumen con dos archivos: las secciones nuevas van al final" "Idioma: b.json" "$(printf '%s\n' "$dos" | grep '^## ' | tail -1 | sed 's/^## //')"

# idiomas.py

I="$TMP/idiomas"
mkdir -p "$I/origen/.claude-plugin" "$I/origen/evals/_idiomas/en" "$I/origen/evals/caso-uno/graders" \
  "$I/origen/evals/caso-dos/graders" "$I/origen/evals/caso-tres" "$I/origen/evals/results/x" "$I/origen/evals/__pycache__"
echo '{}' >"$I/origen/.claude-plugin/plugin.json"
cp "$EVALS/_idiomas/ajuste.txt" "$I/origen/evals/_idiomas/ajuste.txt"
printf 'Fix the thing. Do not commit.\n' >"$I/origen/evals/_idiomas/en/caso-uno.md"
printf 'Fix the other thing.\n' >"$I/origen/evals/_idiomas/en/caso-dos.md"
printf -- '---\nname: caso-uno\nruns: 1\ntags: [x]\n---\nArregla la cosa. No hagas commit.\n' >"$I/origen/evals/caso-uno/prompt.md"
printf -- '---\ntype: tool_used\ntool: Edit\n---\n' >"$I/origen/evals/caso-uno/graders/edita.md"
printf -- '---\nname: caso-dos\nappend_system_prompt: |\n  Texto propio.\n---\nArregla la otra cosa.\n' >"$I/origen/evals/caso-dos/prompt.md"
printf -- '---\nname: caso-tres\nruns: 1\n---\nSin traducción.\n' >"$I/origen/evals/caso-tres/prompt.md"
echo x >"$I/origen/evals/results/x/dato.json"
echo x >"$I/origen/evals/__pycache__/m.pyc"
cp "$I/origen/evals/caso-dos/prompt.md" "$I/dos-original.md"
cp "$I/origen/evals/caso-tres/prompt.md" "$I/tres-original.md"
cp "$I/origen/evals/caso-uno/prompt.md" "$I/uno-original.md"

ruta="$(python3 "$EVALS/idiomas.py" preparar --idioma en --ajuste --origen "$I/origen" --destino "$I/en")"
comprobar "idiomas: imprime la ruta de la copia" "$I/en/plugin" "$ruta"
E="$ruta/evals"
comprobar "idiomas: reemplaza el cuerpo con la traducción" "Fix the thing. Do not commit." "$(tail -1 "$E/caso-uno/prompt.md")"
contiene "idiomas: conserva el frontmatter" "$(cat "$E/caso-uno/prompt.md")" "tags: [x]"
contiene "idiomas: agrega el ajuste como bloque literal" "$(cat "$E/caso-uno/prompt.md")" "append_system_prompt: |"
contiene "idiomas: el ajuste nombra el idioma" "$(cat "$E/caso-uno/prompt.md")" "  Always respond in English. Use English for all explanations"
comprobar "idiomas: el ajuste no deja marcas sin reemplazar" "0" "$(grep -c '{IDIOMA}' "$E/caso-uno/prompt.md")"
comprobar "idiomas: agrega el grader de idioma" "si" "$(existe "$E/caso-uno/graders/idioma-de-la-respuesta.md")"
contiene "idiomas: el grader es un juez sobre el último mensaje" "$(cat "$E/caso-uno/graders/idioma-de-la-respuesta.md")" "focus: last_message"
contiene "idiomas: el grader puntúa en los dos brazos" "$(cat "$E/caso-uno/graders/idioma-de-la-respuesta.md")" "arm: both"
contiene "idiomas: la rúbrica pide el idioma elegido" "$(cat "$E/caso-uno/graders/idioma-de-la-respuesta.md")" "written in English"
comprobar "idiomas: conserva los graders del caso" "si" "$(existe "$E/caso-uno/graders/edita.md")"
comprobar "idiomas: no toca el caso con preparación propia" "" "$(diff "$E/caso-dos/prompt.md" "$I/dos-original.md")"
comprobar "idiomas: no agrega grader al caso con preparación propia" "no" "$(existe "$E/caso-dos/graders/idioma-de-la-respuesta.md")"
comprobar "idiomas: sin traducción deja el caso sin tocar" "" "$(diff "$E/caso-tres/prompt.md" "$I/tres-original.md")"
comprobar "idiomas: sin traducción no agrega grader" "no" "$(existe "$E/caso-tres/graders/idioma-de-la-respuesta.md")"
comprobar "idiomas: no copia results" "no" "$(existe "$E/results")"
comprobar "idiomas: no copia __pycache__" "no" "$(existe "$E/__pycache__")"
comprobar "idiomas: copia el resto del plugin" "si" "$(existe "$ruta/.claude-plugin/plugin.json")"
comprobar "idiomas: no modifica el origen" "" "$(diff "$I/origen/evals/caso-uno/prompt.md" "$I/uno-original.md")"

ruta_es="$(python3 "$EVALS/idiomas.py" preparar --idioma es --origen "$I/origen" --destino "$I/es")"
E="$ruta_es/evals"
comprobar "idiomas es: los prompts no cambian" "" "$(diff "$E/caso-uno/prompt.md" "$I/uno-original.md")"
comprobar "idiomas es: agrega el grader" "si" "$(existe "$E/caso-uno/graders/idioma-de-la-respuesta.md")"
contiene "idiomas es: la rúbrica pide español" "$(cat "$E/caso-uno/graders/idioma-de-la-respuesta.md")" "written in Spanish"

ruta_aj="$(python3 "$EVALS/idiomas.py" preparar --idioma es --ajuste --origen "$I/origen" --destino "$I/aj")"
contiene "idiomas es con ajuste: el ajuste dice Spanish" "$(cat "$ruta_aj/evals/caso-uno/prompt.md")" "  Always respond in Spanish."
comprobar "idiomas es con ajuste: el cuerpo no cambia" "Arregla la cosa. No hagas commit." "$(tail -1 "$ruta_aj/evals/caso-uno/prompt.md")"

# correr.sh

comprobar "correr: sin --json sale con 64" "64" "$(bash "$EVALS/correr.sh" --runs 1 >/dev/null 2>&1; echo $?)"
comprobar "correr: --ajuste sin --idioma sale con 64" "64" "$(bash "$EVALS/correr.sh" --ajuste --json "$TMP/x.json" >/dev/null 2>&1; echo $?)"
comprobar "correr: un --idioma desconocido sale con 64" "64" "$(bash "$EVALS/correr.sh" --idioma fr --json "$TMP/x.json" >/dev/null 2>&1; echo $?)"

for args in "--json" "--json --runs 1" "--json=" "--json=--runs" "--idioma" "--idioma --ajuste" "--idioma=" "--idioma=--ajuste"; do
  comprobar "correr: «${args}» sale con 64" "64" "$(bash "$EVALS/correr.sh" --json "$TMP/x.json" $args >/dev/null 2>&1; echo $?)"
done

for f in "$EVALS/correr.sh" "$EVALS"/*/scaffold.sh "$EVALS/_comun/repo.sh"; do
  comprobar "bash -n $(basename "$(dirname "$f")")/$(basename "$f")" "0" "$(bash -n "$f" >/dev/null 2>&1; echo $?)"
done
for f in "$EVALS"/*.py; do
  comprobar "py_compile $(basename "$f")" "0" "$(python3 -c 'import sys; compile(open(sys.argv[1]).read(), sys.argv[1], "exec")' "$f" >/dev/null 2>&1; echo $?)"
done

echo
if [ "$fallos" -eq 0 ]; then
  echo "todo bien"
  exit 0
fi
echo "$fallos fallas"
exit 1
