#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
CODEX="$AQUI/plugin/bin/orquesta-codex"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
DORMILON=""
trap '[ -n "$DORMILON" ] && kill "$DORMILON" 2>/dev/null; rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1

export HOME="$TMP/home"
mkdir -p "$HOME"
export GIT_CONFIG_GLOBAL="$TMP/gitconfig-global"
export GIT_CONFIG_SYSTEM=/dev/null
export GIT_TERMINAL_PROMPT=0
: >"$GIT_CONFIG_GLOBAL"
git config --file "$GIT_CONFIG_GLOBAL" user.name prueba
git config --file "$GIT_CONFIG_GLOBAL" user.email prueba@example.com
export ORQUESTA_DATOS="$TMP/datos"
unset CLAUDE_CONFIG_DIR

AHORA="$(date +%s)"
export FALSO_REINICIA=$((AHORA + 259200))
export FALSO_REGISTRO="$TMP/registro-falso"
mkdir -p "$FALSO_REGISTRO" "$TMP/falso"

CODEX1="$TMP/cuentas/.codex"
CODEX2="$TMP/cuentas/.codex-2"
export ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2"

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

no_contiene() {
  local descripcion="$1" texto="$2" fragmento="$3"
  case "$texto" in
    *"$fragmento"*) echo "FALLA $descripcion (contiene: $fragmento)"; fallos=$((fallos + 1)) ;;
    *) echo "ok   $descripcion" ;;
  esac
}

existe() { [ -e "$1" ] && echo si || echo no; }

escribir_cuenta() {
  local home="$1" usado="$2" id="$3"
  mkdir -p "$home/sessions/2026/01/01"
  echo '{}' >"$home/auth.json"
  printf '%s\n' \
    '{"timestamp":"2026-01-01T00:00:00.000Z","type":"session_meta","payload":{"id":"previa"}}' \
    "{\"timestamp\":\"2026-01-01T00:00:01.000Z\",\"type\":\"event_msg\",\"payload\":{\"type\":\"token_count\",\"info\":null,\"rate_limits\":{\"primary\":{\"used_percent\":$usado,\"window_minutes\":10080,\"resets_at\":$FALSO_REINICIA},\"secondary\":null,\"plan_type\":\"pro\"}}}" \
    >"$home/sessions/2026/01/01/rollout-2026-01-01T00-00-00-$id.jsonl"
}

escribir_cuenta "$CODEX1" 60.0 previa-uno
escribir_cuenta "$CODEX2" 30.0 previa-dos
printf 'model = "gpt-de-config"\nmodel_reasoning_effort = "low"\n\n[otra]\nmodel = "no-es-este"\n' >"$CODEX2/config.toml"

cat >"$TMP/falso/codex" <<'FALSO'
#!/usr/bin/env python3
import glob
import json
import os
import sys
import time

registro = os.environ["FALSO_REGISTRO"]
argumentos = sys.argv[1:]
CAMPOS_DE_USO = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
numero = len(glob.glob(os.path.join(registro, "llamada-*.argv"))) + 1
prefijo = os.path.join(registro, "llamada-%d" % numero)


def guardar(sufijo, texto):
    with open(prefijo + sufijo, "w") as archivo:
        archivo.write(texto)


def valor_de(bandera, empieza_con=""):
    for posicion, argumento in enumerate(argumentos[:-1]):
        if argumento == bandera and argumentos[posicion + 1].startswith(empieza_con):
            return argumentos[posicion + 1]
    return None


def emitir(evento):
    print(json.dumps(evento), flush=True)


guardar(".argv", "\n".join(argumentos) + "\n")
guardar(".pid", str(os.getpid()))
guardar(".home", os.environ.get("CODEX_HOME", ""))
guardar(".cwd", os.getcwd())
guardar(".stdin", sys.stdin.read())

home = os.environ["CODEX_HOME"]
reanudar = argumentos[:2] == ["exec", "resume"]
sesion = argumentos[-2] if reanudar else "019a0000-0000-7000-8000-%012d" % numero
carpeta_de_registros = "otro-lugar" if os.environ.get("FALSO_REGISTRO_EN_OTRO_LADO") else "sessions"
existentes = glob.glob(os.path.join(home, carpeta_de_registros, "*", "*", "*", "rollout-*-%s.jsonl" % sesion))
sin_cuota = bool(os.environ.get("FALSO_SIN_CUOTA")) or home in os.environ.get("FALSO_SIN_CUOTA_EN", "").split(":")
mensaje_de_cuota = "You've hit your usage limit. Try again later."
sys.stderr.write("advertencia de prueba\n")
resume_falla_aqui = bool(os.environ.get("FALSO_RESUME_FALLA")) or home in os.environ.get("FALSO_RESUME_FALLA_EN", "").split(":")
if reanudar and (resume_falla_aqui or not existentes):
    sys.stderr.write("No saved session found with ID %s\n" % sesion)
    sys.exit(1)
if sin_cuota and os.environ.get("FALSO_SIN_HILO"):
    emitir({"type": "error", "message": mensaje_de_cuota})
    emitir({"type": "turn.failed", "error": {"message": mensaje_de_cuota}})
    sys.exit(1)
emitir({"type": "thread.started", "thread_id": sesion})
emitir({"type": "turn.started"})
if os.environ.get("FALSO_ERROR_TRANSITORIO"):
    emitir({"type": "error", "message": "Reconnecting... 1/5"})
if float(os.environ.get("FALSO_DORMIR", "0")) > 0:
    time.sleep(float(os.environ["FALSO_DORMIR"]))

if os.environ.get("FALSO_FALLA"):
    emitir({"type": "turn.failed", "error": {"message": "fallo simulado"}})
    sys.exit(1)

pedido = valor_de("-c", "model_reasoning_effort=")
esfuerzo = os.environ.get("FALSO_ESFUERZO_EFECTIVO") or (pedido.split("=", 1)[1].strip('"') if pedido else "sin-esfuerzo")
modelo = os.environ.get("FALSO_MODELO_EFECTIVO") or valor_de("-m") or "gpt-predeterminado"

def escribir_registro(ruta_del_registro, lineas):
    os.makedirs(os.path.dirname(ruta_del_registro), exist_ok=True)
    with open(ruta_del_registro, "a") as archivo:
        for linea in lineas:
            archivo.write(json.dumps(linea) + "\n")


def uso_visible(total):
    visible = dict(total, total_tokens=total["input_tokens"] + total["output_tokens"])
    if os.environ.get("FALSO_SIN_INPUT_TOKENS"):
        del visible["input_tokens"]
    return visible


def conteo(info, limites):
    payload = {"type": "token_count", "info": info, "rate_limits": limites}
    if os.environ.get("FALSO_SIN_INFO"):
        del payload["info"]
    if os.environ.get("FALSO_INFO_NULO"):
        payload["info"] = None
    return payload


def objeto_de_registro(momento, tipo, payload):
    return {"timestamp": momento, "type": tipo, ("data" if os.environ.get("FALSO_SIN_PAYLOAD") else "payload"): payload}


def lineas_de_uso(modelo, esfuerzo, total, gastado, usado, momento):
    info = {"total_token_usage": uso_visible(total), "last_token_usage": gastado}
    limites = {"primary": {"used_percent": usado, "window_minutes": 10080, "resets_at": int(os.environ["FALSO_REINICIA"])}, "secondary": None, "plan_type": "pro"}
    return [
        objeto_de_registro(momento, "turn_context", {"model": modelo, "effort": esfuerzo}),
        objeto_de_registro(momento, "event_msg", conteo(info, limites)),
    ]


if argumentos[:2] == ["exec", "review"]:
    gastado_en_revision = dict(zip(CAMPOS_DE_USO, (500, 200, 50, 10) if sin_cuota else (3000, 1900, 350, 80)))
    usado_en_revision = float(os.environ.get("FALSO_USADO_SIN_CUOTA", "100")) if sin_cuota else float(os.environ.get("FALSO_USADO", "31.0"))
    fecha_del_padre = os.environ.get("FALSO_DIA_DEL_PADRE", "2026-01-02")
    fecha_del_hijo = os.environ.get("FALSO_DIA_DEL_HIJO", fecha_del_padre)
    sin_registro = bool(os.environ.get("FALSO_REVISION_SIN_REGISTRO"))
    if not sin_registro:
        escribir_registro(
            os.path.join(home, "sessions", *fecha_del_padre.split("-"), "rollout-%sT00-00-00-%s.jsonl" % (fecha_del_padre, sesion)),
            [{"timestamp": "%sT00:00:00.000Z" % fecha_del_padre, "type": "session_meta", "payload": {"id": sesion}}],
        )
    for orden in range(1, (0 if sin_registro else int(os.environ.get("FALSO_REVISION_HIJOS", "1"))) + 1):
        hijo = "019a0000-0000-7000-9000-%012d" % (numero * 10 + orden)
        momento = "%sT00:00:0%d.000Z" % (fecha_del_hijo, orden)
        escribir_registro(
            os.path.join(home, "sessions", *fecha_del_hijo.split("-"), "rollout-%sT00-00-0%d-%s.jsonl" % (fecha_del_hijo, orden, hijo)),
            [{"timestamp": momento, "type": "session_meta",
              "payload": {"id": hijo, "parent_thread_id": sesion, "source": {"subagent": "review"}}}]
            + lineas_de_uso(modelo, esfuerzo, gastado_en_revision, gastado_en_revision, usado_en_revision + orden - 1, momento),
        )
    if sin_cuota:
        emitir({"type": "error", "message": mensaje_de_cuota})
        emitir({"type": "turn.failed", "error": {"message": mensaje_de_cuota}})
        sys.exit(1)
    emitir({"type": "turn.completed", "usage": gastado_en_revision if sin_registro else dict.fromkeys(CAMPOS_DE_USO, 0)})
    informe = valor_de("-o")
    if informe:
        with open(informe, "w") as archivo:
            archivo.write("informe de revisión, llamada %d\n" % numero)
    sys.exit(0)

with open("existente.txt", "a") as archivo:
    archivo.write("codex %d\n" % numero)
with open("nuevo-codex.txt", "w") as archivo:
    archivo.write("creado por codex   \n")
with open("codex.bin", "wb") as archivo:
    archivo.write(b"\x00\xffcodex\x00")

def total_previo(rutas):
    total = dict.fromkeys(CAMPOS_DE_USO, 0)
    for linea in open(rutas[0]) if rutas else []:
        try:
            objeto = json.loads(linea)
        except ValueError:
            continue
        info = objeto["payload"].get("info")
        if objeto["type"] == "event_msg" and isinstance(info, dict):
            total = {campo: info["total_token_usage"][campo] for campo in CAMPOS_DE_USO}
    return total


gastado = dict(zip(CAMPOS_DE_USO, (500, 200, 50, 10) if sin_cuota else (3000, 1900, 350, 80)))
previo = total_previo(existentes)
total = {campo: previo[campo] + gastado[campo] for campo in CAMPOS_DE_USO}
ruta = existentes[0] if existentes else os.path.join(
    home, carpeta_de_registros, "2026", "01", "02", "rollout-2026-01-02T00-00-00-%s.jsonl" % sesion
)
os.makedirs(os.path.dirname(ruta), exist_ok=True)
limites = {
    "primary": {
        "used_percent": float(os.environ.get("FALSO_USADO_SIN_CUOTA", "100")) if sin_cuota else float(os.environ.get("FALSO_USADO", "31.0")),
        "window_minutes": 10080,
        "resets_at": int(os.environ["FALSO_REINICIA"]),
    },
    "secondary": None,
    "plan_type": "pro",
}
info = {
    "total_token_usage": uso_visible(total),
    "last_token_usage": gastado,
}
registros = [
    ("turn_context", {"model": modelo, "effort": esfuerzo}),
    ("event_msg", conteo(info, limites)),
    ("event_msg", {"type": "token_count", "info": None, "rate_limits": None}),
]
with open(ruta, "a") as archivo:
    for tipo, payload in registros:
        archivo.write(json.dumps(objeto_de_registro("2026-01-02T00:00:00.000Z", tipo, payload)) + "\n")

if os.environ.get("FALSO_HIJO_DE_CORRIDA"):
    hijo = "019a0000-0000-7000-9000-%012d" % numero
    gastado_del_hijo = dict(zip(CAMPOS_DE_USO, (100, 0, 10, 0)))
    escribir_registro(
        os.path.join(os.path.dirname(ruta), "rollout-2026-01-02T00-00-05-%s.jsonl" % hijo),
        [{"timestamp": "2026-01-02T00:00:05.000Z", "type": "session_meta", "payload": {"id": hijo, "parent_thread_id": sesion}}]
        + lineas_de_uso(modelo, esfuerzo, gastado_del_hijo, gastado_del_hijo, 31.0, "2026-01-02T00:00:05.000Z"),
    )

if sin_cuota:
    emitir({"type": "error", "message": mensaje_de_cuota})
    emitir({"type": "turn.failed", "error": {"message": mensaje_de_cuota}})
    sys.exit(1)

emitir({"type": "turn.completed", "usage": total})
informe = valor_de("-o")
if informe:
    with open(informe, "w") as archivo:
        archivo.write("informe de codex, llamada %d\n" % numero)
FALSO
chmod +x "$TMP/falso/codex"
export PATH="$TMP/falso:$PATH"

REPO="$TMP/repo"
git init -q -b main "$REPO"
printf '.env\nconfig-local/\ndependencias/\n' >"$REPO/.gitignore"
printf '.env\nconfig-local/\n' >"$REPO/.worktreeinclude"
printf 'linea inicial\n' >"$REPO/existente.txt"
git -C "$REPO" add -A
git -C "$REPO" commit -q -m inicial

nuevo_worktree() {
  local ruta="$REPO/.claude/worktrees/$1"
  git -C "$REPO" worktree add -q "$ruta" -b "feat/$1" >/dev/null 2>&1
  printf 'SECRETO\n' >"$ruta/.env"
  mkdir -p "$ruta/config-local" "$ruta/dependencias/pkg"
  printf '{}\n' >"$ruta/config-local/a.json"
  printf 'modulo\n' >"$ruta/dependencias/pkg/index.js"
  (cd "$ruta" && pwd -P)
}

correr() {
  local directorio="$1"
  shift
  (cd "$directorio" && "$CODEX" "$@")
}

estado_de() {
  echo "$(git -C "$1" rev-parse --absolute-git-dir)/orquesta"
}

llamadas() {
  find "$FALSO_REGISTRO" -name 'llamada-*.argv' | wc -l | tr -d ' '
}

argv_de() {
  local texto
  texto="$(tr '\n' ' ' <"$FALSO_REGISTRO/llamada-$1.argv")"
  echo "${texto% }"
}

ultimo_evento() {
  python3 -c '
import json, sys
try:
    lineas = open(sys.argv[2], encoding="utf-8").read().splitlines()
except OSError:
    lineas = []
elegidos = [e for e in map(json.loads, filter(str.strip, lineas)) if e.get("evento") == sys.argv[1]]
print(json.dumps(elegidos[-1]) if elegidos else "null")
' "$1" "$ORQUESTA_DATOS/metricas.jsonl"
}

ultimos_eventos() {
  python3 -c '
import json, sys
try:
    lineas = open(sys.argv[3], encoding="utf-8").read().splitlines()
except OSError:
    lineas = []
elegidos = [e for e in map(json.loads, filter(str.strip, lineas)) if e.get("evento") == sys.argv[1]]
print(json.dumps(elegidos[-int(sys.argv[2]):]))
' "$1" "$2" "$ORQUESTA_DATOS/metricas.jsonl"
}

cantidad_de_eventos() {
  python3 -c '
import json, sys
try:
    lineas = open(sys.argv[2], encoding="utf-8").read().splitlines()
except OSError:
    lineas = []
print(sum(1 for e in map(json.loads, filter(str.strip, lineas)) if e.get("evento") == sys.argv[1]))
' "$1" "$ORQUESTA_DATOS/metricas.jsonl"
}

campo() {
  python3 -c '
import json, sys
d = json.loads(sys.argv[1])
print(eval(sys.argv[2], {"d": d}))' "$1" "$2"
}

estado_git() {
  git -C "$1" status --porcelain -uall | LC_ALL=C sort
}

mkdir -p "$TMP/fuera"
salida="$(cd "$REPO" && "$CODEX" --encargo - <<<"encargo" 2>&1)"
codigo=$?
comprobar "rechaza el checkout principal" "2" "$codigo"
contiene "el rechazo del checkout principal se explica" "$salida" "worktree enlazado"
comprobar "fuera de un repo git sale con 2" "2" "$(cd "$TMP/fuera" && "$CODEX" --encargo - <<<"encargo" >/dev/null 2>&1; echo $?)"
comprobar "los rechazos no registran eventos" "no" "$(existe "$ORQUESTA_DATOS/metricas.jsonl")"
comprobar "los rechazos no lanzan a Codex" "0" "$(llamadas)"
comprobar "sin argumentos es un error de uso" "2" "$("$CODEX" >/dev/null 2>&1; echo $?)"

WT1="$(nuevo_worktree uno)"
ESTADO1="$(estado_de "$WT1")"
comprobar "--clase inválida es un error de uso" "2" "$(correr "$WT1" --clase raro --encargo - <<<"x" >/dev/null 2>&1; echo $?)"
comprobar "--continuar no admite --clase" "2" "$(correr "$WT1" --clase normal --continuar "x" >/dev/null 2>&1; echo $?)"
comprobar "--adoptar no admite otras opciones" "2" "$(correr "$WT1" --adoptar --aparte >/dev/null 2>&1; echo $?)"
comprobar "--tiempo-max inválido es un error de uso" "2" "$(correr "$WT1" --tiempo-max cero --encargo - <<<"x" >/dev/null 2>&1; echo $?)"
comprobar "--encargo con un archivo inexistente sale con 2" "2" "$(correr "$WT1" --encargo "$TMP/no-existe.md" >/dev/null 2>&1; echo $?)"
comprobar "--cuenta con etiqueta desconocida sale con 2" "2" "$(correr "$WT1" --cuenta nadie --encargo - <<<"x" >/dev/null 2>&1; echo $?)"
comprobar "--continuar sin corrida previa sale con 2" "2" "$(correr "$WT1" --continuar "x" >/dev/null 2>&1; echo $?)"
comprobar "los errores de uso no lanzan a Codex" "0" "$(llamadas)"

export FALSO_MODELO_EFECTIVO=gpt-efectivo
export FALSO_ESFUERZO_EFECTIVO=xhigh
export FALSO_USADO=31.0
salida="$(correr "$WT1" --encargo - <<<"encargo de prueba" 2>"$TMP/error")"
codigo=$?
unset FALSO_MODELO_EFECTIVO FALSO_ESFUERZO_EFECTIVO
comprobar "corrida normal sale con 0" "0" "$codigo"
comprobar "sin nada por stderr" "" "$(cat "$TMP/error")"
comprobar "una sola llamada a codex" "1" "$(llamadas)"
INFORME1="$ESTADO1/codex-1.md"
comprobar "comando nuevo con los flags exactos y el modelo de config.toml" \
  "exec --ignore-user-config --json -C $WT1 -s workspace-write -c approval_policy=\"never\" -c sandbox_workspace_write.network_access=true -c model_reasoning_effort=\"high\" -m gpt-de-config -o $INFORME1 -" \
  "$(argv_de 1)"
comprobar "CODEX_HOME es la cuenta con más cuota libre" "$CODEX2" "$(cat "$FALSO_REGISTRO/llamada-1.home")"
comprobar "Codex corre en el worktree de la tarea" "$WT1" "$(cat "$FALSO_REGISTRO/llamada-1.cwd")"
instrucciones="$(cat "$FALSO_REGISTRO/llamada-1.stdin")"
contiene "las instrucciones llevan el preámbulo" "$instrucciones" "Eres el implementador de Orquesta y trabajas con Codex"
contiene "las instrucciones piden seguir los CLAUDE.md" "$instrucciones" "los CLAUDE.md de la raíz y de cada carpeta que tocas"
contiene "las instrucciones prohíben commitear" "$instrucciones" "No intentes commitear, hacer push ni abrir PR"
contiene "las instrucciones llevan las reglas del implementador" "$instrucciones" "Eres el implementador: ejecutas el plan que te da el director"
no_contiene "las instrucciones no llevan el frontmatter" "$instrucciones" "name: implementador"
contiene "las instrucciones cierran con el encargo" "$instrucciones" "## Encargo

encargo de prueba"

contiene "resumen: resultado, cuenta, modelo y esfuerzo efectivos" "$salida" "Codex: ok · cuenta codex-2 · gpt-efectivo (xhigh) · "
contiene "resumen: tokens con puntos de miles" "$salida" "Tokens: 3.000 de entrada (1.900 en caché) · 350 de salida"
contiene "resumen: cuota antes y después" "$salida" "Cuota: 7d 30 % → 31 %"
contiene "resumen: worktree y archivos" "$salida" "Worktree: $WT1 · 3 archivos con cambios"
contiene "resumen: ruta del informe" "$salida" "Informe: $INFORME1"
contiene "resumen: separador y contenido del informe" "$salida" "---
informe de codex, llamada 1"

EVENTO="$(ultimo_evento codex)"
comprobar "evento codex: tipo, clase y cuenta" "codex normal codex-2" "$(campo "$EVENTO" 'd["evento"] + " " + d["clase"] + " " + d["cuenta"]')"
comprobar "evento codex: modelo y esfuerzo del turn_context, no los pedidos" "gpt-efectivo xhigh" "$(campo "$EVENTO" 'd["modelo"] + " " + d["esfuerzo"]')"
comprobar "evento codex: sesión, ronda, salida y código" "019a0000-0000-7000-8000-000000000001 1 ok 0" \
  "$(campo "$EVENTO" 'd["sesion"] + " " + str(d["ronda"]) + " " + d["salida"] + " " + str(d["codigo"])')"
comprobar "evento codex: tokens sumados de los turn.completed" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" "$(campo "$EVENTO" 'd["tokens"]')"
comprobar "evento codex: cuota antes (cuenta con más libre)" "[{'minutos': 10080, 'usado': 30.0, 'reinicia': $FALSO_REINICIA}]" "$(campo "$EVENTO" 'd["cuota_antes"]')"
comprobar "evento codex: cuota después, del último rate_limits no nulo" "[{'minutos': 10080, 'usado': 31.0, 'reinicia': $FALSO_REINICIA}]" "$(campo "$EVENTO" 'd["cuota_despues"]')"
comprobar "evento codex: archivos con cambios" "['codex.bin', 'existente.txt', 'nuevo-codex.txt']" "$(campo "$EVENTO" 'sorted(d["archivos"])')"
comprobar "evento codex: ruta del informe" "$INFORME1" "$(campo "$EVENTO" 'd["informe"]')"
comprobar "evento codex: identidad de la tarea" "$REPO $WT1 $WT1 feat/uno" "$(campo "$EVENTO" 'd["repo"] + " " + d["tarea"] + " " + d["worktree"] + " " + d["rama"]')"
comprobar "evento codex: versión" "1" "$(campo "$EVENTO" 'd["v"]')"
comprobar "evento codex: con datos no lleva la marca de formato" "False" "$(campo "$EVENTO" '"formato" in d')"
comprobar "evento codex: segundos es un entero" "True" "$(campo "$EVENTO" 'isinstance(d["segundos"], int)')"
comprobar "queda el informe de Codex" "informe de codex, llamada 1" "$(cat "$INFORME1")"
contiene "queda el stdout crudo" "$(cat "$ESTADO1/codex-1.jsonl")" '"type": "thread.started"'
comprobar "queda el stderr de Codex" "advertencia de prueba" "$(cat "$ESTADO1/codex-1.err")"
comprobar "el pid se borra al terminar" "no" "$(existe "$ESTADO1/codex.pid")"
comprobar "codex.json guarda la corrida" \
  "019a0000-0000-7000-8000-000000000001 $CODEX2 codex-2 gpt-de-config high normal 1" \
  "$(campo "$(cat "$ESTADO1/codex.json")" 'd["sesion"] + " " + d["home"] + " " + d["cuenta"] + " " + d["modelo"] + " " + d["esfuerzo"] + " " + d["clase"] + " " + str(d["ronda"])')"
comprobar "codex.json guarda el acumulado de la sesión" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" \
  "$(campo "$(cat "$ESTADO1/codex.json")" 'd["acumulado"]')"
comprobar "el worktree de la tarea quedó con los cambios de Codex" " M existente.txt
?? codex.bin
?? nuevo-codex.txt" "$(estado_git "$WT1")"
comprobar "no hay commits ni worktrees nuevos" "inicial" "$(git -C "$WT1" log --format=%s -n 1)"

export FALSO_USADO=33.0
salida="$(correr "$WT1" --continuar "corrige X" 2>"$TMP/error")"
codigo=$?
unset FALSO_USADO
comprobar "--continuar sale con 0" "0" "$codigo"
INFORME2="$ESTADO1/codex-2.md"
comprobar "--continuar retoma la sesión con exec resume" \
  "exec resume --ignore-user-config --json -c sandbox_mode=\"workspace-write\" -c approval_policy=\"never\" -c sandbox_workspace_write.network_access=true -c model_reasoning_effort=\"high\" -m gpt-de-config -o $INFORME2 019a0000-0000-7000-8000-000000000001 -" \
  "$(argv_de 2)"
comprobar "--continuar usa la misma cuenta" "$CODEX2" "$(cat "$FALSO_REGISTRO/llamada-2.home")"
comprobar "--continuar corre en el mismo worktree" "$WT1" "$(cat "$FALSO_REGISTRO/llamada-2.cwd")"
instrucciones="$(cat "$FALSO_REGISTRO/llamada-2.stdin")"
contiene "--continuar manda las correcciones" "$instrucciones" "Correcciones del director:

corrige X

Al terminar, reporta con el mismo formato."
no_contiene "--continuar no repite las reglas" "$instrucciones" "Eres el implementador"
EVENTO="$(ultimo_evento codex)"
comprobar "evento de --continuar: ronda 2, misma sesión y cuenta" "2 019a0000-0000-7000-8000-000000000001 codex-2" \
  "$(campo "$EVENTO" 'str(d["ronda"]) + " " + d["sesion"] + " " + d["cuenta"]')"
comprobar "evento de --continuar: el último turn_context manda" "gpt-de-config high" "$(campo "$EVENTO" 'd["modelo"] + " " + d["esfuerzo"]')"
comprobar "evento de --continuar: cuota antes y después" "31.0 33.0" "$(campo "$EVENTO" 'str(d["cuota_antes"][0]["usado"]) + " " + str(d["cuota_despues"][0]["usado"])')"
contiene "resumen de --continuar" "$salida" "Cuota: 7d 31 % → 33 %"
contiene "el informe de la ronda 2" "$salida" "informe de codex, llamada 2"
comprobar "el turn.completed de la ronda 2 trae el acumulado de la sesión, como el real" "si" \
  "$(grep -q '"input_tokens": 6000' "$ESTADO1/codex-2.jsonl" && echo si || echo no)"
comprobar "la ronda 2 registra solo sus tokens, no el acumulado de la sesión" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" \
  "$(campo "$EVENTO" 'd["tokens"]')"
contiene "el resumen de la ronda 2 trae solo los tokens de la ronda" "$salida" "Tokens: 3.000 de entrada (1.900 en caché) · 350 de salida"
comprobar "codex.json pasa a guardar el acumulado de las dos rondas" "{'entrada': 6000, 'cache': 3800, 'salida': 700, 'razonamiento': 160}" \
  "$(campo "$(cat "$ESTADO1/codex.json")" 'd["acumulado"]')"
comprobar "codex.json sube la ronda" "2" "$(campo "$(cat "$ESTADO1/codex.json")" 'd["ronda"]')"
comprobar "el informe de la ronda 1 se conserva" "informe de codex, llamada 1" "$(cat "$INFORME1")"

WT2="$(nuevo_worktree parametros)"
ESTADO2="$(estado_de "$WT2")"
FALSO_USADO=60.0 correr "$WT2" --cuenta codex --clase mecánico --encargo - <<<"x" >/dev/null 2>&1
comprobar "--cuenta elige esa cuenta aunque tenga menos libre" "$CODEX1" "$(cat "$FALSO_REGISTRO/llamada-3.home")"
comprobar "una cuenta sin modelo en config.toml no pasa -m, y mecánico es medium" \
  "exec --ignore-user-config --json -C $WT2 -s workspace-write -c approval_policy=\"never\" -c sandbox_workspace_write.network_access=true -c model_reasoning_effort=\"medium\" -o $ESTADO2/codex-1.md -" \
  "$(argv_de 3)"
git config --file "$GIT_CONFIG_GLOBAL" orquesta.codexModelo gpt-forzado
FALSO_USADO=33.0 correr "$WT2" --clase dificil --encargo - <<<"x" >/dev/null 2>&1
git config --file "$GIT_CONFIG_GLOBAL" --unset orquesta.codexModelo
comprobar "orquesta.codexModelo manda sobre config.toml y difícil es xhigh" \
  "exec --ignore-user-config --json -C $WT2 -s workspace-write -c approval_policy=\"never\" -c sandbox_workspace_write.network_access=true -c model_reasoning_effort=\"xhigh\" -m gpt-forzado -o $ESTADO2/codex-1.md -" \
  "$(argv_de 4)"
comprobar "una corrida nueva en el mismo worktree vuelve a la ronda 1" "1" "$(campo "$(ultimo_evento codex)" 'd["ronda"]')"
printf 'encargo desde archivo\n' >"$TMP/encargo.md"
correr "$WT2" --encargo "$TMP/encargo.md" >/dev/null 2>&1
contiene "--encargo acepta un archivo" "$(cat "$FALSO_REGISTRO/llamada-5.stdin")" "## Encargo

encargo desde archivo"
salida="$(FALSO_ERROR_TRANSITORIO=1 correr "$WT2" --encargo - <<<"x" 2>/dev/null)"
codigo=$?
comprobar "un error transitorio que Codex supera no es un fallo" "0" "$codigo"
contiene "el resumen dice ok tras un error transitorio" "$salida" "Codex: ok · cuenta"
comprobar "el evento dice ok tras un error transitorio" "ok" "$(campo "$(ultimo_evento codex)" 'd["salida"]')"

CUENTAS_ORIGINALES="$ORQUESTA_CODEX_CUENTAS"
export ORQUESTA_CODEX_CUENTAS="$TMP/cuentas/.sin-sesion"
mkdir -p "$TMP/cuentas/.sin-sesion"
llamadas_antes="$(llamadas)"
comprobar "sin cuentas de Codex con sesión sale con 2" "2" "$(correr "$WT2" --encargo - <<<"x" >/dev/null 2>&1; echo $?)"
export ORQUESTA_CODEX_CUENTAS="$CUENTAS_ORIGINALES"
comprobar "sin cuentas no se lanza a Codex" "$llamadas_antes" "$(llamadas)"
SIN_CODEX="$TMP/sin-codex"
mkdir -p "$SIN_CODEX"
ln -s "$(command -v python3)" "$SIN_CODEX/python3"
ln -s "$(command -v git)" "$SIN_CODEX/git"
comprobar "sin codex en el PATH sale con 2" "2" "$(cd "$WT2" && env PATH="$SIN_CODEX:/usr/bin:/bin" "$CODEX" --encargo - <<<"x" >/dev/null 2>&1; echo $?)"

WT_SIN_INCLUDE="$(nuevo_worktree sin-include)"
rm "$WT_SIN_INCLUDE/.worktreeinclude"
comprobar "sin .worktreeinclude el aparte se crea igual" "0" "$(correr "$WT_SIN_INCLUDE" --aparte --encargo - <<<"x" >/dev/null 2>&1; echo $?)"
comprobar "sin .worktreeinclude no se copia nada ignorado" "no" "$(existe "$WT_SIN_INCLUDE--codex/.env")"

WT3="$(nuevo_worktree tope)"
ESTADO3="$(estado_de "$WT3")"
inicio_tope="$(date +%s)"
salida="$(FALSO_DORMIR=30 correr "$WT3" --tiempo-max 0.02 --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
duracion_tope=$(( $(date +%s) - inicio_tope ))
comprobar "al vencer el tope sale con 124" "124" "$codigo"
contiene "el resumen dice tiempo" "$salida" "Codex: tiempo · cuenta codex-2"
comprobar "el tope corta mucho antes que la espera del falso" "si" "$([ "$duracion_tope" -lt 20 ] && echo si || echo no)"
PID_FALSO="$(cat "$FALSO_REGISTRO/llamada-$(llamadas).pid")"
comprobar "el proceso de Codex ya no vive" "no" "$(kill -0 "$PID_FALSO" 2>/dev/null && echo si || echo no)"
EVENTO="$(ultimo_evento codex)"
comprobar "evento del tope: salida tiempo y código nulo" "tiempo None" "$(campo "$EVENTO" 'd["salida"] + " " + str(d["codigo"])')"
comprobar "evento del tope: conserva la sesión" "True" "$(campo "$EVENTO" 'd["sesion"] is not None')"
comprobar "el pid se borra tras el tope" "no" "$(existe "$ESTADO3/codex.pid")"
contiene "el resumen avisa que no hay informe" "$salida" "(Codex no dejó informe)"

WT_INTERRUMPIDA="$(nuevo_worktree interrumpida)"
ESTADO_INTERRUMPIDA="$(estado_de "$WT_INTERRUMPIDA")"
llamadas_antes="$(llamadas)"
(cd "$WT_INTERRUMPIDA" && FALSO_DORMIR=30 exec "$CODEX" --encargo -) <<<"x" >"$TMP/salida-interrumpida" 2>&1 &
PID_DE_ORQUESTA=$!
for _ in $(seq 1 100); do
  [ -s "$FALSO_REGISTRO/llamada-$((llamadas_antes + 1)).pid" ] && break
  sleep 0.1
done
PID_FALSO="$(cat "$FALSO_REGISTRO/llamada-$((llamadas_antes + 1)).pid")"
comprobar "antes de interrumpir, Codex está vivo" "si" "$(kill -0 "$PID_FALSO" 2>/dev/null && echo si || echo no)"
comprobar "antes de interrumpir, el pid de la corrida existe" "si" "$(existe "$ESTADO_INTERRUMPIDA/codex.pid")"
kill -TERM "$PID_DE_ORQUESTA"
wait "$PID_DE_ORQUESTA"
comprobar "interrumpido con SIGTERM sale con 1" "1" "$?"
comprobar "SIGTERM no deja a Codex huérfano" "no" "$(kill -0 "$PID_FALSO" 2>/dev/null && echo si || echo no)"
comprobar "SIGTERM borra el pid de la corrida" "no" "$(existe "$ESTADO_INTERRUMPIDA/codex.pid")"
comprobar "SIGTERM registra la corrida como fallo" "fallo $WT_INTERRUMPIDA" "$(campo "$(ultimo_evento codex)" 'd["salida"] + " " + d["worktree"]')"
contiene "SIGTERM igual imprime el resumen" "$(cat "$TMP/salida-interrumpida")" "Codex: fallo · cuenta codex-2"

WT4="$(nuevo_worktree fallos)"
salida="$(FALSO_FALLA=1 correr "$WT4" --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "un fallo de Codex sale con 1" "1" "$codigo"
contiene "el resumen trae el error del fallo" "$salida" "Error: fallo simulado"
comprobar "evento de fallo: salida y código" "fallo 1" "$(campo "$(ultimo_evento codex)" 'd["salida"] + " " + str(d["codigo"])')"

llamadas_antes="$(llamadas)"
codigo="$(correr "$WT4" --preparar 'exit 3' --encargo - <<<"x" >/dev/null 2>"$TMP/error"; echo $?)"
comprobar "si la preparación falla sale con 1" "1" "$codigo"
comprobar "si la preparación falla no se lanza a Codex" "$llamadas_antes" "$(llamadas)"
comprobar "la preparación fallida queda registrada" "exit 3 3" "$(campo "$(ultimo_evento preparacion)" 'd["comando"] + " " + str(d["codigo"])')"

WT5="$(nuevo_worktree concurrente)"
ESTADO5="$(estado_de "$WT5")"
mkdir -p "$ESTADO5"
sleep 60 &
DORMILON=$!
echo "$DORMILON" >"$ESTADO5/codex.pid"
llamadas_antes="$(llamadas)"
eventos_antes="$(cantidad_de_eventos codex)"
salida="$(correr "$WT5" --encargo - <<<"x" 2>&1)"
codigo=$?
comprobar "con un pid vivo sale con 2" "2" "$codigo"
contiene "el rechazo por pid vivo se explica" "$salida" "ya hay una corrida de Codex en curso"
comprobar "con un pid vivo no se lanza a Codex" "$llamadas_antes" "$(llamadas)"
comprobar "con un pid vivo no se registra un evento" "$eventos_antes" "$(cantidad_de_eventos codex)"
comprobar "el pid ajeno no se toca" "$DORMILON" "$(cat "$ESTADO5/codex.pid")"
kill "$DORMILON"
wait "$DORMILON" 2>/dev/null
DORMILON=""
comprobar "con un pid muerto la corrida sigue" "0" "$(correr "$WT5" --encargo - <<<"x" >/dev/null 2>&1; echo $?)"
comprobar "el pid viejo se reemplaza y se borra al terminar" "no" "$(existe "$ESTADO5/codex.pid")"

WT6="$(nuevo_worktree comparacion)"
APARTE="$WT6--codex"
ESTADO_DE_LA_TAREA="$(estado_de "$WT6")"
salida="$(correr "$WT6" --aparte --preparar 'mkdir -p dependencias && echo instalado >dependencias/instalado' --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "--aparte sale con 0" "0" "$codigo"
comprobar "--aparte crea el worktree <tarea>--codex" "si" "$(existe "$APARTE/.git")"
BLOQUE="$(git -C "$REPO" worktree list --porcelain | awk -v ruta="$APARTE" '$1 == "worktree" { dentro = ($2 == ruta) } dentro')"
contiene "el worktree aparte está desligado" "$BLOQUE" "detached"
contiene "el worktree aparte figura como bloqueado" "$BLOQUE" "locked"
comprobar "el bloqueo del worktree aparte lleva la razón" "orquesta-comparacion" "$(cat "$(git -C "$APARTE" rev-parse --absolute-git-dir)/locked")"
comprobar "copia los archivos del .worktreeinclude" "SECRETO" "$(cat "$APARTE/.env")"
comprobar "copia las carpetas del .worktreeinclude" "{}" "$(cat "$APARTE/config-local/a.json")"
comprobar "no copia lo que no está en el .worktreeinclude" "no" "$(existe "$APARTE/dependencias/pkg")"
comprobar "--preparar corre en el aparte" "instalado" "$(cat "$APARTE/dependencias/instalado")"
comprobar "--preparar no toca la tarea" "no" "$(existe "$WT6/dependencias/instalado")"
EVENTO="$(ultimo_evento preparacion)"
comprobar "la preparación queda registrada con el aparte" "0 $APARTE $WT6" "$(campo "$EVENTO" 'str(d["codigo"]) + " " + d["worktree"] + " " + d["tarea"]')"
comprobar "la preparación guarda el comando" "mkdir -p dependencias && echo instalado >dependencias/instalado" "$(campo "$EVENTO" 'd["comando"]')"
n="$(llamadas)"
ESTADO_DEL_APARTE="$(estado_de "$APARTE")"
comprobar "Codex corre con -C en el aparte" "-C $APARTE" "$(argv_de "$n" | grep -o -e "-C [^ ]*")"
comprobar "Codex corre con cwd en el aparte" "$APARTE" "$(cat "$FALSO_REGISTRO/llamada-$n.cwd")"
comprobar "los cambios de Codex quedan en el aparte" " M existente.txt
?? codex.bin
?? nuevo-codex.txt" "$(estado_git "$APARTE")"
comprobar "la tarea no recibe cambios de Codex" "" "$(git -C "$WT6" status --porcelain -uall)"
EVENTO="$(ultimo_evento codex)"
comprobar "el evento lleva la identidad del aparte" "$REPO $WT6 $APARTE feat/comparacion" "$(campo "$EVENTO" 'd["repo"] + " " + d["tarea"] + " " + d["worktree"] + " " + d["rama"]')"
comprobar "el estado vive en el git-dir del aparte" "si" "$(existe "$ESTADO_DEL_APARTE/codex.json")"
comprobar "la tarea no recibe el estado del aparte" "no" "$(existe "$ESTADO_DE_LA_TAREA/codex.json")"
contiene "el resumen nombra el aparte" "$salida" "Worktree: $APARTE · 3 archivos con cambios"

comprobar "--aparte con un aparte existente en una corrida nueva sale con 2" "2" "$(correr "$WT6" --aparte --encargo - <<<"x" >/dev/null 2>"$TMP/error"; echo $?)"
contiene "el rechazo sugiere --continuar" "$(cat "$TMP/error")" "usa --continuar o ciérralo"
comprobar "--aparte --continuar sale con 0" "0" "$(correr "$WT6" --aparte --continuar "ajusta" >/dev/null 2>&1; echo $?)"
n="$(llamadas)"
comprobar "--aparte --continuar retoma en el aparte" "$APARTE" "$(cat "$FALSO_REGISTRO/llamada-$n.cwd")"
comprobar "--aparte --continuar sube la ronda del aparte" "2 $APARTE" "$(campo "$(ultimo_evento codex)" 'str(d["ronda"]) + " " + d["worktree"]')"
comprobar "--continuar sin --aparte no mira el aparte" "2" "$(correr "$WT6" --continuar "x" >/dev/null 2>&1; echo $?)"

echo "cambio de sonnet" >>"$WT6/existente.txt"
echo "archivo nuevo de sonnet" >"$WT6/nuevo-sonnet.txt"
CAMBIOS_DEL_APARTE="$(estado_git "$APARTE")"
CONTENIDO_DEL_APARTE="$(cat "$APARTE/existente.txt")"
comprobar "sin aparte no se puede adoptar" "2" "$(correr "$WT1" --adoptar >/dev/null 2>&1; echo $?)"

git -C "$WT6" commit -q --allow-empty -m "avanza la tarea"
SONNET_ANTES="$(estado_git "$WT6")"
salida="$(correr "$WT6" --adoptar 2>&1)"
codigo=$?
comprobar "con HEAD distintos sale con 2" "2" "$codigo"
contiene "el rechazo por HEAD se explica" "$salida" "HEAD"
comprobar "el rechazo por HEAD no toca la tarea" "$SONNET_ANTES" "$(estado_git "$WT6")"
comprobar "el rechazo por HEAD no deja respaldos" "no" "$(existe "$ORQUESTA_DATOS/comparar")"
git -C "$WT6" reset -q --soft HEAD~1

sleep 60 &
DORMILON=$!
echo "$DORMILON" >"$ESTADO_DEL_APARTE/codex.pid"
comprobar "con Codex vivo en el aparte no se adopta" "2" "$(correr "$WT6" --adoptar >/dev/null 2>&1; echo $?)"
comprobar "el rechazo por Codex vivo no toca la tarea" "$SONNET_ANTES" "$(estado_git "$WT6")"
kill "$DORMILON"
wait "$DORMILON" 2>/dev/null
DORMILON=""
rm -f "$ESTADO_DEL_APARTE/codex.pid"

salida="$(GIT_CONFIG_COUNT=3 GIT_CONFIG_KEY_0=diff.noprefix GIT_CONFIG_VALUE_0=true GIT_CONFIG_KEY_1=apply.whitespace GIT_CONFIG_VALUE_1=fix GIT_CONFIG_KEY_2=color.ui GIT_CONFIG_VALUE_2=always correr "$WT6" --adoptar 2>"$TMP/error")"
codigo=$?
comprobar "--adoptar sale con 0 aunque la config de git pida otros prefijos, espacios y colores" "0" "$codigo"
comprobar "--adoptar no escribe por stderr" "" "$(cat "$TMP/error")"
comprobar "la tarea queda con exactamente los cambios de Codex" "$CAMBIOS_DEL_APARTE" "$(estado_git "$WT6")"
comprobar "el archivo versionado queda como en el aparte" "$CONTENIDO_DEL_APARTE" "$(cat "$WT6/existente.txt")"
comprobar "el archivo nuevo de Codex llega con sus espacios finales" "creado por codex   " "$(cat "$WT6/nuevo-codex.txt")"
comprobar "el archivo nuevo de Codex es idéntico al del aparte" "si" "$(cmp -s "$WT6/nuevo-codex.txt" "$APARTE/nuevo-codex.txt" && echo si || echo no)"
comprobar "el binario de Codex llega intacto" "si" "$(cmp -s "$WT6/codex.bin" "$APARTE/codex.bin" && echo si || echo no)"
comprobar "el archivo nuevo de Sonnet desaparece" "no" "$(existe "$WT6/nuevo-sonnet.txt")"
comprobar "los ignorados sobreviven: .env" "SECRETO" "$(cat "$WT6/.env")"
comprobar "los ignorados sobreviven: dependencias" "modulo" "$(cat "$WT6/dependencias/pkg/index.js")"
comprobar "los ignorados sobreviven: config-local" "{}" "$(cat "$WT6/config-local/a.json")"
comprobar "el aparte conserva sus cambios" "$CAMBIOS_DEL_APARTE" "$(estado_git "$APARTE")"
comprobar "el aparte no queda con nada preparado" "" "$(git -C "$APARTE" diff --cached --name-only)"
comprobar "la tarea no queda con nada preparado" "" "$(git -C "$WT6" diff --cached --name-only)"
comprobar "no usa stash" "" "$(git -C "$WT6" stash list)"
comprobar "el HEAD de la tarea no cambia" "inicial" "$(git -C "$WT6" log --format=%s -n 1)"
RESPALDO="$(ls "$ORQUESTA_DATOS"/comparar/*-sonnet.patch)"
PARCHE_DE_CODEX="$(ls "$ORQUESTA_DATOS"/comparar/*-codex.patch)"
comprobar "el respaldo lleva el nombre de la tarea y la fecha" "si" "$(basename "$RESPALDO" | grep -Eq '^comparacion-[0-9]{8}T[0-9]{6}-sonnet\.patch$' && echo si || echo no)"
contiene "el respaldo guarda el archivo nuevo de Sonnet" "$(cat "$RESPALDO")" "nuevo-sonnet.txt"
contiene "el respaldo guarda el cambio de Sonnet" "$(cat "$RESPALDO")" "+cambio de sonnet"
no_contiene "el respaldo no lleva lo de Codex" "$(cat "$RESPALDO")" "nuevo-codex.txt"
contiene "el parche de Codex lleva su archivo nuevo" "$(cat "$PARCHE_DE_CODEX")" "nuevo-codex.txt"
contiene "el parche de Codex lleva el binario" "$(cat "$PARCHE_DE_CODEX")" "GIT binary patch"
contiene "el resumen da la ruta del respaldo" "$salida" "Respaldo de lo que había en la tarea: $RESPALDO"
contiene "el resumen cuenta los archivos" "$salida" "3 archivos con cambios"
EVENTO="$(ultimo_evento adopcion)"
comprobar "el evento de adopción" "$RESPALDO $PARCHE_DE_CODEX ['codex.bin', 'existente.txt', 'nuevo-codex.txt'] $WT6" \
  "$(campo "$EVENTO" 'd["respaldo"] + " " + d["parche_codex"] + " " + str(sorted(d["archivos"])) + " " + d["worktree"]')"

sleep 1
echo "otra cosa" >"$WT6/nuevo-sonnet.txt"
comprobar "--adoptar también funciona desde el aparte" "0" "$(correr "$APARTE" --adoptar >/dev/null 2>&1; echo $?)"
comprobar "adoptar desde el aparte deja la tarea con los cambios de Codex" "$CAMBIOS_DEL_APARTE" "$(estado_git "$WT6")"
comprobar "cada adopción guarda su respaldo" "2" "$(ls "$ORQUESTA_DATOS"/comparar/*-sonnet.patch | wc -l | tr -d ' ')"

CODEX3="$TMP/cuentas/.codex-3"
CODEX4="$TMP/cuentas/.codex-4"
CODEX5="$TMP/cuentas/.codex-5"

reiniciar_cuentas() {
  rm -rf "$CODEX1/sessions" "$CODEX2/sessions" "$CODEX3/sessions" "$CODEX4/sessions" "$CODEX5/sessions"
  escribir_cuenta "$CODEX1" 60.0 previa-uno
  escribir_cuenta "$CODEX2" 30.0 previa-dos
  escribir_cuenta "$CODEX3" 40.0 previa-tres
  escribir_cuenta "$CODEX4" 50.0 previa-cuatro
  escribir_cuenta "$CODEX5" 55.0 previa-cinco
  export ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2"
}

sesion_de_la_llamada() {
  echo "019a0000-0000-7000-8000-$(printf '%012d' "$1")"
}

resumen_de_intentos() {
  campo "$1" '" ".join(e["cuenta"] + ":" + e["salida"] + ":" + str(e["ronda"]) for e in d)'
}

comprobar "el uso documenta la salida 3" "si" "$("$CODEX" 2>&1 | grep -q '3 Codex sin cuota' && echo si || echo no)"

reiniciar_cuentas
WT_A="$(nuevo_worktree acumulado-sin-registro)"
ESTADO_A="$(estado_de "$WT_A")"
FALSO_REGISTRO_EN_OTRO_LADO=1 correr "$WT_A" --encargo - <<<"x" >/dev/null 2>&1
comprobar "si no se encuentra el registro y no hay acumulado previo, la ronda 1 usa la suma de turn.completed tal cual" \
  "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" "$(campo "$(ultimo_evento codex)" 'd["tokens"]')"
comprobar "sin registro, codex.json guarda igual el acumulado de turn.completed" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" \
  "$(campo "$(cat "$ESTADO_A/codex.json")" 'd["acumulado"]')"
FALSO_REGISTRO_EN_OTRO_LADO=1 correr "$WT_A" --continuar "ajusta" >/dev/null 2>&1
comprobar "sin registro, la ronda 2 resta el acumulado previo guardado en codex.json" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" \
  "$(campo "$(ultimo_evento codex)" 'd["tokens"]')"
comprobar "sin registro, codex.json avanza al nuevo acumulado" "{'entrada': 6000, 'cache': 3800, 'salida': 700, 'razonamiento': 160}" \
  "$(campo "$(cat "$ESTADO_A/codex.json")" 'd["acumulado"]')"
python3 -c '
import json, sys
ruta = sys.argv[1]
datos = json.load(open(ruta))
del datos["acumulado"]
json.dump(datos, open(ruta, "w"))' "$ESTADO_A/codex.json"
FALSO_REGISTRO_EN_OTRO_LADO=1 correr "$WT_A" --continuar "otra vez" >/dev/null 2>&1
comprobar "sin registro ni acumulado previo, la suma de turn.completed va tal cual" "{'entrada': 9000, 'cache': 5700, 'salida': 1050, 'razonamiento': 240}" \
  "$(campo "$(ultimo_evento codex)" 'd["tokens"]')"

reiniciar_cuentas
WT_R1="$(nuevo_worktree relevo)"
ESTADO_R1="$(estado_de "$WT_R1")"
n0="$(llamadas)"
SESION_R1="$(sesion_de_la_llamada $((n0 + 1)))"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX1" correr "$WT_R1" --cuenta codex --encargo - <<<"encargo del relevo" 2>"$TMP/error")"
codigo=$?
comprobar "sin cuota en la primera cuenta, la corrida termina bien en la segunda" "0" "$codigo"
comprobar "el relevo no escribe por stderr" "" "$(cat "$TMP/error")"
comprobar "el relevo hace dos llamadas a codex" "$((n0 + 2))" "$(llamadas)"
comprobar "la primera llamada corre en la cuenta que se agota" "$CODEX1" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home")"
comprobar "el relevo corre en la otra cuenta" "$CODEX2" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).home")"
comprobar "el relevo reanuda la sesión con exec resume, sin -m si no había modelo" \
  "exec resume --ignore-user-config --json -c sandbox_mode=\"workspace-write\" -c approval_policy=\"never\" -c sandbox_workspace_write.network_access=true -c model_reasoning_effort=\"high\" -o $ESTADO_R1/codex-2.md $SESION_R1 -" \
  "$(argv_de $((n0 + 2)))"
comprobar "el relevo manda el aviso de cuota agotada" \
  "Se acabó la cuota de la cuenta anterior. Sigue donde quedaste, con el mismo encargo y el mismo formato de reporte." \
  "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).stdin")"
REGISTRO_EN_1="$CODEX1/sessions/2026/01/02/rollout-2026-01-02T00-00-00-$SESION_R1.jsonl"
REGISTRO_EN_2="$CODEX2/sessions/2026/01/02/rollout-2026-01-02T00-00-00-$SESION_R1.jsonl"
comprobar "el registro de la sesión se copia a la misma ruta de la otra cuenta" "si si" "$(existe "$REGISTRO_EN_1") $(existe "$REGISTRO_EN_2")"
TAMANO_ORIGINAL="$(wc -c <"$REGISTRO_EN_1" | tr -d ' ')"
comprobar "la copia arranca idéntica al original" "si" "$(head -c "$TAMANO_ORIGINAL" "$REGISTRO_EN_2" | cmp -s - "$REGISTRO_EN_1" && echo si || echo no)"
comprobar "la sesión reanudada sigue creciendo solo en la cuenta nueva" "si" "$([ "$(wc -c <"$REGISTRO_EN_2" | tr -d ' ')" -gt "$TAMANO_ORIGINAL" ] && echo si || echo no)"
EVENTOS="$(ultimos_eventos codex 2)"
comprobar "cada intento es su propio evento, con su cuenta y su ronda" "codex:sin_cuota:1 codex-2:ok:2" "$(resumen_de_intentos "$EVENTOS")"
comprobar "los dos eventos son de la misma sesión" "$SESION_R1 $SESION_R1" "$(campo "$EVENTOS" 'd[0]["sesion"] + " " + d[1]["sesion"]')"
comprobar "cada evento lleva solo los tokens de su intento: el agotado lo que gastó y el relevo lo suyo, sin el total copiado" "500 3000" \
  "$(campo "$EVENTOS" 'str(d[0]["tokens"]["entrada"]) + " " + str(d[1]["tokens"]["entrada"])')"
comprobar "el relevo ve el acumulado de la sesión en turn.completed, como el real" "si" \
  "$(grep -q '"input_tokens": 3500' "$ESTADO_R1/codex-2.jsonl" && echo si || echo no)"
comprobar "codex.json guarda el acumulado de la sesión tras el relevo" "{'entrada': 3500, 'cache': 2100, 'salida': 400, 'razonamiento': 90}" \
  "$(campo "$(cat "$ESTADO_R1/codex.json")" 'd["acumulado"]')"
comprobar "el evento del intento agotado queda con el código de salida de Codex" "1" "$(campo "$EVENTOS" 'd[0]["codigo"]')"
comprobar "el intento agotado deja la cuota de su cuenta en 100" "100.0" "$(campo "$EVENTOS" 'd[0]["cuota_despues"][0]["usado"]')"
comprobar "el relevo mide la cuota de antes en la cuenta nueva, no en el registro copiado" "30.0 31.0" \
  "$(campo "$EVENTOS" 'str(d[1]["cuota_antes"][0]["usado"]) + " " + str(d[1]["cuota_despues"][0]["usado"])')"
comprobar "codex.json queda con la cuenta y la sesión vigentes" "codex-2 $CODEX2 $SESION_R1 2" \
  "$(campo "$(cat "$ESTADO_R1/codex.json")" 'd["cuenta"] + " " + d["home"] + " " + d["sesion"] + " " + str(d["ronda"])')"
comprobar "el encargo original queda guardado en encargo.md" "encargo del relevo" "$(cat "$ESTADO_R1/encargo.md")"
contiene "el resumen avisa el cambio de cuenta" "$salida" "Cambio de cuenta: codex → codex-2 (1 de 3)"
contiene "el resumen cuenta el intento agotado" "$salida" "Codex: sin_cuota · cuenta codex · "
contiene "el resumen trae el error de cuota del intento agotado" "$salida" "Error: You've hit your usage limit."
contiene "el resumen final es el de la cuenta nueva" "$salida" "Codex: ok · cuenta codex-2 · "
contiene "el informe es el de la llamada del relevo" "$salida" "informe de codex, llamada $((n0 + 2))"
no_contiene "con relevo exitoso no se dice que no hay cuota" "$salida" "sin cuota en todas las cuentas"
comprobar "el worktree conserva el trabajo de los dos intentos" "2" "$(grep -c '^codex ' "$WT_R1/existente.txt")"
comprobar "el pid se borra tras el relevo" "no" "$(existe "$ESTADO_R1/codex.pid")"

reiniciar_cuentas
WT_R2="$(nuevo_worktree relevo-modelo)"
ESTADO_R2="$(estado_de "$WT_R2")"
n0="$(llamadas)"
SESION_R2="$(sesion_de_la_llamada $((n0 + 1)))"
FALSO_SIN_CUOTA_EN="$CODEX2" correr "$WT_R2" --clase dificil --encargo - <<<"x" >/dev/null 2>&1
comprobar "el relevo vuelve a la otra cuenta" "$CODEX2 $CODEX1" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home") $(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).home")"
comprobar "el relevo conserva el mismo modelo y esfuerzo aunque la cuenta nueva no configure modelo" \
  "exec resume --ignore-user-config --json -c sandbox_mode=\"workspace-write\" -c approval_policy=\"never\" -c sandbox_workspace_write.network_access=true -c model_reasoning_effort=\"xhigh\" -m gpt-de-config -o $ESTADO_R2/codex-2.md $SESION_R2 -" \
  "$(argv_de $((n0 + 2)))"
EVENTOS="$(ultimos_eventos codex 2)"
comprobar "el evento del relevo trae el modelo y el esfuerzo efectivos" "gpt-de-config xhigh" "$(campo "$EVENTOS" 'd[1]["modelo"] + " " + d[1]["esfuerzo"]')"
comprobar "codex.json conserva modelo, esfuerzo y clase pedidos" "gpt-de-config xhigh dificil" \
  "$(campo "$(cat "$ESTADO_R2/codex.json")" 'd["modelo"] + " " + d["esfuerzo"] + " " + d["clase"]')"
comprobar "el registro se copia a la cuenta sin config.toml" "si" "$(existe "$CODEX1/sessions/2026/01/02/rollout-2026-01-02T00-00-00-$SESION_R2.jsonl")"

reiniciar_cuentas
WT_R3="$(nuevo_worktree relevo-sin-pisar)"
n0="$(llamadas)"
SESION_R3="$(sesion_de_la_llamada $((n0 + 1)))"
YA_EXISTE="$CODEX1/sessions/2026/01/02/rollout-2026-01-02T00-00-00-$SESION_R3.jsonl"
mkdir -p "$(dirname "$YA_EXISTE")"
printf 'no pisar\n' >"$YA_EXISTE"
FALSO_SIN_CUOTA_EN="$CODEX2" correr "$WT_R3" --encargo - <<<"x" >/dev/null 2>&1
comprobar "el relevo no pisa un registro que ya existe en la cuenta nueva" "no pisar" "$(head -n 1 "$YA_EXISTE")"
comprobar "el relevo igual reanuda con ese registro" "$((n0 + 2))" "$(llamadas)"

reiniciar_cuentas
WT_R4="$(nuevo_worktree relevo-sin-sesion-en-la-cuenta)"
ESTADO_R4="$(estado_de "$WT_R4")"
n0="$(llamadas)"
SESION_R4="$(sesion_de_la_llamada $((n0 + 1)))"
SESION_R4_NUEVA="$(sesion_de_la_llamada $((n0 + 3)))"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX2" FALSO_RESUME_FALLA=1 correr "$WT_R4" --encargo - <<<"encargo del reemplazo" 2>"$TMP/error")"
codigo=$?
comprobar "si no se puede reanudar, la corrida nueva termina bien" "0" "$codigo"
comprobar "son tres llamadas: la agotada, el resume fallido y la corrida nueva" "$((n0 + 3))" "$(llamadas)"
comprobar "la segunda llamada intenta reanudar" "exec resume" "$(argv_de $((n0 + 2)) | cut -d' ' -f1-2)"
comprobar "la tercera llamada es una corrida nueva con -C en la misma cuenta" "-C $WT_R4 $CODEX1" \
  "$(argv_de $((n0 + 3)) | grep -o -e "-C [^ ]*") $(cat "$FALSO_REGISTRO/llamada-$((n0 + 3)).home")"
instrucciones="$(cat "$FALSO_REGISTRO/llamada-$((n0 + 3)).stdin")"
contiene "la corrida nueva lleva el preámbulo y las reglas" "$instrucciones" "Eres el implementador de Orquesta y trabajas con Codex"
contiene "la corrida nueva lleva el encargo original y el aviso de intento a medias" "$instrucciones" "## Encargo

encargo del reemplazo

Un intento anterior quedó a medias en este worktree: revisa \`git status\` y \`git diff\`, y completa sin rehacer lo que esté bien."
EVENTOS="$(ultimos_eventos codex 3)"
comprobar "tres eventos: cuota, reanudación fallida y corrida nueva" "codex-2:sin_cuota:1 codex:fallo:2 codex:ok:3" "$(resumen_de_intentos "$EVENTOS")"
comprobar "el evento de la reanudación fallida lleva la sesión que se intentó retomar" "$SESION_R4" "$(campo "$EVENTOS" 'd[1]["sesion"]')"
comprobar "una reanudación que no escribió nada no se atribuye la cuota de la cuenta anterior" "60.0 None" \
  "$(campo "$EVENTOS" 'str(d[1]["cuota_antes"][0]["usado"]) + " " + str(d[1]["cuota_despues"])')"
comprobar "la corrida nueva del relevo conserva la cuota de antes de la cuenta y mide la de después" "60.0 31.0" \
  "$(campo "$EVENTOS" 'str(d[2]["cuota_antes"][0]["usado"]) + " " + str(d[2]["cuota_despues"][0]["usado"])')"
comprobar "la corrida nueva abre otra sesión" "$SESION_R4_NUEVA" "$(campo "$EVENTOS" 'd[2]["sesion"]')"
comprobar "codex.json queda con la cuenta y la sesión de la corrida nueva" "codex $SESION_R4_NUEVA 3" \
  "$(campo "$(cat "$ESTADO_R4/codex.json")" 'd["cuenta"] + " " + d["sesion"] + " " + str(d["ronda"])')"
comprobar "el encargo original sigue guardado" "encargo del reemplazo" "$(cat "$ESTADO_R4/encargo.md")"
contiene "el resumen avisa que se pasa a una corrida nueva" "$salida" "No se pudo reanudar la sesión en codex: corrida nueva con el encargo original"

reiniciar_cuentas
WT_R5="$(nuevo_worktree relevo-sin-hilo)"
n0="$(llamadas)"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX2" FALSO_SIN_HILO=1 correr "$WT_R5" --encargo - <<<"encargo sin hilo" 2>"$TMP/error")"
codigo=$?
comprobar "si la cuenta se agota antes de abrir sesión, sigue una corrida nueva" "0" "$codigo"
comprobar "sin sesión no se intenta reanudar" "$((n0 + 2))" "$(llamadas)"
comprobar "la segunda llamada es una corrida nueva" "exec --ignore-user-config" "$(argv_de $((n0 + 2)) | cut -d' ' -f1-2)"
contiene "la corrida nueva lleva el encargo y el aviso" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).stdin")" "encargo sin hilo

Un intento anterior quedó a medias en este worktree"
comprobar "el evento del intento sin sesión la deja en null" "None" "$(campo "$(ultimos_eventos codex 2)" 'd[0]["sesion"]')"

for par in mecanico:medium normal:high dificil:max; do
  clase="${par%%:*}"
  esfuerzo_de_sonnet="${par##*:}"
  reiniciar_cuentas
  WT_R6="$(nuevo_worktree "agotadas-$clase")"
  ESTADO_R6="$(estado_de "$WT_R6")"
  n0="$(llamadas)"
  salida="$(FALSO_SIN_CUOTA=1 correr "$WT_R6" --clase "$clase" --encargo - <<<"x" 2>"$TMP/error")"
  codigo=$?
  comprobar "$clase: sin cuota en ninguna cuenta sale con 3" "3" "$codigo"
  comprobar "$clase: la última línea manda seguir con Sonnet y el esfuerzo equivalente" \
    "Sigue con: orquesta:implementador model=sonnet effort=$esfuerzo_de_sonnet" "$(printf '%s\n' "$salida" | tail -n 1)"
  contiene "$clase: el resumen dice que no queda cuota" "$salida" "Codex sin cuota en todas las cuentas"
  comprobar "$clase: se probaron las dos cuentas, cada una con su evento" "codex-2:sin_cuota:1 codex:sin_cuota:2" "$(resumen_de_intentos "$(ultimos_eventos codex 2)")"
  comprobar "$clase: solo dos llamadas a codex" "$((n0 + 2))" "$(llamadas)"
  comprobar "$clase: el worktree conserva lo que hizo Codex" " M existente.txt
?? codex.bin
?? nuevo-codex.txt" "$(estado_git "$WT_R6")"
  comprobar "$clase: codex.json queda con la última cuenta intentada" "codex 2" \
    "$(campo "$(cat "$ESTADO_R6/codex.json")" 'd["cuenta"] + " " + str(d["ronda"])')"
  comprobar "$clase: sin nada por stderr" "" "$(cat "$TMP/error")"
  comprobar "$clase: el pid se borra" "no" "$(existe "$ESTADO_R6/codex.pid")"
done
contiene "el resumen final de la salida 3 trae su informe o el aviso de que no hay" "$salida" "---
(Codex no dejó informe)
Sigue con:"

reiniciar_cuentas
export ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2:$CODEX3:$CODEX4:$CODEX5"
WT_R7="$(nuevo_worktree tope-de-relevos)"
n0="$(llamadas)"
salida="$(FALSO_SIN_CUOTA=1 correr "$WT_R7" --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "con cuentas de sobra, el tope corta a las 3 conmutaciones" "3" "$codigo"
comprobar "el tope son cuatro intentos: el primero y tres relevos" "$((n0 + 4))" "$(llamadas)"
comprobar "cada relevo va a la cuenta con más libre que queda" "codex-2:sin_cuota:1 codex-3:sin_cuota:2 codex-4:sin_cuota:3 codex-5:sin_cuota:4" \
  "$(resumen_de_intentos "$(ultimos_eventos codex 4)")"
contiene "se avisan los tres cambios" "$salida" "Cambio de cuenta: codex-4 → codex-5 (3 de 3)"
contiene "el aviso del tope" "$salida" "Codex sin cuota: se llegó al tope de 3 cambios de cuenta"
no_contiene "con el tope no se dice que todas las cuentas están agotadas" "$salida" "en todas las cuentas"
comprobar "con el tope también se manda seguir con Sonnet" "Sigue con: orquesta:implementador model=sonnet effort=high" "$(printf '%s\n' "$salida" | tail -n 1)"

reiniciar_cuentas
WT_R8="$(nuevo_worktree agotada-con-cuota-aparente)"
n0="$(llamadas)"
salida="$(FALSO_SIN_CUOTA=1 FALSO_USADO_SIN_CUOTA=50 correr "$WT_R8" --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "una cuenta agotada en esta corrida no se vuelve a elegir aunque su registro muestre cuota" "3" "$codigo"
comprobar "no hay ida y vuelta entre las cuentas agotadas" "$((n0 + 2))" "$(llamadas)"
contiene "se dice que no queda cuota en ninguna" "$salida" "Codex sin cuota en todas las cuentas"

reiniciar_cuentas
escribir_cuenta "$CODEX3" 10.0 previa-tres
escribir_cuenta "$CODEX4" 100.0 previa-cuatro
export ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2:$CODEX3:$CODEX4"
WT_R9="$(nuevo_worktree relevo-elige)"
n0="$(llamadas)"
FALSO_SIN_CUOTA_EN="$CODEX2" correr "$WT_R9" --cuenta codex-2 --encargo - <<<"x" >/dev/null 2>&1
comprobar "el relevo relee la cuota: elige la de más libre y salta la que está en 0" "$CODEX2 $CODEX3" \
  "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home") $(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).home")"
comprobar "la cuenta sin cuota ni se prueba" "$((n0 + 2))" "$(llamadas)"

reiniciar_cuentas
escribir_cuenta "$CODEX4" 100.0 previa-cuatro
export ORQUESTA_CODEX_CUENTAS="$CODEX2:$CODEX4"
WT_R9B="$(nuevo_worktree relevo-sin-libre)"
n0="$(llamadas)"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX2" correr "$WT_R9B" --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "si la otra cuenta tiene 0% libre no se la usa y sale con 3" "3" "$codigo"
comprobar "la cuenta en 0% libre no recibe ninguna llamada" "$((n0 + 1))" "$(llamadas)"
contiene "se dice que no queda cuota en ninguna" "$salida" "Codex sin cuota en todas las cuentas"

reiniciar_cuentas
printf '{"timestamp":"2026-01-01T00:00:01.000Z","type":"event_msg","payload":{"type":"token_count","info":null,"rate_limits":{"primary":{"used_percent":100.0,"window_minutes":10080,"resets_at":%s},"secondary":null,"plan_type":"pro"}}}\n' \
  "$((AHORA - 3600))" >"$CODEX4/sessions/2026/01/01/rollout-2026-01-01T00-00-00-previa-cuatro.jsonl"
export ORQUESTA_CODEX_CUENTAS="$CODEX2:$CODEX4"
WT_R9C="$(nuevo_worktree relevo-ventana-vencida)"
n0="$(llamadas)"
FALSO_SIN_CUOTA_EN="$CODEX2" correr "$WT_R9C" --cuenta codex-2 --encargo - <<<"x" >/dev/null 2>&1
comprobar "una cuenta cuya ventana ya se reinició cuenta como libre para el relevo" "$CODEX2 $CODEX4" \
  "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home") $(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).home")"

reiniciar_cuentas
WT_R10="$(nuevo_worktree relevo-al-continuar)"
ESTADO_R10="$(estado_de "$WT_R10")"
correr "$WT_R10" --encargo - <<<"encargo de continuar" >/dev/null 2>&1
SESION_R10="$(campo "$(cat "$ESTADO_R10/codex.json")" 'd["sesion"]')"
n1="$(llamadas)"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX2" FALSO_USADO_SIN_CUOTA=50 correr "$WT_R10" --continuar "arregla X" 2>"$TMP/error")"
codigo=$?
comprobar "--continuar que se queda sin cuota sigue en la otra cuenta" "0" "$codigo"
comprobar "--continuar: la ronda sigue contando intentos" "codex-2:sin_cuota:2 codex:ok:3" "$(resumen_de_intentos "$(ultimos_eventos codex 2)")"
contiene "--continuar: el primer intento manda las correcciones" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).stdin")" "arregla X"
comprobar "--continuar: el relevo reanuda la misma sesión en la otra cuenta con el mismo modelo y esfuerzo" \
  "exec resume --ignore-user-config --json -c sandbox_mode=\"workspace-write\" -c approval_policy=\"never\" -c sandbox_workspace_write.network_access=true -c model_reasoning_effort=\"high\" -m gpt-de-config -o $ESTADO_R10/codex-3.md $SESION_R10 -" \
  "$(argv_de $((n1 + 2)))"
comprobar "--continuar: el relevo corre en la otra cuenta" "$CODEX1" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 2)).home")"
comprobar "--continuar: codex.json queda con la cuenta del relevo" "codex $SESION_R10 3" \
  "$(campo "$(cat "$ESTADO_R10/codex.json")" 'd["cuenta"] + " " + d["sesion"] + " " + str(d["ronda"])')"
comprobar "--continuar no toca encargo.md" "encargo de continuar" "$(cat "$ESTADO_R10/encargo.md")"

n2="$(llamadas)"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX1" FALSO_RESUME_FALLA_EN="$CODEX2" FALSO_USADO_SIN_CUOTA=50 correr "$WT_R10" --continuar "otra corrección" 2>"$TMP/error")"
codigo=$?
comprobar "--continuar: si el relevo no puede reanudar, termina con una corrida nueva" "0" "$codigo"
comprobar "--continuar: tres llamadas más" "$((n2 + 3))" "$(llamadas)"
contiene "--continuar: la corrida nueva lleva el encargo, las correcciones y el aviso" "$(cat "$FALSO_REGISTRO/llamada-$((n2 + 3)).stdin")" "## Encargo

encargo de continuar

Correcciones del director:

otra corrección

Un intento anterior quedó a medias en este worktree: revisa \`git status\` y \`git diff\`, y completa sin rehacer lo que esté bien."
comprobar "--continuar: la corrida nueva queda en la cuenta del relevo" "codex-2" "$(campo "$(cat "$ESTADO_R10/codex.json")" 'd["cuenta"]')"

rm "$ESTADO_R10/encargo.md"
n3="$(llamadas)"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX2" FALSO_RESUME_FALLA_EN="$CODEX1" FALSO_USADO_SIN_CUOTA=50 correr "$WT_R10" --continuar "sin encargo guardado" 2>"$TMP/error")"
codigo=$?
comprobar "sin encargo.md y sin poder reanudar, sale con 1" "1" "$codigo"
contiene "sin encargo.md se explica por stderr" "$(cat "$TMP/error")" "falta el encargo original (encargo.md)"
comprobar "sin encargo.md no se lanza la corrida nueva" "$((n3 + 2))" "$(llamadas)"

reiniciar_cuentas
export ORQUESTA_CODEX_CUENTAS="$CODEX2"
WT_R12="$(nuevo_worktree una-sola-cuenta)"
salida="$(FALSO_SIN_CUOTA=1 correr "$WT_R12" --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "con una sola cuenta que se agota sale con 3" "3" "$codigo"
contiene "con una sola cuenta también se dice que no queda cuota" "$salida" "Codex sin cuota en todas las cuentas"
comprobar "con una sola cuenta la última línea es la de Sonnet" "Sigue con: orquesta:implementador model=sonnet effort=high" "$(printf '%s\n' "$salida" | tail -n 1)"
reiniciar_cuentas
export ORQUESTA_CODEX_CUENTAS="$CODEX1:$CODEX2"
WT_V="$(nuevo_worktree revision)"
ESTADO_V="$(estado_de "$WT_V")"
printf 'linea inicial\nlinea cambiada en la revision\n' >"$WT_V/existente.txt"
printf 'contenido del archivo nuevo\n' >"$WT_V/nuevo-en-revision.txt"
ESTADO_GIT_V="$(estado_git "$WT_V")"
n0="$(llamadas)"
EVENTOS_CODEX_ANTES="$(cantidad_de_eventos codex)"
salida="$(correr "$WT_V" --revisar 2>"$TMP/error")"
codigo=$?
comprobar "--revisar sale con 0" "0" "$codigo"
comprobar "--revisar no escribe por stderr" "" "$(cat "$TMP/error")"
comprobar "--revisar hace una sola llamada" "$((n0 + 1))" "$(llamadas)"
comprobar "--revisar arma exec review en solo lectura, sin -s ni -C, con el modelo de config.toml y - al final" \
  "exec review --ignore-user-config --json -c sandbox_mode=\"read-only\" -c approval_policy=\"never\" -c model_reasoning_effort=\"high\" -m gpt-de-config -o $ESTADO_V/revision-1.md -" \
  "$(argv_de $((n0 + 1)))"
comprobar "--revisar no pasa -s, -C ni --uncommitted" "no" "$(argv_de $((n0 + 1)) | grep -q -e ' -s \| -C \|--uncommitted' && echo si || echo no)"
comprobar "--revisar usa la cuenta con más cuota libre" "$CODEX2" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home")"
comprobar "--revisar corre con cwd en el worktree de la tarea" "$WT_V" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).cwd")"
instrucciones="$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).stdin")"
contiene "sin encargo guardado se revisa según el objetivo del diff" "$instrucciones" "Revisa este cambio sin commitear según el objetivo que se desprende del diff.

Archivos tocados:"
no_contiene "sin encargo guardado no se habla de encargo" "$instrucciones" "contra el encargo"
contiene "el pedido lista los archivos tocados, el modificado y el nuevo" "$instrucciones" "Archivos tocados:
- existente.txt
- nuevo-en-revision.txt
"
contiene "el pedido lleva el diff del archivo modificado" "$instrucciones" "+linea cambiada en la revision"
contiene "el pedido lleva el diff del archivo nuevo sin seguimiento" "$instrucciones" "+contenido del archivo nuevo"
contiene "el diff va en un bloque diff después del rótulo" "$instrucciones" "Diff completo (git diff HEAD y los archivos nuevos):
\`\`\`diff
diff --git a/existente.txt b/existente.txt"
contiene "el pedido pide leer solo el diff y juntar las lecturas" "$instrucciones" "Lee solo el diff, esos archivos y la guía del proyecto (AGENTS.md o CLAUDE.md). Abre otro archivo únicamente para confirmar un hallazgo concreto; no recorras el repo. Cada comando cuenta: junta en uno solo varias lecturas (rangos con sed -n, no archivos enteros), recorta las salidas largas y corre las verificaciones que necesites juntas, una sola vez.

Criterios:"
no_contiene "con el diff en el pedido no se manda a buscar los cambios" "$instrucciones" "git status"
no_contiene "el pedido no lleva lo ignorado por git" "$instrucciones" "SECRETO"
contiene "las instrucciones llevan los cinco criterios" "$instrucciones" "- Objetivo: cumple cada punto del encargo y nada más.
- Correcto: casos borde, errores, datos existentes y concurrencia si aplica.
- Pruebas: prueban el comportamiento pedido y en un fix fallan sin el cambio.
- Simple: sin código de más ni abstracciones que sobren, y reusa lo existente.
- Reglas: las del proyecto (AGENTS.md o CLAUDE.md)."
contiene "las instrucciones cierran pidiendo hallazgos con ruta:línea" "$instrucciones" "No cambies archivos. Reporta cada hallazgo con ruta:línea, si es bloqueante o menor, y por qué. Si no hay hallazgos, dilo."
contiene "el resumen dice revisión, cuenta, modelo y esfuerzo" "$salida" "Revisión de Codex: ok · cuenta codex-2 · gpt-de-config (high) · "
contiene "el resumen lee los tokens del registro hijo" "$salida" "Tokens: 3.000 de entrada (1.900 en caché) · 350 de salida"
contiene "el resumen lee la cuota del registro hijo" "$salida" "Cuota: 7d 30 % → 31 %"
contiene "el resumen nombra el worktree sin contar archivos" "$salida" "Worktree: $WT_V
"
no_contiene "el resumen de la revisión no cuenta archivos" "$salida" "archivos con cambios"
contiene "el resumen da la ruta del informe" "$salida" "Informe: $ESTADO_V/revision-1.md"
contiene "el resumen trae el informe después del separador" "$salida" "---
informe de revisión, llamada $((n0 + 1))"
EVENTO="$(ultimo_evento revision)"
comprobar "evento revision: cuenta, modelo, esfuerzo, salida y código" "codex-2 gpt-de-config high ok 0" \
  "$(campo "$EVENTO" 'd["cuenta"] + " " + d["modelo"] + " " + d["esfuerzo"] + " " + d["salida"] + " " + str(d["codigo"])')"
comprobar "evento revision: sesión de thread.started" "$(sesion_de_la_llamada $((n0 + 1)))" "$(campo "$EVENTO" 'd["sesion"]')"
comprobar "evento revision: tokens del registro hijo aunque turn.completed venga en cero" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" "$(campo "$EVENTO" 'd["tokens"]')"
comprobar "evento revision: cuota antes y después" "30.0 31.0" "$(campo "$EVENTO" 'str(d["cuota_antes"][0]["usado"]) + " " + str(d["cuota_despues"][0]["usado"])')"
comprobar "evento revision: sin ronda ni archivos" "False False" "$(campo "$EVENTO" 'str("ronda" in d) + " " + str("archivos" in d)')"
comprobar "evento revision: con datos no lleva la marca de formato" "False" "$(campo "$EVENTO" '"formato" in d')"
comprobar "evento revision: ruta del informe" "$ESTADO_V/revision-1.md" "$(campo "$EVENTO" 'd["informe"]')"
comprobar "evento revision: identidad de la tarea" "$REPO $WT_V $WT_V feat/revision" "$(campo "$EVENTO" 'd["repo"] + " " + d["tarea"] + " " + d["worktree"] + " " + d["rama"]')"
comprobar "--revisar no registra eventos codex" "$EVENTOS_CODEX_ANTES" "$(cantidad_de_eventos codex)"
comprobar "quedan revision-1.md, .jsonl y .err" "si si si" "$(existe "$ESTADO_V/revision-1.md") $(existe "$ESTADO_V/revision-1.jsonl") $(existe "$ESTADO_V/revision-1.err")"
comprobar "--revisar no toca codex.json" "no" "$(existe "$ESTADO_V/codex.json")"
comprobar "--revisar no toca encargo.md" "no" "$(existe "$ESTADO_V/encargo.md")"
comprobar "--revisar no deja pid" "no" "$(existe "$ESTADO_V/codex.pid")"
comprobar "--revisar no deja cambios en el worktree" "$ESTADO_GIT_V" "$(estado_git "$WT_V")"

correr "$WT_V" --encargo - <<<"encargo para revisar" >/dev/null 2>&1
CODEX_JSON_ANTES="$(cat "$ESTADO_V/codex.json")"
n1="$(llamadas)"
correr "$WT_V" --revisar >/dev/null 2>&1
contiene "con encargo guardado se revisa contra él" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).stdin")" "Revisa este cambio sin commitear contra el encargo:

encargo para revisar

Archivos tocados:"
no_contiene "con encargo guardado no se habla del diff como objetivo" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).stdin")" "según el objetivo que se desprende del diff"
comprobar "la segunda revisión usa el número siguiente" "$ESTADO_V/revision-2.md" "$(campo "$(ultimo_evento revision)" 'd["informe"]')"
comprobar "--revisar no cambia codex.json" "$CODEX_JSON_ANTES" "$(cat "$ESTADO_V/codex.json")"
comprobar "--revisar no cambia encargo.md" "encargo para revisar" "$(cat "$ESTADO_V/encargo.md")"

n1="$(llamadas)"
correr "$WT_V" --revisar --cuenta codex >/dev/null 2>&1
comprobar "--cuenta elige esa cuenta para la revisión" "$CODEX1" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).home")"
comprobar "una cuenta sin modelo no pasa -m en la revisión" "exec review --ignore-user-config --json -c sandbox_mode=\"read-only\" -c approval_policy=\"never\" -c model_reasoning_effort=\"high\" -o $ESTADO_V/revision-3.md -" \
  "$(argv_de $((n1 + 1)))"

n1="$(llamadas)"
correr "$WT_V" --revisar --encargo - <<<"encargo directo" >/dev/null 2>&1
contiene "--revisar --encargo manda sobre encargo.md" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).stdin")" "contra el encargo:

encargo directo

Archivos tocados:"
no_contiene "--revisar --encargo no usa el encargo guardado" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).stdin")" "encargo para revisar"
comprobar "--revisar --encargo no toca encargo.md" "encargo para revisar" "$(cat "$ESTADO_V/encargo.md")"
printf 'encargo desde archivo de revisión\n' >"$TMP/encargo-revision.md"
correr "$WT_V" --revisar --encargo "$TMP/encargo-revision.md" >/dev/null 2>&1
contiene "--revisar --encargo acepta un archivo" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 2)).stdin")" "contra el encargo:

encargo desde archivo de revisión"
n1="$(llamadas)"
comprobar "--revisar --encargo vacío sale con 2" "2" "$(correr "$WT_V" --revisar --encargo - <<<"   " >/dev/null 2>&1; echo $?)"
comprobar "--revisar --encargo con un archivo inexistente sale con 2" "2" "$(correr "$WT_V" --revisar --encargo "$TMP/no-existe.md" >/dev/null 2>&1; echo $?)"
comprobar "los encargos inválidos de --revisar no lanzan a Codex" "$n1" "$(llamadas)"

n1="$(llamadas)"
salida="$(FALSO_REVISION_HIJOS=2 correr "$WT_V" --revisar 2>/dev/null)"
EVENTO="$(ultimo_evento revision)"
comprobar "varios registros hijos suman sus tokens" "{'entrada': 6000, 'cache': 3800, 'salida': 700, 'razonamiento': 160}" "$(campo "$EVENTO" 'd["tokens"]')"
comprobar "la cuota sale del último registro hijo" "32.0" "$(campo "$EVENTO" 'd["cuota_despues"][0]["usado"]')"

WT_SM="$(nuevo_worktree revision-sin-encargo-guardado)"
correr "$WT_SM" --revisar --encargo - <<<"encargo de sonnet" >/dev/null 2>&1
comprobar "--revisar --encargo funciona sin encargo.md" "contra el encargo:" "$(grep -o 'contra el encargo:' "$FALSO_REGISTRO/llamada-$(llamadas).stdin")"
comprobar "--revisar --encargo no crea encargo.md" "no" "$(existe "$(estado_de "$WT_SM")/encargo.md")"

WT_GD="$(nuevo_worktree revision-diff-grande)"
printf 'archivo chico\n' >"$WT_GD/chico.txt"
correr "$WT_GD" --revisar --encargo - <<<"encargo con diff grande" >/dev/null 2>&1
contiene "con un archivo nuevo chico el pedido lleva los archivos tocados" "$(cat "$FALSO_REGISTRO/llamada-$(llamadas).stdin")" "Archivos tocados:
- chico.txt"
python3 -c 'print("\n".join("é" * 50 for _ in range(1600)))' >"$WT_GD/enorme.txt"
correr "$WT_GD" --revisar --encargo - <<<"encargo con diff grande" >/dev/null 2>&1
instrucciones="$(cat "$FALSO_REGISTRO/llamada-$(llamadas).stdin")"
contiene "con un diff de más de 150.000 caracteres el pedido es el de siempre" "$instrucciones" "Revisa los cambios sin commitear de este worktree (git status, git diff HEAD para lo staged y lo no staged, y los archivos nuevos sin seguimiento) contra este encargo:

encargo con diff grande

Criterios:"
no_contiene "con un diff grande el pedido no lista archivos" "$instrucciones" "Archivos tocados:"
no_contiene "con un diff grande el pedido no lleva el diff" "$instrucciones" "éééééééééé"
no_contiene "con un diff grande el pedido no trae la consigna de leer solo el diff" "$instrucciones" "Lee solo el diff"
contiene "con un diff grande el pedido sigue cerrando con los criterios y el cierre" "$instrucciones" "No cambies archivos. Reporta cada hallazgo"

WT_BO="$(nuevo_worktree revision-bordes)"
head -c 200000 /dev/zero >"$WT_BO/volcado.bin"
printf 'contenido del archivo guion\n' >"$WT_BO/-"
printf 'texto\n```\notro texto\n' >"$WT_BO/cercos.md"
printf '*.conv diff=conv\n' >"$WT_BO/.gitattributes"
printf 'texto del archivo conv\n' >"$WT_BO/nuevo.conv"
git -C "$REPO" config diff.conv.textconv "printf CONVERTIDO; cat"
printf '#!/bin/sh\necho EXTERNO\n' >"$TMP/diff-externo.sh"
chmod +x "$TMP/diff-externo.sh"
GIT_EXTERNAL_DIFF="$TMP/diff-externo.sh" correr "$WT_BO" --revisar >/dev/null 2>&1
instrucciones="$(cat "$FALSO_REGISTRO/llamada-$(llamadas).stdin")"
contiene "con archivos nuevos de borde el pedido es el nuevo" "$instrucciones" "Archivos tocados:"
contiene "un binario grande no fuerza el pedido de siempre y se resume en una línea" "$instrucciones" "Binary files /dev/null and b/volcado.bin differ"
contiene "un archivo nuevo llamado - muestra su contenido" "$instrucciones" "+contenido del archivo guion"
contiene "el cerco es más largo que las comillas del diff al abrir" "$instrucciones" "
\`\`\`\`diff
"
contiene "el cerco es más largo que las comillas del diff al cerrar" "$instrucciones" "
\`\`\`\`

Lee solo el diff"
no_contiene "el diff externo no entra en el pedido" "$instrucciones" "EXTERNO"
no_contiene "el textconv no entra en el pedido" "$instrucciones" "CONVERTIDO"
contiene "el archivo con textconv entra con su contenido real" "$instrucciones" "+texto del archivo conv"
git -C "$REPO" config --unset diff.conv.textconv

WT_AN="$(nuevo_worktree revision-repo-anidado)"
mkdir "$WT_AN/sub"
git -C "$WT_AN/sub" init -q
printf 'dentro\n' >"$WT_AN/sub/a.txt"
printf 'null\n' >"$WT_AN/sub/null"
correr "$WT_AN" --revisar >/dev/null 2>&1
instrucciones="$(cat "$FALSO_REGISTRO/llamada-$(llamadas).stdin")"
contiene "con un repo anidado sin seguimiento el pedido es el de siempre" "$instrucciones" "Revisa los cambios sin commitear de este worktree (git status, git diff HEAD para lo staged y lo no staged, y los archivos nuevos sin seguimiento) según el objetivo que se desprende del diff."
no_contiene "con un repo anidado el pedido no lista archivos" "$instrucciones" "Archivos tocados:"

for caso in "2026-01-03:al día siguiente" "2026-01-05:tres días después"; do
  FALSO_DIA_DEL_HIJO="${caso%%:*}" correr "$WT_V" --revisar >/dev/null 2>&1
  comprobar "una hija escrita ${caso#*:} suma sus tokens" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" "$(campo "$(ultimo_evento revision)" 'd["tokens"]')"
  comprobar "una hija escrita ${caso#*:} da la cuota" "31.0" "$(campo "$(ultimo_evento revision)" 'd["cuota_despues"][0]["usado"]')"
done
reiniciar_cuentas
WT_MES="$(nuevo_worktree revision-cambio-de-mes)"
FALSO_DIA_DEL_PADRE=2026-01-31 FALSO_DIA_DEL_HIJO=2026-02-01 correr "$WT_MES" --revisar >/dev/null 2>&1
comprobar "una hija del 1 de febrero suma sus tokens al padre del 31 de enero" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" "$(campo "$(ultimo_evento revision)" 'd["tokens"]')"
comprobar "una hija de otro mes da la cuota" "31.0" "$(campo "$(ultimo_evento revision)" 'd["cuota_despues"][0]["usado"]')"

reiniciar_cuentas
WT_V2="$(nuevo_worktree revision-relevo)"
ESTADO_V2="$(estado_de "$WT_V2")"
n0="$(llamadas)"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX2" correr "$WT_V2" --revisar 2>"$TMP/error")"
codigo=$?
comprobar "si se acaba la cuota de la primera cuenta, la revisión termina bien en la otra" "0" "$codigo"
comprobar "el cambio de cuenta lanza la revisión de nuevo" "$((n0 + 2))" "$(llamadas)"
comprobar "la primera llamada corre en la cuenta que se agota y la segunda en la otra" "$CODEX2 $CODEX1" \
  "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home") $(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).home")"
comprobar "la segunda llamada es exec review, no resume" "exec review" "$(argv_de $((n0 + 2)) | cut -d' ' -f1-2)"
comprobar "la segunda llamada manda las mismas instrucciones" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).stdin")" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 2)).stdin")"
contiene "el resumen avisa el cambio de cuenta" "$salida" "Cambio de cuenta: codex-2 → codex (1 de 3)"
contiene "el resumen cuenta el intento agotado" "$salida" "Revisión de Codex: sin_cuota · cuenta codex-2 · "
contiene "el resumen final es el de la cuenta nueva" "$salida" "Revisión de Codex: ok · cuenta codex · "
EVENTOS="$(ultimos_eventos revision 2)"
comprobar "cada intento es su propio evento revision" "codex-2:sin_cuota codex:ok" "$(campo "$EVENTOS" '" ".join(e["cuenta"] + ":" + e["salida"] for e in d)')"
comprobar "el intento agotado lee tokens y cuota de su registro hijo" "500 100.0" "$(campo "$EVENTOS" 'str(d[0]["tokens"]["entrada"]) + " " + str(d[0]["cuota_despues"][0]["usado"])')"
comprobar "el relevo mide la cuota de antes en la cuenta nueva" "60.0 31.0" "$(campo "$EVENTOS" 'str(d[1]["cuota_antes"][0]["usado"]) + " " + str(d[1]["cuota_despues"][0]["usado"])')"
comprobar "cada intento guarda su propio revision-N" "si si" "$(existe "$ESTADO_V2/revision-1.jsonl") $(existe "$ESTADO_V2/revision-2.jsonl")"
comprobar "el informe del resumen es el del relevo" "informe de revisión, llamada $((n0 + 2))" "$(cat "$ESTADO_V2/revision-2.md")"

reiniciar_cuentas
WT_V3="$(nuevo_worktree revision-sin-cuota)"
n0="$(llamadas)"
salida="$(FALSO_SIN_CUOTA=1 correr "$WT_V3" --revisar 2>"$TMP/error")"
codigo=$?
comprobar "sin cuota en ninguna cuenta la revisión sale con 3" "3" "$codigo"
comprobar "la última línea manda seguir con Explore" "Sigue con: Explore model=sonnet effort=high" "$(printf '%s\n' "$salida" | tail -n 1)"
contiene "el resumen dice que no queda cuota" "$salida" "Codex sin cuota en todas las cuentas"
comprobar "se probaron las dos cuentas" "$((n0 + 2))" "$(llamadas)"
comprobar "sin cuota no queda pid" "no" "$(existe "$(estado_de "$WT_V3")/codex.pid")"
comprobar "sin cuota sin nada por stderr" "" "$(cat "$TMP/error")"

reiniciar_cuentas
WT_V4="$(nuevo_worktree revision-fallos)"
comprobar "un fallo de Codex en la revisión sale con 1" "1" "$(FALSO_FALLA=1 correr "$WT_V4" --revisar >/dev/null 2>&1; echo $?)"
comprobar "el evento revision registra el fallo" "fallo" "$(campo "$(ultimo_evento revision)" 'd["salida"]')"
salida="$(FALSO_DORMIR=30 correr "$WT_V4" --revisar --tiempo-max 0.02 2>/dev/null)"
comprobar "al vencer el tope la revisión sale con 124" "124" "$?"
comprobar "el evento revision registra el tope" "tiempo" "$(campo "$(ultimo_evento revision)" 'd["salida"]')"

reiniciar_cuentas
WT_V5="$(nuevo_worktree revision-aparte)"
APARTE_V="$WT_V5--codex"
n0="$(llamadas)"
comprobar "--revisar --aparte sin aparte sale con 2" "2" "$(correr "$WT_V5" --revisar --aparte >/dev/null 2>&1; echo $?)"
comprobar "--revisar --aparte sin aparte no lanza a Codex" "$n0" "$(llamadas)"
WT_PL="$(nuevo_worktree revision-carpeta-comun)"
mkdir -p "$WT_PL--codex"
n2="$(llamadas)"
salida="$(correr "$WT_PL" --revisar --aparte 2>&1)"
comprobar "una carpeta común con el nombre del aparte se rechaza con 2" "2" "$?"
contiene "el rechazo explica que no es un worktree enlazado" "$salida" "no es un worktree enlazado"
comprobar "una carpeta común como aparte no lanza a Codex" "$n2" "$(llamadas)"
comprobar "--continuar --aparte también rechaza la carpeta común" "2" "$(correr "$WT_PL" --aparte --continuar "x" >/dev/null 2>&1; echo $?)"
rm -rf "$WT_PL--codex"
correr "$WT_V5" --aparte --encargo - <<<"encargo del aparte" >/dev/null 2>&1
n1="$(llamadas)"
salida="$(correr "$WT_V5" --revisar --aparte 2>"$TMP/error")"
codigo=$?
comprobar "--revisar --aparte sale con 0" "0" "$codigo"
comprobar "--revisar --aparte corre en el aparte" "$APARTE_V" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).cwd")"
contiene "--revisar --aparte usa el encargo del aparte" "$(cat "$FALSO_REGISTRO/llamada-$((n1 + 1)).stdin")" "contra el encargo:

encargo del aparte"
comprobar "--revisar --aparte guarda el informe en el estado del aparte" "si no" "$(existe "$(estado_de "$APARTE_V")/revision-1.md") $(existe "$(estado_de "$WT_V5")/revision-1.md")"
comprobar "el evento revision lleva la identidad del aparte" "$REPO $WT_V5 $APARTE_V" "$(campo "$(ultimo_evento revision)" 'd["repo"] + " " + d["tarea"] + " " + d["worktree"]')"
contiene "el resumen nombra el aparte" "$salida" "Worktree: $APARTE_V
"

n0="$(llamadas)"
salida="$(cd "$REPO" && "$CODEX" --revisar 2>&1)"
comprobar "--revisar rechaza el checkout principal" "2" "$?"
contiene "el rechazo del checkout principal se explica" "$salida" "worktree enlazado"
comprobar "el rechazo del checkout principal no lanza a Codex" "$n0" "$(llamadas)"

WT_V6="$(nuevo_worktree revision-candado)"
ESTADO_V6="$(estado_de "$WT_V6")"
mkdir -p "$ESTADO_V6"
sleep 60 &
DORMILON=$!
echo "$DORMILON" >"$ESTADO_V6/codex.pid"
n0="$(llamadas)"
eventos_antes="$(cantidad_de_eventos revision)"
salida="$(correr "$WT_V6" --revisar 2>&1)"
comprobar "con Codex implementando, --revisar sale con 2" "2" "$?"
contiene "el rechazo por candado se explica" "$salida" "ya hay una corrida de Codex en curso"
comprobar "con el candado tomado no se lanza a Codex" "$n0" "$(llamadas)"
comprobar "con el candado tomado no se registra un evento" "$eventos_antes" "$(cantidad_de_eventos revision)"
comprobar "el pid ajeno no se toca" "$DORMILON" "$(cat "$ESTADO_V6/codex.pid")"
kill "$DORMILON"
wait "$DORMILON" 2>/dev/null
DORMILON=""

n0="$(llamadas)"
comprobar "--revisar no admite --preparar junto a --encargo" "2" "$(correr "$WT_V6" --revisar --encargo - --preparar true <<<"x" >/dev/null 2>&1; echo $?)"
comprobar "--revisar no admite --continuar" "2" "$(correr "$WT_V6" --revisar --continuar "x" >/dev/null 2>&1; echo $?)"
comprobar "--revisar no admite --adoptar" "2" "$(correr "$WT_V6" --revisar --adoptar >/dev/null 2>&1; echo $?)"
comprobar "--revisar no admite --clase" "2" "$(correr "$WT_V6" --revisar --clase normal >/dev/null 2>&1; echo $?)"
comprobar "--revisar no admite --preparar" "2" "$(correr "$WT_V6" --revisar --preparar true >/dev/null 2>&1; echo $?)"
comprobar "--revisar con --tiempo-max inválido sale con 2" "2" "$(correr "$WT_V6" --revisar --tiempo-max cero >/dev/null 2>&1; echo $?)"
comprobar "--revisar con --cuenta desconocida sale con 2" "2" "$(correr "$WT_V6" --revisar --cuenta nadie >/dev/null 2>&1; echo $?)"
comprobar "los errores de uso de --revisar no lanzan a Codex" "$n0" "$(llamadas)"
comprobar "el uso documenta --revisar" "si" "$("$CODEX" 2>&1 | grep -q -e '--revisar' && echo si || echo no)"

reiniciar_cuentas
WT_H="$(nuevo_worktree hijos-en-corrida)"
ESTADO_H="$(estado_de "$WT_H")"
FALSO_HIJO_DE_CORRIDA=1 correr "$WT_H" --encargo - <<<"x" >/dev/null 2>&1
comprobar "una corrida normal suma los tokens de sus registros hijos" "{'entrada': 3100, 'cache': 1900, 'salida': 360, 'razonamiento': 80}" "$(campo "$(ultimo_evento codex)" 'd["tokens"]')"
comprobar "el acumulado guardado incluye a los hijos" "{'entrada': 3100, 'cache': 1900, 'salida': 360, 'razonamiento': 80}" "$(campo "$(cat "$ESTADO_H/codex.json")" 'd["acumulado"]')"
FALSO_HIJO_DE_CORRIDA=1 correr "$WT_H" --continuar "ajusta" >/dev/null 2>&1
comprobar "la ronda siguiente suma solo lo nuevo de la sesión y de sus hijos" "{'entrada': 3100, 'cache': 1900, 'salida': 360, 'razonamiento': 80}" "$(campo "$(ultimo_evento codex)" 'd["tokens"]')"
comprobar "el acumulado guardado sigue sumando hijos" "{'entrada': 6200, 'cache': 3800, 'salida': 720, 'razonamiento': 160}" "$(campo "$(cat "$ESTADO_H/codex.json")" 'd["acumulado"]')"
correr "$WT_H" --continuar "ajusta otra vez" >/dev/null 2>&1
comprobar "una ronda sin hijos nuevos no cuenta los viejos" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" "$(campo "$(ultimo_evento codex)" 'd["tokens"]')"

FALTA_DE_ENTRADA="info.total_token_usage.input_tokens"
AVISO_DE_ENTRADA="Tokens: formato desconocido (falta $FALTA_DE_ENTRADA) · revisa con orquesta-formatos"

reiniciar_cuentas
WT_F="$(nuevo_worktree formato-desconocido)"
ESTADO_F="$(estado_de "$WT_F")"
salida="$(FALSO_SIN_INPUT_TOKENS=1 correr "$WT_F" --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "con un rollout sin input_tokens la corrida termina bien" "0" "$codigo"
comprobar "con un rollout sin input_tokens no escribe por stderr" "" "$(cat "$TMP/error")"
contiene "el resumen dice formato desconocido y qué falta, no ceros" "$salida" "$AVISO_DE_ENTRADA"
no_contiene "el resumen no muestra tokens en cero" "$salida" "de entrada"
EVENTO="$(ultimo_evento codex)"
comprobar "el evento guarda tokens en null" "None" "$(campo "$EVENTO" 'd["tokens"]')"
comprobar "el evento guarda la marca de formato con lo que falta" "{'estado': 'desconocido', 'falta': ['$FALTA_DE_ENTRADA']}" "$(campo "$EVENTO" 'd["formato"]')"
comprobar "el evento sigue trayendo la cuota y el resto de los datos" "ok codex-2" "$(campo "$EVENTO" 'd["salida"] + " " + d["cuenta"]')"
comprobar "no se inventa un acumulado en codex.json" "None" "$(campo "$(cat "$ESTADO_F/codex.json")" 'd["acumulado"]')"

reiniciar_cuentas
WT_FR="$(nuevo_worktree formato-desconocido-revision)"
salida="$(FALSO_SIN_INPUT_TOKENS=1 correr "$WT_FR" --revisar 2>"$TMP/error")"
codigo=$?
comprobar "con una hija sin input_tokens la revisión termina bien" "0" "$codigo"
contiene "la revisión dice formato desconocido y qué falta, no ceros" "$salida" "$AVISO_DE_ENTRADA"
EVENTO="$(ultimo_evento revision)"
comprobar "el evento revision guarda tokens en null y la marca" "None {'estado': 'desconocido', 'falta': ['$FALTA_DE_ENTRADA']}" \
  "$(campo "$EVENTO" 'str(d["tokens"]) + " " + str(d["formato"])')"

reiniciar_cuentas
WT_FS="$(nuevo_worktree revision-sin-hija)"
salida="$(FALSO_REVISION_HIJOS=0 correr "$WT_FS" --revisar 2>"$TMP/error")"
codigo=$?
comprobar "una revisión sin sesión hija termina con el código de Codex" "0" "$codigo"
contiene "una revisión sin sesión hija no da ceros: falta session_meta.parent_thread_id" "$salida" \
  "Tokens: formato desconocido (falta session_meta.parent_thread_id) · revisa con orquesta-formatos"
comprobar "el evento de la revisión sin hija guarda tokens en null y la marca" "None ['session_meta.parent_thread_id']" \
  "$(campo "$(ultimo_evento revision)" 'str(d["tokens"]) + " " + str(d["formato"]["falta"])')"

reiniciar_cuentas
WT_FN="$(nuevo_worktree revision-sin-registro)"
salida="$(FALSO_REVISION_SIN_REGISTRO=1 correr "$WT_FN" --revisar 2>"$TMP/error")"
contiene "sin registro la revisión usa la suma de los eventos del stream" "$salida" "Tokens: 3.000 de entrada (1.900 en caché) · 350 de salida"
EVENTO="$(ultimo_evento revision)"
comprobar "sin registro el evento guarda la suma del stream y ninguna marca" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80} False" \
  "$(campo "$EVENTO" 'str(d["tokens"]) + " " + str("formato" in d)')"

reiniciar_cuentas
WT_SI="$(nuevo_worktree sin-info)"
salida="$(FALSO_SIN_INFO=1 correr "$WT_SI" --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "con un token_count sin la clave info la corrida termina bien" "0" "$codigo"
contiene "sin la clave info el resumen dice formato desconocido y no cae al respaldo del stream" "$salida" \
  "Tokens: formato desconocido (falta info) · revisa con orquesta-formatos"
comprobar "sin la clave info el evento guarda tokens en null y la marca con la clave" "None ['info']" \
  "$(campo "$(ultimo_evento codex)" 'str(d["tokens"]) + " " + str(d["formato"]["falta"])')"
WT_IN="$(nuevo_worktree info-nulo)"
FALSO_INFO_NULO=1 correr "$WT_IN" --encargo - <<<"x" >/dev/null 2>&1
comprobar "un info null explícito sigue siendo sin datos: usa el respaldo del stream, sin marca" \
  "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80} False" \
  "$(campo "$(ultimo_evento codex)" 'str(d["tokens"]) + " " + str("formato" in d)')"

reiniciar_cuentas
WT_SIR="$(nuevo_worktree sin-info-revision)"
salida="$(FALSO_SIN_INFO=1 correr "$WT_SIR" --revisar 2>"$TMP/error")"
contiene "sin la clave info la revisión dice formato desconocido y no da ceros" "$salida" \
  "Tokens: formato desconocido (falta info) · revisa con orquesta-formatos"
comprobar "sin la clave info el evento de la revisión guarda tokens en null y la marca" "None ['info']" \
  "$(campo "$(ultimo_evento revision)" 'str(d["tokens"]) + " " + str(d["formato"]["falta"])')"

reiniciar_cuentas
WT_SP="$(nuevo_worktree sin-payload)"
salida="$(FALSO_SIN_PAYLOAD=1 correr "$WT_SP" --encargo - <<<"x" 2>"$TMP/error")"
contiene "con eventos sin payload los tokens son formato desconocido y dicen qué falta" "$salida" \
  "Tokens: formato desconocido (falta payload) · revisa con orquesta-formatos"
comprobar "con eventos sin payload el evento guarda tokens en null y la marca" "None ['payload']" \
  "$(campo "$(ultimo_evento codex)" 'str(d["tokens"]) + " " + str(d["formato"]["falta"])')"

reiniciar_cuentas
WT_CP="$(nuevo_worktree continuar-sin-payload)"
ESTADO_CP="$(estado_de "$WT_CP")"
correr "$WT_CP" --encargo - <<<"x" >/dev/null 2>&1
comprobar "la primera ronda deja el acumulado de la sesión" "{'entrada': 3000, 'cache': 1900, 'salida': 350, 'razonamiento': 80}" \
  "$(campo "$(cat "$ESTADO_CP/codex.json")" 'd["acumulado"]')"
salida="$(FALSO_SIN_PAYLOAD=1 correr "$WT_CP" --continuar "ajusta" 2>"$TMP/error")"
codigo=$?
comprobar "--continuar con un conteo sin payload termina bien" "0" "$codigo"
contiene "un conteo sin payload no reusa el anterior: los tokens son formato desconocido, no cero" "$salida" \
  "Tokens: formato desconocido (falta payload) · revisa con orquesta-formatos"
no_contiene "el resumen de esa ronda no publica tokens en cero" "$salida" "de entrada"
comprobar "la métrica de esa ronda guarda tokens en null y la marca" "None ['payload'] 2" \
  "$(campo "$(ultimo_evento codex)" 'str(d["tokens"]) + " " + str(d["formato"]["falta"]) + " " + str(d["ronda"])')"
comprobar "esa ronda no deja un acumulado inventado en codex.json" "None" "$(campo "$(cat "$ESTADO_CP/codex.json")" 'd["acumulado"]')"

escribir_cuenta_desconocida() {
  local home="$1" id="$2"
  mkdir -p "$home/sessions/2026/01/01"
  echo '{}' >"$home/auth.json"
  printf '%s\n' \
    '{"timestamp":"2026-01-01T00:00:00.000Z","type":"session_meta","payload":{"id":"previa"}}' \
    '{"timestamp":"2026-01-01T00:00:01.000Z","type":"event_msg","payload":{"type":"token_count","info":null,"rate_limits":{"primary":{"usado":5,"window_minutes":10080},"secondary":null,"plan_type":"pro"}}}' \
    >"$home/sessions/2026/01/01/rollout-2026-01-01T00-00-00-$id.jsonl"
}

reiniciar_cuentas
rm -rf "$CODEX2/sessions"
escribir_cuenta_desconocida "$CODEX2" previa-dos
WT_E1="$(nuevo_worktree cuenta-desconocida)"
n0="$(llamadas)"
correr "$WT_E1" --encargo - <<<"x" >/dev/null 2>&1
comprobar "una cuenta con formato desconocido no se elige aunque la otra tenga menos cuota libre" "$CODEX1" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home")"
WT_E2="$(nuevo_worktree cuenta-desconocida-pedida)"
n0="$(llamadas)"
correr "$WT_E2" --cuenta codex-2 --encargo - <<<"x" >/dev/null 2>&1
comprobar "con --cuenta se respeta la pedida aunque tenga formato desconocido" "$CODEX2" "$(cat "$FALSO_REGISTRO/llamada-$((n0 + 1)).home")"
rm -rf "$CODEX1/sessions" "$CODEX2/sessions"
escribir_cuenta_desconocida "$CODEX1" previa-uno
escribir_cuenta_desconocida "$CODEX2" previa-dos
WT_E3="$(nuevo_worktree todas-desconocidas)"
n0="$(llamadas)"
salida="$(correr "$WT_E3" --encargo - <<<"x" 2>&1)"
codigo=$?
comprobar "con todas las cuentas en formato desconocido y sin --cuenta se rechaza con 2" "2" "$codigo"
contiene "el rechazo manda a revisar con orquesta-formatos" "$salida" "revisa con orquesta-formatos"
comprobar "el rechazo no lanza a Codex" "$n0" "$(llamadas)"

reiniciar_cuentas
rm -rf "$CODEX2/sessions"
escribir_cuenta_desconocida "$CODEX2" previa-dos
WT_E4="$(nuevo_worktree relevo-sin-cuenta-legible)"
n0="$(llamadas)"
salida="$(FALSO_SIN_CUOTA_EN="$CODEX1" correr "$WT_E4" --cuenta codex --encargo - <<<"x" 2>"$TMP/error")"
codigo=$?
comprobar "el relevo no pasa a una cuenta con formato desconocido y sale con 3" "3" "$codigo"
comprobar "el relevo no lanza a la cuenta con formato desconocido" "$((n0 + 1))" "$(llamadas)"
contiene "se dice que no queda cuota en las cuentas legibles" "$salida" "Codex sin cuota en todas las cuentas"

reiniciar_cuentas

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
