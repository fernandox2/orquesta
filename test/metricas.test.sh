#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
METRICAS="$AQUI/plugin/bin/orquesta-metricas"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
unset CLAUDE_CONFIG_DIR
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL="$TMP/gitconfig-global"
export GIT_CONFIG_SYSTEM=/dev/null
export ORQUESTA_DATOS="$TMP/datos"
export ORQUESTA_CUENTAS="$TMP/cuenta-a:$TMP/cuenta-b"
mkdir -p "$HOME"
: >"$GIT_CONFIG_GLOBAL"

BIN_FALSO="$TMP/bin-falso"
mkdir -p "$BIN_FALSO"
cat >"$BIN_FALSO/gh" <<'FALSO'
#!/bin/bash
echo "$*" >>"$FALSO_GH_REGISTRO"
[ "${FALSO_GH_FALLA:-0}" = 1 ] && exit 1
case "$1 $2" in
  "pr view") echo '{"number":12,"url":"https://ejemplo.test/pull/12"}' ;;
  "run list") cat "$FALSO_GH_CORRIDAS" ;;
esac
FALSO
chmod +x "$BIN_FALSO/gh"
export PATH="$BIN_FALSO:$PATH"
export FALSO_GH_REGISTRO="$TMP/gh-registro"
export FALSO_GH_CORRIDAS="$TMP/corridas.json"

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

ultimo_evento() {
  python3 -c '
import json, sys
eventos = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
elegidos = [e for e in eventos if e["evento"] == sys.argv[2]]
print(eval(sys.argv[3], {"e": elegidos[-1]}))' "$ORQUESTA_DATOS/metricas.jsonl" "$1" "$2"
}

contar_eventos() {
  python3 -c '
import json, sys
print(sum(1 for l in open(sys.argv[1]) if l.strip() and json.loads(l)["evento"] == sys.argv[2]))' \
    "$ORQUESTA_DATOS/metricas.jsonl" "$1"
}

REPO="$TMP/repo"
git init -q -b main "$REPO"
GIT="git -C $REPO -c user.name=t -c user.email=t@t"
$GIT commit -q --allow-empty -m inicial

nueva_tarea() {
  $GIT worktree add -q "$TMP/$1" -b "feat/$1"
}

nueva_tarea tarea-v
ejecutar_en_tarea() {
  (cd "$TMP/tarea-v" && "$METRICAS" "$@")
}

ejecutar_en_tarea verificar -- sh -c 'exit 3' 2>/dev/null
comprobar "verificar devuelve el código del comando (3)" "3" "$?"
ejecutar_en_tarea verificar -- true
comprobar "verificar devuelve 0 cuando el comando pasa" "0" "$?"
comprobar "evento de verificación fallida" "verificacion|sh -c 'exit 3'|3|False|1|$TMP/tarea-v|$TMP/tarea-v|feat/tarea-v" \
  "$(python3 -c '
import json, sys
e = [json.loads(l) for l in open(sys.argv[1])][0]
print("|".join(str(x) for x in (e["evento"], e["comando"], e["codigo"], e["ok"], e["intento"], e["tarea"], e["worktree"], e["rama"])))' "$ORQUESTA_DATOS/metricas.jsonl")"
comprobar "el evento lleva versión, hora y repo" "1|True|$TMP/repo" \
  "$(python3 -c '
import json, sys
e = [json.loads(l) for l in open(sys.argv[1])][1]
print(e["v"], e["ts"].endswith("Z") and len(e["ts"]) == 20, e["repo"], sep="|")' "$ORQUESTA_DATOS/metricas.jsonl")"
ejecutar_en_tarea verificar -- sh -c 'exit 3' 2>/dev/null
comprobar "el intento sube con el mismo comando" "2" "$(ultimo_evento verificacion 'e["intento"]')"
ejecutar_en_tarea verificar -- true
comprobar "el primer comando sube a intento 2 aunque haya corrido otro en medio" "2" "$(ultimo_evento verificacion 'e["intento"]')"
ejecutar_en_tarea verificar -- true >/dev/null
ejecutar_en_tarea verificar -- comando-que-no-existe-xyz 2>/dev/null
comprobar "comando inexistente devuelve 127" "127" "$?"
comprobar "comando inexistente queda registrado con ok false" "127|False" "$(ultimo_evento verificacion 'str(e["codigo"]) + "|" + str(e["ok"])')"
comprobar "verificar sin comando es error de uso" "64" "$(ejecutar_en_tarea verificar >/dev/null 2>&1; echo $?)"

nueva_tarea tarea-w
antes="$(wc -l <"$ORQUESTA_DATOS/metricas.jsonl" | tr -d ' ')"
salida_fuera="$(cd "$TMP" && "$METRICAS" verificar -- sh -c 'echo hola; exit 5' 2>"$TMP/stderr-fuera")"
codigo_fuera=$?
comprobar "fuera de un repo corre igual con la salida heredada y su código" "hola|5" "$salida_fuera|$codigo_fuera"
comprobar "fuera de un repo avisa que no registra" "si" "$(grep -q 'no se registra' "$TMP/stderr-fuera" && echo si || echo no)"
comprobar "fuera de un repo no agrega eventos" "$antes" "$(wc -l <"$ORQUESTA_DATOS/metricas.jsonl" | tr -d ' ')"

cerrar_en() {
  (cd "$1" && shift && "$METRICAS" cerrar "$@")
}

: >"$FALSO_GH_REGISTRO"
cat >"$FALSO_GH_CORRIDAS" <<'JSON'
[
  {"headSha": "zzz", "conclusion": "", "status": "in_progress", "createdAt": "2026-01-01T09:00:00Z"},
  {"headSha": "bbb", "conclusion": "success", "status": "completed", "createdAt": "2026-01-01T11:00:00Z"},
  {"headSha": "aaa", "conclusion": "success", "status": "completed", "createdAt": "2026-01-01T10:05:00Z"},
  {"headSha": "aaa", "conclusion": "failure", "status": "completed", "createdAt": "2026-01-01T10:00:00Z"}
]
JSON
salida="$(cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet --rondas 2 --hallazgos 1)"
comprobar "cerrar con la primera cabeza fallida: ci false" "False" "$(ultimo_evento cierre 'e["ci_primer_intento"]')"
comprobar "cerrar guarda el PR" "12|https://ejemplo.test/pull/12" "$(ultimo_evento cierre 'str(e["pr"]["numero"]) + "|" + e["pr"]["url"]')"
comprobar "cerrar guarda clase, implementador, rondas y hallazgos" "normal|sonnet|2|1|None" \
  "$(ultimo_evento cierre '"|".join(str(e[c]) for c in ("clase","implementador","rondas","hallazgos","comparacion"))')"
comprobar "cerrar imprime un resumen" "si" "$(printf '%s' "$salida" | grep -q 'cierre registrado: tarea-v · clase normal · sonnet' && echo si || echo no)"
comprobar "cerrar consulta las corridas de la rama de la tarea" "si" "$(grep -q 'run list --branch feat/tarea-v' "$FALSO_GH_REGISTRO" && echo si || echo no)"

cat >"$FALSO_GH_CORRIDAS" <<'JSON'
[
  {"headSha": "aaa", "conclusion": "skipped", "status": "completed", "createdAt": "2026-01-01T10:00:00Z"},
  {"headSha": "aaa", "conclusion": "success", "status": "completed", "createdAt": "2026-01-01T10:01:00Z"},
  {"headSha": "bbb", "conclusion": "failure", "status": "completed", "createdAt": "2026-01-01T12:00:00Z"}
]
JSON
cerrar_en "$TMP/tarea-v" --clase mecánico --implementador director >/dev/null
comprobar "todo verde en la primera cabeza: ci true" "True" "$(ultimo_evento cierre 'e["ci_primer_intento"]')"
comprobar "la clase con tilde se guarda sin ella" "mecanico" "$(ultimo_evento cierre 'e["clase"]')"
comprobar "sin rondas y sin Codex: null" "None" "$(ultimo_evento cierre 'e["rondas"]')"

FALSO_GH_FALLA=1 cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet >/dev/null
comprobar "gh que falla deja PR y CI en null" "None|None" "$(ultimo_evento cierre 'str(e["pr"]) + "|" + str(e["ci_primer_intento"])')"

: >"$FALSO_GH_REGISTRO"
cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet --sin-ci >/dev/null
comprobar "--sin-ci no llama a gh y deja null" "None|None|0" \
  "$(ultimo_evento cierre 'str(e["pr"]) + "|" + str(e["ci_primer_intento"])')|$(wc -l <"$FALSO_GH_REGISTRO" | tr -d ' ')"

cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet --hallazgos 1 --hallazgos-revisor 2 --sin-ci >"$TMP/cierre-revisor"
comprobar "cerrar guarda los hallazgos del revisor" "2" "$(ultimo_evento cierre 'e["hallazgos_revisor"]')"
comprobar "cerrar muestra los hallazgos del revisor" "si" "$(grep -q 'hallazgos 1 · hallazgos del revisor 2 ·' "$TMP/cierre-revisor" && echo si || echo no)"
cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet --hallazgos-revisor 0 --sin-ci >/dev/null
comprobar "cero hallazgos del revisor se guarda como 0" "0" "$(ultimo_evento cierre 'e["hallazgos_revisor"]')"
cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet --sin-ci >"$TMP/cierre-sin-revisor"
comprobar "sin --hallazgos-revisor queda null" "None" "$(ultimo_evento cierre 'e["hallazgos_revisor"]')"
comprobar "sin --hallazgos-revisor el resumen muestra el guion" "si" "$(grep -q 'hallazgos del revisor — ·' "$TMP/cierre-sin-revisor" && echo si || echo no)"
comprobar "--hallazgos-revisor no numérico es error de uso" "64" \
  "$(cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet --hallazgos-revisor muchos >/dev/null 2>&1; echo $?)"
comprobar "cerrar con clase inválida es error de uso" "64" "$(cerrar_en "$TMP/tarea-v" --clase rara --implementador sonnet >/dev/null 2>&1; echo $?)"
comprobar "cerrar sin implementador es error de uso" "64" "$(cerrar_en "$TMP/tarea-v" --clase normal >/dev/null 2>&1; echo $?)"
comprobar "--ganador sin hallazgos por brazo es error de uso" "64" \
  "$(cerrar_en "$TMP/tarea-v" --clase normal --implementador sonnet --ganador codex >/dev/null 2>&1; echo $?)"

TAREA_R="$TMP/tarea-r"
nueva_tarea tarea-r
python3 - "$ORQUESTA_DATOS/metricas.jsonl" "$TAREA_R" <<'PY'
import json, sys
with open(sys.argv[1], "a") as archivo:
    for ronda, worktree in ((1, sys.argv[2]), (2, sys.argv[2]), (3, sys.argv[2]), (1, sys.argv[2] + "--codex")):
        archivo.write(json.dumps({"v": 1, "ts": "2026-01-01T00:00:00Z", "evento": "codex", "tarea": sys.argv[2],
                                  "worktree": worktree, "ronda": ronda}) + "\n")
PY
cerrar_en "$TAREA_R" --clase dificil --implementador codex --sin-ci >/dev/null
comprobar "rondas automáticas de Codex: corridas del worktree de la tarea menos 1" "2" "$(ultimo_evento cierre 'e["rondas"]')"
cerrar_en "$TAREA_R" --clase dificil --implementador codex --rondas 5 --sin-ci >/dev/null
comprobar "--rondas manda sobre lo automático" "5" "$(ultimo_evento cierre 'e["rondas"]')"

TAREA_C="$TMP/tarea-c"
nueva_tarea tarea-c
$GIT worktree add -q --detach "$TAREA_C--codex" HEAD
$GIT worktree lock --reason orquesta-comparacion "$TAREA_C--codex"
git config --global orquesta.comparar 2
cerrar_en "$TAREA_C" --clase normal --implementador codex --hallazgos 0 --ganador codex --hallazgos-sonnet 3 --hallazgos-codex 0 --sin-ci >/dev/null
comprobar "la comparación queda en el cierre" "codex|3|0" \
  "$(ultimo_evento cierre 'e["comparacion"]["ganador"] + "|" + str(e["comparacion"]["hallazgos_sonnet"]) + "|" + str(e["comparacion"]["hallazgos_codex"])')"
comprobar "cerrar borra el worktree aparte bloqueado" "no" "$([ -e "$TAREA_C--codex" ] && echo si || echo no)"
comprobar "el aparte ya no figura en git worktree" "0" "$($GIT worktree list --porcelain | grep -c -- '--codex')"
comprobar "la tarea sigue en pie" "si" "$([ -d "$TAREA_C" ] && echo si || echo no)"
comprobar "orquesta.comparar baja en 1" "1" "$(git config --global --get orquesta.comparar)"
cerrar_en "$TAREA_C" --clase normal --implementador sonnet --ganador empate --hallazgos-sonnet 1 --hallazgos-codex 1 --sin-ci >/dev/null
comprobar "orquesta.comparar baja otra vez" "0" "$(git config --global --get orquesta.comparar)"
cerrar_en "$TAREA_C" --clase normal --implementador sonnet --ganador sonnet --hallazgos-sonnet 0 --hallazgos-codex 1 --sin-ci >/dev/null
comprobar "orquesta.comparar no baja de 0" "0" "$(git config --global --get orquesta.comparar)"
git config --global orquesta.comparar 4
cerrar_en "$TAREA_C" --clase normal --implementador sonnet --sin-ci >/dev/null
comprobar "un cierre sin comparación no toca orquesta.comparar" "4" "$(git config --global --get orquesta.comparar)"

unset FALSO_GH_FALLA
rm -rf "$ORQUESTA_DATOS"
AHORA="$(python3 -c 'import time; print(int(time.time()))')"
PREPARAR="$TMP/preparar.py"
cat >"$PREPARAR" <<'PY'
import datetime, json, os, sys, time

datos, cuenta_a, cuenta_b, base = sys.argv[1:5]
ahora = int(time.time())
cierre = ahora - 86400


def iso(epoca):
    return datetime.datetime.fromtimestamp(epoca, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tarea(nombre):
    return os.path.join(base, nombre)


def evento(nombre, quien, segundos_antes, **campos):
    return {"v": 1, "ts": iso(cierre - segundos_antes), "evento": nombre, "repo": base,
            "tarea": tarea(quien), "worktree": campos.pop("worktree", tarea(quien)), "rama": "feat/" + quien, **campos}


def cierre_de(quien, clase, implementador, rondas, hallazgos, ci, comparacion=None, hallazgos_revisor=None):
    return evento("cierre", quien, 0, clase=clase, implementador=implementador, rondas=rondas,
                  hallazgos=hallazgos, hallazgos_revisor=hallazgos_revisor, comparacion=comparacion,
                  pr=None, ci_primer_intento=ci)


def revision(quien, entrada, cache, salida, antes, despues):
    return evento("revision", quien, 1800, cuenta="codex", modelo="m", esfuerzo="high", sesion="r",
                  segundos=30, salida="ok", codigo=0,
                  tokens={"entrada": entrada, "cache": cache, "salida": salida, "razonamiento": 0},
                  cuota_antes=antes, cuota_despues=despues, informe="")


def verificacion(quien, comando, intento, ok, worktree=None, segundos_antes=10800):
    return evento("verificacion", quien, segundos_antes - intento, comando=comando, codigo=0 if ok else 1, ok=ok,
                  segundos=1.0, intento=intento, **({"worktree": worktree} if worktree else {}))


def corrida(quien, entrada, cache, salida, antes, despues, worktree=None, segundos=60, segundos_antes=7200):
    return evento("codex", quien, segundos_antes, clase="normal", cuenta="codex", modelo="m", esfuerzo="high",
                  sesion="s", ronda=1, segundos=segundos, salida="ok", codigo=0,
                  tokens={"entrada": entrada, "cache": cache, "salida": salida, "razonamiento": 0},
                  cuota_antes=antes, cuota_despues=despues, archivos=[], informe="",
                  **({"worktree": worktree} if worktree else {}))


def ventanas(cinco, reinicia_cinco, semanal, reinicia_semanal):
    return [{"minutos": 300, "usado": cinco, "reinicia": reinicia_cinco},
            {"minutos": 10080, "usado": semanal, "reinicia": reinicia_semanal}]


eventos = [
    verificacion("s1", "npm test", 1, False), verificacion("s1", "npm test", 2, True),
    verificacion("s1", "lint", 1, True),
    verificacion("s2", "npm test", 1, True),
    verificacion("c1", "npm test", 1, True),
    verificacion("c2", "npm test", 1, True),
    verificacion("k1", "npm test", 1, False),
    verificacion("k1", "npm test", 1, True, worktree=tarea("k1") + "--codex"),
    corrida("c1", 1000, 400, 200, ventanas(10, 100, 20, 900), ventanas(15, 100, 22, 900)),
    corrida("c1", 500, 100, 100, ventanas(15, 100, 22, 900), ventanas(12, 200, 23, 900), segundos_antes=3600),
    corrida("c2", 2000, 500, 300, ventanas(20, 100, 23, 900), ventanas(25, 100, 24, 900)),
    corrida("k1", 3000, 1000, 500, ventanas(5, 100, 5, 900), ventanas(8, 100, 6, 900),
            worktree=tarea("k1") + "--codex", segundos=120),
    revision("c1", 800, 300, 100, ventanas(12, 200, 23, 900), ventanas(14, 200, 24, 900)),
    revision("s1", 400, 0, 100, ventanas(5, 200, 5, 900), ventanas(6, 200, 5, 900)),
    cierre_de("s1", "normal", "sonnet", 1, 2, True, hallazgos_revisor=1),
    cierre_de("s2", "normal", "sonnet", None, 0, False, hallazgos_revisor=3),
    cierre_de("c1", "normal", "codex", 2, 1, True, hallazgos_revisor=0),
    cierre_de("c2", "mecanico", "codex", 0, None, None),
    cierre_de("k1", "dificil", "codex", 1, 0, True,
              {"ganador": "codex", "hallazgos_sonnet": 3, "hallazgos_codex": 0}),
]
os.makedirs(datos, exist_ok=True)
with open(os.path.join(datos, "metricas.jsonl"), "w") as archivo:
    archivo.write("esto no es json\n")
    for e in eventos:
        archivo.write(json.dumps(e) + "\n")


def respuesta(pedido, cwd, antes, entrada, escrita, leida, salida):
    return json.dumps({"type": "assistant", "timestamp": iso(cierre - antes), "requestId": pedido, "cwd": cwd,
                       "message": {"id": "msg_" + pedido, "model": "modelo-x",
                                   "usage": {"input_tokens": entrada, "cache_creation_input_tokens": escrita,
                                             "cache_read_input_tokens": leida, "output_tokens": salida}}})


def escribir(ruta, lineas, meta=None):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w") as archivo:
        archivo.write("\n".join(lineas) + "\n")
    if meta:
        with open(ruta[: -len(".jsonl")] + ".meta.json", "w") as archivo:
            json.dump({"agentType": meta}, archivo)


proyecto_a = os.path.join(cuenta_a, "projects", "-base")
escribir(os.path.join(proyecto_a, "sesion1.jsonl"), [
    respuesta("d1", tarea("s1"), 5000, 10, 100, 1000, 40),
    respuesta("d2", tarea("s1") + "/sub", 4900, 0, 50, 500, 50),
    respuesta("d3", tarea("s2"), 5000, 20, 80, 0, 100),
    respuesta("d4", tarea("c1"), 5000, 10, 10, 0, 30),
    respuesta("d5", tarea("c2"), 5000, 5, 5, 0, 10),
    respuesta("d6", tarea("k1"), 5000, 10, 40, 0, 50),
    respuesta("d7", base + "/otro", 5000, 999, 999, 999, 999),
    respuesta("d8", tarea("s1"), 20 * 86400, 777, 777, 777, 777),
    respuesta("d9", tarea("s1") + "-vecina", 5000, 888, 888, 888, 888),
    "no es json",
])
proyecto_b = os.path.join(cuenta_b, "projects", "-base", "sesion2", "subagents")
implementador = "orquesta:implementador"
escribir(os.path.join(proyecto_b, "agent-1.jsonl"), [respuesta("i1", tarea("s1"), 6000, 100, 400, 2000, 500)], implementador)
escribir(os.path.join(proyecto_b, "agent-2.jsonl"), [respuesta("i2", tarea("s2"), 6000, 50, 250, 0, 200)], implementador)
escribir(os.path.join(proyecto_b, "agent-3.jsonl"), [
    respuesta("i3", tarea("k1"), 7200, 100, 400, 0, 500),
    respuesta("i4", tarea("k1"), 6600, 0, 0, 0, 200),
], implementador)
escribir(os.path.join(proyecto_b, "agent-4.jsonl"), [respuesta("o1", tarea("s1"), 6000, 7, 0, 0, 3)], "Explore")

with open(os.path.join(datos, "cuota.jsonl"), "w") as archivo:
    for desplazamiento, usado, reinicia in (
        (-8 * 86400, 50, ahora - 4 * 86400),
        (-8 * 86400 + 600, 40, ahora - 4 * 86400),
        (-86400, 10, ahora + 3 * 86400),
        (-3600, 30, ahora + 3 * 86400),
        (-600, 20, ahora + 3 * 86400),
    ):
        archivo.write(json.dumps({"v": 1, "ts": iso(ahora + desplazamiento), "plataforma": "claude", "cuenta": "cuenta1",
                                  "ventanas": {"five_hour": {"used_percentage": 1, "resets_at": ahora},
                                               "seven_day": {"used_percentage": usado, "resets_at": reinicia}}}) + "\n")
PY
python3 "$PREPARAR" "$ORQUESTA_DATOS" "$TMP/cuenta-a" "$TMP/cuenta-b" "$TMP/trabajo"

informe_json="$("$METRICAS" informe --json)"
json_de() {
  printf '%s' "$informe_json" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(eval(sys.argv[1], {"d": d}))' "$1"
}
tarea_de() {
  json_de "[t for t in d['tareas'] if t['nombre'] == '$1'][0]$2"
}

comprobar "informe: cinco tareas en la muestra, una comparación" "5|1" "$(json_de 'str(d["muestra"]["tareas"]) + "|" + str(d["muestra"]["comparaciones"])')"
comprobar "informe: tareas por implementador y clase" "{'sonnet': {'normal': 2}, 'codex': {'normal': 1, 'mecanico': 1, 'dificil': 1}}" \
  "$(json_de 'd["muestra"]["por_implementador"]')"
comprobar "informe: tokens del director en la tarea (incluye su subcarpeta, excluye lo viejo, ajeno y la vecina)" "250|1500" \
  "$(tarea_de s1 '["claude"]["director"]["nuevos"]' | tr '\n' '|')$(tarea_de s1 '["claude"]["director"]["cache"]')"
comprobar "informe: tokens del implementador" "1000" "$(tarea_de s1 '["claude"]["implementador"]["nuevos"]')"
comprobar "informe: un subagente de otro tipo cuenta aparte" "10|1260" \
  "$(tarea_de s1 '["claude"]["otros"]["nuevos"]')|$(tarea_de s1 '["claude"]["total"]["nuevos"]')"
comprobar "informe: tokens de Codex en la tarea (entrada menos caché más salida)" "1300" "$(tarea_de c1 '["codex"]["tarea"]["tokens_nuevos"]')"
comprobar "informe: cuota de Codex de la tarea, con la ventana reiniciada contada entera" "17.0|3.0" \
  "$(tarea_de c1 '["codex"]["tarea"]["cuota"]["300"]')|$(tarea_de c1 '["codex"]["tarea"]["cuota"]["10080"]')"
comprobar "informe: mediana de los tokens de Claude, director, tareas de Sonnet" "225|750|980" \
  "$(json_de 'str(d["ahorro"]["claude"]["sonnet"]["director"]) + "|" + str(d["ahorro"]["claude"]["sonnet"]["implementador"]) + "|" + str(d["ahorro"]["claude"]["sonnet"]["total"])')"
comprobar "informe: mediana de tokens de Codex por tarea" "1550" "$(json_de 'd["ahorro"]["codex"]["tokens_nuevos"]')"
comprobar "informe: mediana de cuota de Codex por tarea" "11|2" \
  "$(json_de 'str(d["ahorro"]["codex"]["cuota"]["300"]) + "|" + str(d["ahorro"]["codex"]["cuota"]["10080"])')"
comprobar "informe: tokens de Sonnet evitados con la mediana de la clase y la general de respaldo" "1750|3|2" \
  "$(json_de 'str(d["ahorro"]["sonnet_evitado"]["tokens"]) + "|" + str(d["ahorro"]["sonnet_evitado"]["base_n"]) + "|" + str(d["ahorro"]["sonnet_evitado"]["tareas_de_codex"])')"
calidad() {
  json_de "[f for f in d['calidad'] if f['implementador'] == '$1' and f['clase'] == '$2'][0]$3"
}
comprobar "informe: verificación al primer intento de Sonnet normal (una tarea falló al primero)" "50|2" \
  "$(calidad sonnet normal '["verificacion_primer_intento"]["valor"]')|$(calidad sonnet normal '["verificacion_primer_intento"]["n"]')"
comprobar "informe: rondas, hallazgos y CI de Sonnet normal sin contar los null" "1.0|1.0|50" \
  "$(calidad sonnet normal '["rondas"]["valor"]')|$(calidad sonnet normal '["hallazgos"]["valor"]')|$(calidad sonnet normal '["ci_primer_intento"]["valor"]')"
comprobar "informe: hallazgos del revisor, promedio sin null y su n" "2.0|2|0.0|1|None|0" \
  "$(calidad sonnet normal '["hallazgos_revisor"]["valor"]')|$(calidad sonnet normal '["hallazgos_revisor"]["n"]')|$(calidad codex normal '["hallazgos_revisor"]["valor"]')|$(calidad codex normal '["hallazgos_revisor"]["n"]')|$(calidad codex mecanico '["hallazgos_revisor"]["valor"]')|$(calidad codex mecanico '["hallazgos_revisor"]["n"]')"
comprobar "informe: la tarea sin CI queda fuera del CI de Codex mecánico" "None" "$(calidad codex mecanico '["ci_primer_intento"]["valor"]')"
comprobar "informe: en una comparación ganada por Codex cuenta la verificación de su worktree aparte" "100" \
  "$(calidad codex dificil '["verificacion_primer_intento"]["valor"]')"
comprobar "informe: muestra chica marcada" "True" "$(calidad sonnet normal '["hallazgos"]["muestra_chica"]')"
comprobar "informe: la revisión de Codex se cuenta aparte de la implementación" "1300|2|600|0" \
  "$(tarea_de c1 '["codex"]["tarea"]["tokens_nuevos"]')|$(tarea_de c1 '["codex"]["tarea"]["corridas"]')|$(tarea_de c1 '["codex"]["revision"]["tokens_nuevos"]')|$(tarea_de s1 '["codex"]["tarea"]["corridas"]')"
comprobar "informe: cuota de revisión de la tarea" "2.0|1.0" \
  "$(tarea_de c1 '["codex"]["revision"]["cuota"]["300"]')|$(tarea_de c1 '["codex"]["revision"]["cuota"]["10080"]')"
comprobar "informe: revisiones en Ahorro, mediana de las tareas revisadas" "2|550|1.5|0.5" \
  "$(json_de 'str(d["ahorro"]["revision"]["n"]) + "|" + str(d["ahorro"]["revision"]["tokens_nuevos"]) + "|" + str(d["ahorro"]["revision"]["cuota"]["300"]) + "|" + str(d["ahorro"]["revision"]["cuota"]["10080"])')"
comprobar "informe: las revisiones no cambian la mediana de implementación de Codex" "1550" "$(json_de 'd["ahorro"]["codex"]["tokens_nuevos"]')"
comparacion() {
  json_de "d['comparaciones']['tareas'][0]$1"
}
comprobar "informe: comparación, ganador y clase" "k1|dificil|codex" "$(comparacion '["tarea"]')|$(comparacion '["clase"]')|$(comparacion '["ganador"]')"
comprobar "informe: brazo de Sonnet" "False|3|1200|10.0" \
  "$(comparacion '["sonnet"]["verificacion_primer_intento"]')|$(comparacion '["sonnet"]["hallazgos"]')|$(comparacion '["sonnet"]["tokens_nuevos"]')|$(comparacion '["sonnet"]["minutos"]')"
comprobar "informe: brazo de Codex" "True|0|2500|2.0" \
  "$(comparacion '["codex"]["verificacion_primer_intento"]')|$(comparacion '["codex"]["hallazgos"]')|$(comparacion '["codex"]["tokens_nuevos"]')|$(comparacion '["codex"]["minutos"]')"
comprobar "informe: Codex ganó 1, empató 0, perdió 0, razón de tokens 2.08" "1|0|0|2.08" \
  "$(json_de 'str(d["comparaciones"]["codex_gano"]) + "|" + str(d["comparaciones"]["codex_empato"]) + "|" + str(d["comparaciones"]["codex_perdio"]) + "|" + str(d["comparaciones"]["razon_de_tokens_codex_sobre_sonnet"]["valor"])')"
comprobar "informe: cuota semanal con pico por ventana, tareas y tareas de Codex" "2|50|0|0|30|5|3" \
  "$(json_de '"|".join(str(x) for x in (len(d["cuota_semanal"]["cuenta1"]), d["cuota_semanal"]["cuenta1"][0]["pico"], d["cuota_semanal"]["cuenta1"][0]["tareas"], d["cuota_semanal"]["cuenta1"][0]["tareas_de_codex"], d["cuota_semanal"]["cuenta1"][1]["pico"], d["cuota_semanal"]["cuenta1"][1]["tareas"], d["cuota_semanal"]["cuenta1"][1]["tareas_de_codex"]))')"

texto="$("$METRICAS" informe)"
for seccion in "Muestra" "Ahorro" "Calidad por implementador y clase" "Comparaciones" "Cuota semanal de Claude"; do
  comprobar "informe de texto: sección $seccion" "si" "$(printf '%s\n' "$texto" | grep -q "^$seccion" && echo si || echo no)"
done
comprobar "informe de texto: columna de hallazgos del revisor" "si" "$(printf '%s\n' "$texto" | grep -q 'hallazgos del revisor' && echo si || echo no)"
comprobar "informe de texto: línea de revisiones de Codex" "si" "$(printf '%s\n' "$texto" | grep -qF 'Revisiones de Codex por tarea, mediana de 2 tareas: 550 * tokens nuevos · cuota 5 h 1,5 % · semanal 0,5 %' && echo si || echo no)"
comprobar "informe de texto: aviso de muestra chica" "si" "$(printf '%s' "$texto" | grep -q 'muestra chica, no concluyente' && echo si || echo no)"
comprobar "informe de texto: miles con punto" "si" "$(printf '%s' "$texto" | grep -q '1\.750' && echo si || echo no)"
comprobar "informe fuera de la ventana no encuentra tareas" "0" "$("$METRICAS" informe --desde 0d --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["muestra"]["tareas"])')"
comprobar "informe con --desde inválido es error de uso" "64" "$("$METRICAS" informe --desde ayer >/dev/null 2>&1; echo $?)"
comprobar "comando desconocido es error de uso" "64" "$("$METRICAS" nada >/dev/null 2>&1; echo $?)"
comprobar "informe sin registro no falla" "0" "$(ORQUESTA_DATOS="$TMP/vacio" "$METRICAS" informe >/dev/null 2>&1; echo $?)"

comprobar "informe: sin datos de formato desconocido no trae la clave formato" "False" "$(json_de '"formato" in d')"
comprobar "informe de texto: sin datos de formato desconocido no trae avisos" "0" "$(printf '%s\n' "$texto" | grep -c '^Aviso')"

DATOS_F="$TMP/datos-formato"
CUENTA_F="$TMP/cuenta-f"
PREPARAR_F="$TMP/preparar-formato.py"
cat >"$PREPARAR_F" <<'PY'
import datetime, json, os, sys, time

datos, cuenta, base = sys.argv[1:4]
cierre = int(time.time()) - 86400
FALTA = {"estado": "desconocido", "falta": ["info.total_token_usage.input_tokens"]}


def iso(epoca):
    return datetime.datetime.fromtimestamp(epoca, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tarea(nombre):
    return os.path.join(base, nombre)


def evento(nombre, quien, segundos_antes, **campos):
    return {"v": 1, "ts": iso(cierre - segundos_antes), "evento": nombre, "repo": base, "tarea": tarea(quien),
            "worktree": tarea(quien), "rama": "feat/" + quien, **campos}


def corrida(quien, tokens, segundos_antes=7200, **extra):
    return evento("codex", quien, segundos_antes, clase="normal", cuenta="codex", modelo="m", esfuerzo="high",
                  sesion="s", ronda=1, segundos=60, salida="ok", codigo=0, tokens=tokens, cuota_antes=None,
                  cuota_despues=None, archivos=[], informe="", **extra)


def revision(quien, tokens, **extra):
    return evento("revision", quien, 1800, cuenta="codex", modelo="m", esfuerzo="high", sesion="r", segundos=30,
                  salida="ok", codigo=0, tokens=tokens, cuota_antes=None, cuota_despues=None, informe="", **extra)


def cierre_de(quien, implementador, comparacion=None):
    return evento("cierre", quien, 0, clase="normal", implementador=implementador, rondas=0, hallazgos=0,
                  hallazgos_revisor=None, comparacion=comparacion, pr=None, ci_primer_intento=True)


eventos = [
    corrida("c1", {"entrada": 1000, "cache": 400, "salida": 200, "razonamiento": 0}),
    corrida("c1", None, 3600, formato=FALTA),
    revision("c1", None, formato=FALTA),
    corrida("c2", None, formato=FALTA),
    corrida("k1", {"entrada": 2000, "cache": 500, "salida": 300, "razonamiento": 0}, worktree=tarea("k1") + "--codex"),
    cierre_de("s1", "sonnet"),
    cierre_de("s2", "sonnet"),
    cierre_de("s3", "sonnet"),
    cierre_de("s4", "sonnet"),
    cierre_de("c1", "codex"),
    cierre_de("c2", "codex"),
    cierre_de("k1", "codex", {"ganador": "codex", "hallazgos_sonnet": 1, "hallazgos_codex": 0}),
]
os.makedirs(datos, exist_ok=True)
with open(os.path.join(datos, "metricas.jsonl"), "w") as archivo:
    for e in eventos:
        archivo.write(json.dumps(e) + "\n")


def respuesta(pedido, cwd, antes, **uso):
    completo = {"input_tokens": 10, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000,
                "output_tokens": 40}
    completo.update(uso)
    return json.dumps({"type": "assistant", "timestamp": iso(cierre - antes), "requestId": pedido, "cwd": cwd,
                       "message": {"id": "msg_" + pedido, "model": "modelo-x", "usage": completo}})


def sin_entrada(pedido, cwd, antes):
    texto = json.loads(respuesta(pedido, cwd, antes))
    del texto["message"]["usage"]["input_tokens"]
    return json.dumps(texto)


proyecto = os.path.join(cuenta, "projects", "-base")
subagentes = os.path.join(proyecto, "sesion", "subagents")
os.makedirs(subagentes, exist_ok=True)
with open(os.path.join(proyecto, "sesion.jsonl"), "w") as archivo:
    archivo.write(respuesta("d1", tarea("c1"), 5000) + "\n")
    archivo.write(sin_entrada("d2", tarea("c1"), 4900) + "\n")
    for pedido, quien in (("d3", "s2"), ("d4", "s3"), ("d5", "k1"), ("d6", "s4")):
        archivo.write(respuesta(pedido, tarea(quien), 5000) + "\n")


def implementador(numero, lineas):
    with open(os.path.join(subagentes, "agent-%d.jsonl" % numero), "w") as archivo:
        archivo.write("\n".join(lineas) + "\n")
    with open(os.path.join(subagentes, "agent-%d.meta.json" % numero), "w") as archivo:
        json.dump({"agentType": "orquesta:implementador"}, archivo)


implementador(1, [sin_entrada("i1", tarea("s1"), 6000)])
implementador(2, [sin_entrada("i2", tarea("s2"), 6000)])
implementador(3, [respuesta("i3", tarea("s3"), 6000, input_tokens=100, cache_creation_input_tokens=400,
                            cache_read_input_tokens=2000, output_tokens=500)])
implementador(4, [sin_entrada("i4", tarea("k1"), 6000)])
implementador(5, [respuesta("i5", tarea("s4"), 6000, input_tokens=1, cache_creation_input_tokens=2,
                            cache_read_input_tokens=0, output_tokens=3), sin_entrada("i6", tarea("s4"), 5900)])
PY
python3 "$PREPARAR_F" "$DATOS_F" "$CUENTA_F" "$TMP/trabajo-f"

informe_json_f="$(ORQUESTA_DATOS="$DATOS_F" ORQUESTA_CUENTAS="$CUENTA_F" "$METRICAS" informe --json)"
json_de_f() {
  printf '%s' "$informe_json_f" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(eval(sys.argv[1], {"d": d}))' "$1"
}
tarea_de_f() {
  json_de_f "[t for t in d['tareas'] if t['nombre'] == '$1'][0]$2"
}
comprobar "formato: la corrida con tokens null se descarta y no se suma como cero" "800" "$(tarea_de_f c1 '["codex"]["tarea"]["tokens_nuevos"]')"
comprobar "formato: una tarea con todas sus corridas sin tokens no tiene tokens_nuevos, no un cero" "None" "$(tarea_de_f c2 '["codex"]["tarea"]["tokens_nuevos"]')"
comprobar "formato: la mediana de Codex no cuenta la tarea sin tokens" "800" "$(json_de_f 'd["ahorro"]["codex"]["tokens_nuevos"]')"
comprobar "formato: la mediana de las revisiones no cuenta la revisión sin tokens" "None" "$(json_de_f 'd["ahorro"]["revision"]["tokens_nuevos"]')"
comprobar "formato: las corridas de Codex sin tokens se cuentan en el aviso" "3 ['info.total_token_usage.input_tokens']" \
  "$(json_de_f 'str(d["formato"]["codex"]["corridas"]) + " " + str(d["formato"]["codex"]["falta"])')"
comprobar "formato: la respuesta de Claude sin input_tokens no se cuenta como un pedido" "1" "$(tarea_de_f c1 '["claude"]["director"]["pedidos"]')"
comprobar "formato: las respuestas desconocidas de Claude se cuentan en el aviso" "5 ['message.usage.input_tokens']" \
  "$(json_de_f 'str(d["formato"]["claude"]["respuestas"]) + " " + str(d["formato"]["claude"]["falta"])')"
comprobar "formato: un implementador con todas las respuestas desconocidas queda sin pedidos" "0" "$(tarea_de_f s1 '["claude"]["implementador"]["pedidos"]')"
texto_f="$(ORQUESTA_DATOS="$DATOS_F" ORQUESTA_CUENTAS="$CUENTA_F" "$METRICAS" informe)"
comprobar "formato: el informe avisa de las corridas de Codex sin tokens" \
  "Aviso: 3 corridas de Codex sin contar en los tokens, con formato desconocido (falta info.total_token_usage.input_tokens) · revisa con orquesta-formatos" \
  "$(printf '%s\n' "$texto_f" | grep '^Aviso: .* de Codex')"
comprobar "formato: el informe avisa de las respuestas de Claude de formato desconocido" \
  "Aviso: 5 respuestas de Claude sin contar, con formato desconocido (falta message.usage.input_tokens) · revisa con orquesta-formatos" \
  "$(printf '%s\n' "$texto_f" | grep '^Aviso: .* de Claude')"
comprobar "formato: el informe sigue saliendo con 0" "0" "$(ORQUESTA_DATOS="$DATOS_F" ORQUESTA_CUENTAS="$CUENTA_F" "$METRICAS" informe >/dev/null 2>&1; echo $?)"

con_marca_de_claude() {
  json_de_f "'formato' in [t for t in d['tareas'] if t['nombre'] == '$1'][0]['claude']"
}
comprobar "formato: las respuestas desconocidas se atribuyen a su tarea por cwd y momento" "True True True True True" \
  "$(for quien in c1 s1 s2 s4 k1; do con_marca_de_claude "$quien"; done | tr '\n' ' ' | sed 's/ $//')"
comprobar "formato: una tarea con todo legible no lleva la marca" "False" "$(con_marca_de_claude s3)"
comprobar "formato: la cuenta de respuestas desconocidas de la tarea" "1 1" \
  "$(tarea_de_f s2 '["claude"]["formato"]["respuestas"]') $(tarea_de_f s4 '["claude"]["formato"]["respuestas"]')"
comprobar "formato: la mediana de Claude solo cuenta las tareas con uso legible" "1" "$(json_de_f 'd["ahorro"]["claude"]["sonnet"]["n"]')"
comprobar "formato: una tarea con el implementador desconocido no aporta ceros a la mediana de Claude" "150|1000|1150" \
  "$(json_de_f '"|".join(str(d["ahorro"]["claude"]["sonnet"][rol]) for rol in ("director", "implementador", "total"))')"
comprobar "formato: la base de los tokens de Sonnet evitados excluye las tareas con uso desconocido" "1 2000" \
  "$(json_de_f 'str(d["ahorro"]["sonnet_evitado"]["base_n"]) + " " + str(d["ahorro"]["sonnet_evitado"]["tokens"])')"
comprobar "formato: en la comparación el brazo de Sonnet no tiene tokens" "None" "$(json_de_f 'd["comparaciones"]["tareas"][0]["sonnet"]["tokens_nuevos"]')"
comprobar "formato: en la comparación el brazo de Codex conserva los suyos" "1800" "$(json_de_f 'd["comparaciones"]["tareas"][0]["codex"]["tokens_nuevos"]')"
comprobar "formato: la tabla de comparaciones muestra — en los tokens de Sonnet y los de Codex" "— 1.800" \
  "$(printf '%s\n' "$texto_f" | grep '^  k1 ' | awk '{print $6, $10}')"
comprobar "formato: la razón de tokens no cuenta la comparación sin tokens de Sonnet" "None" \
  "$(json_de_f 'd["comparaciones"]["razon_de_tokens_codex_sobre_sonnet"]["valor"]')"

comprobar "formato: la mediana de tokens de Codex dice sobre cuántas tareas con tokens se calculó" "2 1" \
  "$(json_de_f 'str(d["ahorro"]["codex"]["n"]) + " " + str(d["ahorro"]["codex"]["n_tokens"])')"
comprobar "formato: la mediana de tokens de las revisiones dice sobre cuántas tareas con tokens se calculó" "1 0" \
  "$(json_de_f 'str(d["ahorro"]["revision"]["n"]) + " " + str(d["ahorro"]["revision"]["n_tokens"])')"
comprobar "formato: el texto de Codex nombra las tareas con tokens conocidos" \
  "  Codex por tarea, mediana de 2 tareas: 800 * tokens nuevos (sobre 1 con tokens conocidos) · cuota —" \
  "$(printf '%s\n' "$texto_f" | grep '^  Codex por tarea')"
comprobar "formato: el texto de las revisiones nombra las tareas con tokens conocidos" \
  "  Revisiones de Codex por tarea, mediana de 1 tareas: — tokens nuevos (sobre 0 con tokens conocidos) · cuota —" \
  "$(printf '%s\n' "$texto_f" | grep '^  Revisiones de Codex por tarea')"

DATOS_M="$TMP/datos-muestra"
PREPARAR_M="$TMP/preparar-muestra.py"
cat >"$PREPARAR_M" <<'PY'
import datetime, json, os, sys, time

datos, base = sys.argv[1:3]
cierre = int(time.time()) - 86400
FALTA = {"estado": "desconocido", "falta": ["info.total_token_usage.input_tokens"]}


def iso(epoca):
    return datetime.datetime.fromtimestamp(epoca, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def evento(nombre, quien, segundos_antes, **campos):
    tarea = os.path.join(base, quien)
    return {"v": 1, "ts": iso(cierre - segundos_antes), "evento": nombre, "repo": base, "tarea": tarea,
            "worktree": tarea, "rama": "feat/" + quien, **campos}


eventos = []
for orden in range(1, 6):
    quien = "m%d" % orden
    tokens = {"entrada": 1000, "cache": 400, "salida": 200, "razonamiento": 0} if orden == 1 else None
    eventos.append(evento("codex", quien, 7200, clase="normal", cuenta="codex", modelo="m", esfuerzo="high",
                          sesion="s", ronda=1, segundos=60, salida="ok", codigo=0, tokens=tokens, cuota_antes=None,
                          cuota_despues=None, archivos=[], informe="", **({} if tokens else {"formato": FALTA})))
    eventos.append(evento("cierre", quien, 0, clase="normal", implementador="codex", rondas=0, hallazgos=0,
                          hallazgos_revisor=None, comparacion=None, pr=None, ci_primer_intento=True))
os.makedirs(datos, exist_ok=True)
with open(os.path.join(datos, "metricas.jsonl"), "w") as archivo:
    for e in eventos:
        archivo.write(json.dumps(e) + "\n")
PY
python3 "$PREPARAR_M" "$DATOS_M" "$TMP/trabajo-m"
muestra_json="$(ORQUESTA_DATOS="$DATOS_M" ORQUESTA_CUENTAS="$TMP/cuenta-m" "$METRICAS" informe --json)"
muestra_texto="$(ORQUESTA_DATOS="$DATOS_M" ORQUESTA_CUENTAS="$TMP/cuenta-m" "$METRICAS" informe)"
comprobar "muestra: con cinco tareas y una sola con tokens, n es 5 y n_tokens 1" "5 1" \
  "$(printf '%s' "$muestra_json" | python3 -c 'import json,sys; d=json.load(sys.stdin)["ahorro"]["codex"]; print(d["n"], d["n_tokens"])')"
comprobar "muestra: la marca de muestra chica usa las tareas con tokens, no el total" \
  "  Codex por tarea, mediana de 5 tareas: 800 * tokens nuevos (sobre 1 con tokens conocidos) · cuota —" \
  "$(printf '%s\n' "$muestra_texto" | grep '^  Codex por tarea')"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
