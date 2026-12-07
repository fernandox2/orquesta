#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1

export HOME="$TMP/home"
mkdir -p "$HOME"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null
export ORQUESTA_ZSHRC="$HOME/.zshrc"

PLUGIN="$TMP/plugin"
cp -R "$AQUI/plugin" "$PLUGIN"
INICIO="$PLUGIN/bin/orquesta-inicio"
REGISTRO="$TMP/registro-limpieza"
cat >"$PLUGIN/bin/orquesta-limpiar" <<'FALSO'
#!/bin/sh
echo "$PWD $*" >"$REGISTRO_DE_LIMPIEZA"
sleep 3
FALSO
chmod +x "$PLUGIN/bin/orquesta-limpiar"
export REGISTRO_DE_LIMPIEZA="$REGISTRO"

CUENTA="$HOME/.claude-prueba"
CUENTA_SIN_COPIA="$HOME/.claude-sin-copia"
CWD="$TMP/proyecto"
mkdir -p "$CUENTA" "$CUENTA_SIN_COPIA" "$CWD"
CWD_FISICO="$(cd "$CWD" && pwd -P)"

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

inicio_con() {
  printf '{"source":"%s","cwd":"%s"}' "$1" "$CWD" | CLAUDE_CONFIG_DIR="$CUENTA" "$INICIO"
}

esperar_registro() {
  local intento
  for intento in $(seq 1 50); do
    [ -s "$REGISTRO" ] && return 0
    sleep 0.1
  done
  return 1
}

verificar_reglas() {
  python3 -c '
import json, sys
salida = json.loads(sys.argv[1])
reglas = open(sys.argv[2], encoding="utf-8").read()
contexto = salida["hookSpecificOutput"]
assert contexto["hookEventName"] == "SessionStart", contexto
assert contexto["additionalContext"] == reglas
assert 0 < len(contexto["additionalContext"]) < 10000, len(contexto["additionalContext"])
assert contexto["additionalContext"].startswith("# Orquesta: reglas del director")
' "$1" "$AQUI/plugin/reglas.md"
}

for origen in clear compact resume; do
  salida="$(inicio_con "$origen"; echo "codigo=$?")"
  if [ "$origen" = resume ]; then
    comprobar "resume no imprime nada y sale con 0" "codigo=0" "$salida"
  else
    codigo="${salida##*codigo=}"
    json="${salida%codigo=*}"
    comprobar "$origen sale con 0" "0" "$codigo"
    if verificar_reglas "$json"; then echo "ok   $origen imprime JSON válido con las reglas"; else echo "FALLA $origen: JSON o reglas inválidos"; fallos=$((fallos + 1)); fi
  fi
done
sleep 0.5
comprobar "la limpieza no se lanza en clear, compact ni resume" "no" "$([ -e "$REGISTRO" ] && echo si || echo no)"

verificar_reglas_de_codex() {
  python3 -c '
import json, sys
contexto = json.loads(sys.argv[1])["hookSpecificOutput"]["additionalContext"]
reglas = open(sys.argv[2], encoding="utf-8").read()
codex = open(sys.argv[3], encoding="utf-8").read()
assert contexto.startswith(reglas), "empieza con las reglas del director"
assert contexto.endswith(codex), "termina con las reglas de Codex"
assert "## Modo mixto: Claude + Codex" in contexto
assert 0 < len(contexto) < 10000, len(contexto)
' "$1" "$AQUI/plugin/reglas.md" "$AQUI/plugin/reglas-codex.md"
}

REPO_MIXTO="$TMP/repo-mixto"
git init -q -b main "$REPO_MIXTO"
REPO_CLAUDE="$TMP/repo-claude"
git init -q -b main "$REPO_CLAUDE"
git -C "$REPO_CLAUDE" config orquesta.modo claude
git -C "$REPO_MIXTO" config orquesta.modo mixto
REPO_MIXTO_MAYUSCULA="$TMP/repo-mixto-mayuscula"
git init -q -b main "$REPO_MIXTO_MAYUSCULA"
git -C "$REPO_MIXTO_MAYUSCULA" config orquesta.modo Mixto

inicio_en() {
  printf '{"source":"clear","cwd":"%s"}' "$1" | CLAUDE_CONFIG_DIR="$CUENTA" "$INICIO"
}

if verificar_reglas_de_codex "$(inicio_en "$REPO_MIXTO")"; then echo "ok   en modo mixto suma las reglas de Codex y queda bajo 10.000 caracteres"; else echo "FALLA modo mixto sin las reglas de Codex"; fallos=$((fallos + 1)); fi
if verificar_reglas_de_codex "$(inicio_en "$REPO_MIXTO_MAYUSCULA")"; then echo "ok   el modo Mixto con mayúscula también suma las reglas de Codex"; else echo "FALLA modo Mixto con mayúscula sin las reglas de Codex"; fallos=$((fallos + 1)); fi
if verificar_reglas "$(inicio_en "$REPO_CLAUDE")"; then echo "ok   en modo claude solo van las reglas del director"; else echo "FALLA modo claude con reglas de más"; fallos=$((fallos + 1)); fi
if verificar_reglas "$(inicio_en "$CWD")"; then echo "ok   sin configuración solo van las reglas del director"; else echo "FALLA sin configuración con reglas de más"; fallos=$((fallos + 1)); fi
if verificar_reglas "$(inicio_en "$TMP/no-existe")"; then echo "ok   con un cwd inexistente solo van las reglas del director"; else echo "FALLA cwd inexistente"; fallos=$((fallos + 1)); fi
mv "$PLUGIN/reglas-codex.md" "$PLUGIN/reglas-codex.md.ausente"
if verificar_reglas "$(inicio_en "$REPO_MIXTO")"; then echo "ok   modo mixto sin reglas-codex.md deja las reglas del director"; else echo "FALLA modo mixto sin el archivo de Codex"; fallos=$((fallos + 1)); fi
mv "$PLUGIN/reglas-codex.md.ausente" "$PLUGIN/reglas-codex.md"

comprobar "origen desconocido no imprime nada" "" "$(inicio_con otro)"

resultado_tiempo="$(python3 -c '
import json, os, subprocess, sys, time
entorno = dict(os.environ, CLAUDE_CONFIG_DIR=sys.argv[2])
entrada = json.dumps({"source": "startup", "cwd": sys.argv[3]})
inicio = time.time()
proceso = subprocess.run([sys.argv[1]], input=entrada, capture_output=True, text=True, env=entorno)
transcurrido = time.time() - inicio
print(proceso.returncode, "rapido" if transcurrido < 2 else "lento")
sys.stdout.write(proceso.stdout)
' "$INICIO" "$CUENTA" "$CWD")"
comprobar "startup sale con 0 sin esperar a la limpieza" "0 rapido" "$(printf '%s' "$resultado_tiempo" | head -n 1)"
if verificar_reglas "$(printf '%s' "$resultado_tiempo" | tail -n +2)"; then echo "ok   startup imprime JSON válido con las reglas"; else echo "FALLA startup: JSON o reglas inválidos"; fallos=$((fallos + 1)); fi
if esperar_registro; then
  comprobar "startup lanza la limpieza silenciosa con el cwd de la sesión" "$CWD_FISICO --silencioso --cada 10" "$(cat "$REGISTRO")"
else
  echo "FALLA startup no lanzó la limpieza"
  fallos=$((fallos + 1))
fi

REGISTRO_MEMORIA="$TMP/registro-memoria"
cat >"$PLUGIN/bin/orquesta-memoria" <<'FALSO'
#!/bin/sh
echo "$PWD $*" >"$REGISTRO_DE_MEMORIA"
sleep 3
FALSO
chmod +x "$PLUGIN/bin/orquesta-memoria"
export REGISTRO_DE_MEMORIA="$REGISTRO_MEMORIA"

inicio_con startup >/dev/null
sleep 0.5
comprobar "sin memoria-central no se enlaza la memoria" "no" "$([ -e "$REGISTRO_MEMORIA" ] && echo si || echo no)"

mkdir -p "$CUENTA/orquesta"
echo "$HOME/.claude-central" >"$CUENTA/orquesta/memoria-central"
for origen in clear compact; do inicio_con "$origen" >/dev/null; done
sleep 0.5
comprobar "con memoria-central, clear y compact no enlazan" "no" "$([ -e "$REGISTRO_MEMORIA" ] && echo si || echo no)"

inicio_con_tiempo="$(python3 -c '
import json, os, subprocess, sys, time
entorno = dict(os.environ, CLAUDE_CONFIG_DIR=sys.argv[2])
entrada = json.dumps({"source": "startup", "cwd": sys.argv[3]})
inicio = time.time()
proceso = subprocess.run([sys.argv[1]], input=entrada, capture_output=True, text=True, env=entorno)
print(proceso.returncode, "rapido" if time.time() - inicio < 2 else "lento")
' "$INICIO" "$CUENTA" "$CWD")"
comprobar "startup con memoria-central sale con 0 sin esperar al enlace" "0 rapido" "$inicio_con_tiempo"
registro_memoria_listo=no
for intento in $(seq 1 50); do
  [ -s "$REGISTRO_MEMORIA" ] && { registro_memoria_listo=si; break; }
  sleep 0.1
done
comprobar "startup lanza el enlace silencioso de la memoria con el cwd de la sesión" "$CWD_FISICO enlazar --silencioso" \
  "$([ "$registro_memoria_listo" = si ] && cat "$REGISTRO_MEMORIA")"
rm -f "$CUENTA/orquesta/memoria-central"

CONFIGURAR="$PLUGIN/bin/orquesta-configurar"
CLAUDE_CONFIG_DIR="$CUENTA" "$CONFIGURAR" >/dev/null

rm -f "$PLUGIN/bin/orquesta-gasto"
printf '\n# versión nueva\n' >>"$PLUGIN/bin/orquesta-cuota"
printf '\n# versión nueva\n' >>"$PLUGIN/shell/orquesta.zsh"
printf '\nLínea nueva del lector.\n' >>"$PLUGIN/extras/Explore.md"
inicio_con clear >/dev/null
comprobar "clear no refresca la copia estable" "si" "$(cmp -s "$PLUGIN/bin/orquesta-cuota" "$CUENTA/orquesta/bin/orquesta-cuota" && echo no || echo si)"
inicio_con startup >/dev/null
comprobar "startup refresca bin/orquesta-cuota" "" "$(diff "$PLUGIN/bin/orquesta-cuota" "$CUENTA/orquesta/bin/orquesta-cuota")"
comprobar "startup refresca shell/orquesta.zsh" "" "$(diff "$PLUGIN/shell/orquesta.zsh" "$CUENTA/orquesta/shell/orquesta.zsh")"
comprobar "el refresco conserva el permiso de ejecución" "si" "$([ -x "$CUENTA/orquesta/bin/orquesta-cuota" ] && echo si || echo no)"
comprobar "startup refresca el Explore sin tocar" "" "$(diff "$PLUGIN/extras/Explore.md" "$CUENTA/agents/Explore.md")"
comprobar "el sha guardado sigue el del Explore nuevo" "$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$PLUGIN/extras/Explore.md")" \
  "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["explore_sha256"])' "$CUENTA/orquesta/estado.json")"
comprobar "sin archivos temporales sobrantes en la copia estable" "0" "$(find "$CUENTA/orquesta" "$CUENTA/agents" -name '.orquesta-*' | wc -l | tr -d ' ')"

printf '\nmi ajuste\n' >>"$CUENTA/agents/Explore.md"
cp "$CUENTA/agents/Explore.md" "$TMP/explore-del-usuario"
printf '\nOtra línea nueva del lector.\n' >>"$PLUGIN/extras/Explore.md"
inicio_con startup >/dev/null
comprobar "un Explore modificado por el usuario no se pisa" "" "$(diff "$TMP/explore-del-usuario" "$CUENTA/agents/Explore.md")"

CLAUDE_CONFIG_DIR="$CUENTA_SIN_COPIA" "$INICIO" <<<'{"source":"startup"}' >/dev/null
comprobar "sin copia estable no se crea nada" "" "$(ls -A "$CUENTA_SIN_COPIA")"

comprobar "stdin con JSON roto sale con 0 y sin salida" "codigo=0" "$(printf '{"source":' | "$INICIO"; echo "codigo=$?")"
comprobar "stdin vacío sale con 0 y sin salida" "codigo=0" "$("$INICIO" </dev/null; echo "codigo=$?")"
comprobar "stdin cerrado sale con 0" "0" "$("$INICIO" <&- >/dev/null 2>&1; echo $?)"
comprobar "cwd inexistente no rompe el startup" "0" "$(printf '{"source":"startup","cwd":"%s/no-existe"}' "$TMP" | CLAUDE_CONFIG_DIR="$CUENTA_SIN_COPIA" "$INICIO" >/dev/null 2>&1; echo $?)"
mv "$PLUGIN/reglas.md" "$PLUGIN/reglas.md.ausente"
comprobar "sin reglas.md sale con 0" "codigo=0" "$(printf '{"source":"startup"}' | CLAUDE_CONFIG_DIR="$CUENTA_SIN_COPIA" "$INICIO" 2>/dev/null; echo "codigo=$?")"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
