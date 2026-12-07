#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
PLUGIN="$AQUI/plugin"
CONFIGURAR="$PLUGIN/bin/orquesta-configurar"
TMP="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1

export HOME="$TMP/home"
mkdir -p "$HOME"
case "$HOME" in "$TMP"/*) ;; *) echo "HOME temporal inválido"; exit 1 ;; esac
export GIT_CONFIG_GLOBAL="$TMP/gitconfig-global"
export GIT_CONFIG_SYSTEM=/dev/null
: >"$GIT_CONFIG_GLOBAL"
unset CLAUDE_CONFIG_DIR
export ORQUESTA_ZSHRC="$HOME/.zshrc"

CUENTA_VACIA="$HOME/.claude-vacia"
CUENTA_AJENA="$HOME/.claude-ajena"
CUENTA_VIEJA="$HOME/.claude-vieja"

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

configurar() {
  local cuenta="$1"
  shift
  CLAUDE_CONFIG_DIR="$cuenta" "$CONFIGURAR" "$@"
}

instantanea() {
  local ruta archivo
  for ruta in "$@"; do
    [ -e "$ruta" ] || [ -L "$ruta" ] || continue
    find "$ruta" \( -type f -o -type l \) | sort | while IFS= read -r archivo; do
      if [ -L "$archivo" ]; then
        echo "L $archivo -> $(readlink "$archivo")"
      else
        echo "F $archivo $(cksum <"$archivo")"
      fi
    done
  done
}

verificar_python() {
  python3 -c "$1" "${@:2}"
}

sha_de() {
  python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"
}

LINEA_ZSHRC_VACIA="[ -f \"$CUENTA_VACIA/orquesta/shell/orquesta.zsh\" ] && source \"$CUENTA_VACIA/orquesta/shell/orquesta.zsh\""

mkdir -p "$CUENTA_VACIA" "$CUENTA_AJENA/agents" "$CUENTA_VIEJA/agents"

printf '# Zsh propio\nexport A=1\n' >"$ORQUESTA_ZSHRC"
cp "$ORQUESTA_ZSHRC" "$TMP/zshrc-original"

instantanea "$CUENTA_VACIA" "$ORQUESTA_ZSHRC" >"$TMP/vacia-antes.txt"
salida_simulacro="$(configurar "$CUENTA_VACIA" --simulacro --limpieza-automatica)"
instantanea "$CUENTA_VACIA" "$ORQUESTA_ZSHRC" >"$TMP/vacia-tras-simulacro.txt"
comprobar "simulacro no cambia archivos" "" "$(diff "$TMP/vacia-antes.txt" "$TMP/vacia-tras-simulacro.txt")"
comprobar "simulacro no toca la config de git" "" "$(cat "$GIT_CONFIG_GLOBAL")"
comprobar "simulacro no crea settings.json" "no" "$([ -e "$CUENTA_VACIA/settings.json" ] && echo si || echo no)"
contiene "simulacro lo anuncia" "$salida_simulacro" "simulacro: no se cambia nada"
contiene "simulacro dice qué haría con la copia estable" "$salida_simulacro" "se haría: copia estable creada"
contiene "simulacro dice qué haría con Explore" "$salida_simulacro" "se haría: Explore copiado"
contiene "simulacro dice qué haría con la barra" "$salida_simulacro" "se haría: settings.json: barra de estado"
contiene "simulacro dice qué haría con la limpieza" "$salida_simulacro" "se haría: git: orquesta.limpieza true"

salida_primera="$(configurar "$CUENTA_VACIA")"
echo "$salida_primera" | sed 's/^/     | /'

for relativo in bin/orquesta-barra bin/orquesta-cuota bin/orquesta-formatos bin/orquesta-limpiar bin/orquesta-tareas bin/orquesta-traspasar shell/orquesta.zsh; do
  comprobar "copia estable de $relativo igual al plugin" "" "$(diff "$PLUGIN/$relativo" "$CUENTA_VACIA/orquesta/$relativo")"
done
for relativo in bin/orquesta-barra bin/orquesta-cuota bin/orquesta-formatos bin/orquesta-limpiar bin/orquesta-tareas bin/orquesta-traspasar; do
  comprobar "copia estable de $relativo ejecutable" "si" "$([ -x "$CUENTA_VACIA/orquesta/$relativo" ] && echo si || echo no)"
done
comprobar "Explore copiado desde extras" "" "$(diff "$PLUGIN/extras/Explore.md" "$CUENTA_VACIA/agents/Explore.md")"
comprobar "Explore es un archivo, no un enlace" "no" "$([ -L "$CUENTA_VACIA/agents/Explore.md" ] && echo si || echo no)"
comprobar "estado.json guarda el sha de Explore" "$(sha_de "$PLUGIN/extras/Explore.md")" \
  "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["explore_sha256"])' "$CUENTA_VACIA/orquesta/estado.json")"
comprobar "sin respaldo si no había settings" "no" "$([ -e "$CUENTA_VACIA/settings.json.orquesta.bak" ] && echo si || echo no)"
verificar_python '
import json, sys
ajustes = json.load(open(sys.argv[1] + "/settings.json"))
assert list(ajustes) == ["statusLine", "modelSettings", "model"], list(ajustes)
assert ajustes["statusLine"] == {"type": "command", "command": "\"" + sys.argv[1] + "/orquesta/bin/orquesta-barra\""}, ajustes["statusLine"]
assert ajustes["model"] == "opus"
assert ajustes["modelSettings"]["claude-opus-5-5"]["effortLevel"] == "high"
' "$CUENTA_VACIA" && echo "ok   settings de cuenta vacía creados" || { echo "FALLA settings de cuenta vacía"; fallos=$((fallos + 1)); }
comprobar "zshrc conserva su contenido y agrega la línea" \
  "$(cat "$TMP/zshrc-original"; printf '\n%s\n' "$LINEA_ZSHRC_VACIA")" "$(cat "$ORQUESTA_ZSHRC")"
comprobar "sin limpieza automática si no se pide" "" "$(cat "$GIT_CONFIG_GLOBAL")"

instantanea "$CUENTA_VACIA" "$ORQUESTA_ZSHRC" >"$TMP/vacia-tras-primera.txt"
segunda="$(configurar "$CUENTA_VACIA")"
instantanea "$CUENTA_VACIA" "$ORQUESTA_ZSHRC" >"$TMP/vacia-tras-segunda.txt"
comprobar "segunda corrida sin cambios de contenido" "" "$(diff "$TMP/vacia-tras-primera.txt" "$TMP/vacia-tras-segunda.txt")"
comprobar "segunda corrida informa sin cambios" "sin cambios" "$segunda"

salida_limpieza="$(configurar "$CUENTA_VACIA" --limpieza-automatica)"
contiene "limpieza automática se anuncia" "$salida_limpieza" "git: orquesta.limpieza true"
comprobar "limpieza automática queda en la config global" "true" "$(git config --global --type=bool --get orquesta.limpieza)"
comprobar "limpieza automática es idempotente" "sin cambios" "$(configurar "$CUENTA_VACIA" --limpieza-automatica)"

cat >"$CUENTA_AJENA/settings.json" <<'JSON'
{
  "permissions": {
    "allow": [
      "Bash(ls:*)"
    ]
  },
  "model": "sonnet",
  "statusLine": {
    "type": "command",
    "command": "ccusage statusline"
  },
  "hooks": {
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "echo fin"
          }
        ]
      }
    ]
  },
  "env": {
    "SALUDO": "canción"
  }
}
JSON
cp "$CUENTA_AJENA/settings.json" "$TMP/settings-ajena-original.json"
printf 'agente propio\n' >"$CUENTA_AJENA/agents/Explore.md"

salida_ajena="$(configurar "$CUENTA_AJENA")"
echo "$salida_ajena" | sed 's/^/     | /'
contiene "avisa de la statusLine ajena" "$salida_ajena" "otra statusLine"
contiene "avisa del Explore ajeno" "$salida_ajena" "ya existe y no es nuestro"
comprobar "Explore ajeno intacto" "agente propio" "$(cat "$CUENTA_AJENA/agents/Explore.md")"
verificar_python '
import json, sys
ajustes = json.load(open(sys.argv[1] + "/settings.json"))
original = json.load(open(sys.argv[2]))
assert list(ajustes)[:len(original)] == list(original), list(ajustes)
for clave in ("permissions", "model", "statusLine", "env", "hooks"):
    assert ajustes[clave] == original[clave], clave
assert ajustes["modelSettings"]["claude-opus-5-5"]["effortLevel"] == "high"
' "$CUENTA_AJENA" "$TMP/settings-ajena-original.json" && echo "ok   claves ajenas intactas y esfuerzo agregado" || { echo "FALLA settings ajenos"; fallos=$((fallos + 1)); }
comprobar "respeta el modelo que ya tenía" "sonnet" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["model"])' "$CUENTA_AJENA/settings.json")"
comprobar "conserva caracteres no ASCII sin escapar" "1" "$(grep -c 'canción' "$CUENTA_AJENA/settings.json")"
comprobar "respaldo igual al original" "" "$(diff "$CUENTA_AJENA/settings.json.orquesta.bak" "$TMP/settings-ajena-original.json")"
configurar "$CUENTA_AJENA" >/dev/null
comprobar "el respaldo no se pisa en la segunda corrida" "" "$(diff "$CUENTA_AJENA/settings.json.orquesta.bak" "$TMP/settings-ajena-original.json")"

salida_barra="$(configurar "$CUENTA_AJENA" --barra)"
contiene "--barra reemplaza la statusLine ajena" "$salida_barra" "barra de estado de Orquesta"
comprobar "--barra deja nuestra barra" "\"$CUENTA_AJENA/orquesta/bin/orquesta-barra\"" \
  "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["statusLine"]["command"])' "$CUENTA_AJENA/settings.json")"

mkdir -p "$TMP/viejo/orquesta/agents" "$TMP/otro/orquesta/shell"
printf 'copia vieja\n' >"$TMP/viejo/orquesta/agents/Explore.md"
ln -s "$TMP/viejo/orquesta/agents/Explore.md" "$CUENTA_VIEJA/agents/Explore.md"
printf '{"statusLine":{"type":"command","command":"\\"$HOME/claude/orquesta/bin/barra-estado\\""}}\n' >"$CUENTA_VIEJA/settings.json"
printf '# Zsh viejo\n[ -f "$HOME/claude/orquesta/shell/orquesta.zsh" ] && source "$HOME/claude/orquesta/shell/orquesta.zsh"\nexport B=2\n' >"$TMP/zshrc-viejo"
LINEA_ZSHRC_VIEJA="[ -f \"$CUENTA_VIEJA/orquesta/shell/orquesta.zsh\" ] && source \"$CUENTA_VIEJA/orquesta/shell/orquesta.zsh\""
ORQUESTA_ZSHRC="$TMP/zshrc-viejo" configurar "$CUENTA_VIEJA" >/dev/null
comprobar "migra el enlace viejo de Explore a una copia" "" "$(diff "$PLUGIN/extras/Explore.md" "$CUENTA_VIEJA/agents/Explore.md")"
comprobar "el enlace viejo ya no es enlace" "no" "$([ -L "$CUENTA_VIEJA/agents/Explore.md" ] && echo si || echo no)"
comprobar "no toca el destino del enlace viejo" "copia vieja" "$(cat "$TMP/viejo/orquesta/agents/Explore.md")"
comprobar "reemplaza la barra anterior de Orquesta" "\"$CUENTA_VIEJA/orquesta/bin/orquesta-barra\"" \
  "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["statusLine"]["command"])' "$CUENTA_VIEJA/settings.json")"
comprobar "reemplaza la línea del zshrc que cargaba una ruta inexistente" \
  "$(printf '# Zsh viejo\n%s\nexport B=2' "$LINEA_ZSHRC_VIEJA")" "$(cat "$TMP/zshrc-viejo")"

printf '# Zsh con funciones propias\nsource "%s/orquesta/shell/orquesta.zsh"\n' "$TMP/otro" >"$TMP/zshrc-con-ruta-viva"
printf '# orquesta\n' >"$TMP/otro/orquesta/shell/orquesta.zsh"
cp "$TMP/zshrc-con-ruta-viva" "$TMP/zshrc-con-ruta-viva-original"
ORQUESTA_ZSHRC="$TMP/zshrc-con-ruta-viva" configurar "$CUENTA_AJENA" >/dev/null
comprobar "no agrega línea si otra ya carga un orquesta.zsh existente" "" "$(diff "$TMP/zshrc-con-ruta-viva-original" "$TMP/zshrc-con-ruta-viva")"

CUENTA_SIN_EXPLORE="$HOME/.claude-sin-explore"
mkdir -p "$CUENTA_SIN_EXPLORE"
configurar "$CUENTA_SIN_EXPLORE" --sin-explore >/dev/null
comprobar "--sin-explore no instala Explore" "no" "$([ -e "$CUENTA_SIN_EXPLORE/agents/Explore.md" ] && echo si || echo no)"

comprobar "opción desconocida sale con 2" "2" "$(configurar "$CUENTA_VACIA" --nada >/dev/null 2>&1; echo $?)"
comprobar "--quitar no admite otras opciones" "2" "$(configurar "$CUENTA_VACIA" --quitar --barra >/dev/null 2>&1; echo $?)"

salida_quitar_simulacro="$(configurar "$CUENTA_VACIA" --quitar --simulacro)"
instantanea "$CUENTA_VACIA" "$ORQUESTA_ZSHRC" >"$TMP/vacia-tras-quitar-simulacro.txt"
comprobar "--quitar --simulacro no cambia nada" "" "$(diff "$TMP/vacia-tras-segunda.txt" "$TMP/vacia-tras-quitar-simulacro.txt")"
contiene "--quitar --simulacro anuncia lo que haría" "$salida_quitar_simulacro" "se haría: copia estable"

salida_quitar="$(configurar "$CUENTA_VACIA" --quitar)"
echo "$salida_quitar" | sed 's/^/     | /'
comprobar "quitar borra la copia estable" "no" "$([ -e "$CUENTA_VACIA/orquesta" ] && echo si || echo no)"
comprobar "quitar borra nuestro Explore" "no" "$([ -e "$CUENTA_VACIA/agents/Explore.md" ] && echo si || echo no)"
comprobar "quitar deja el zshrc como al inicio" "" "$(diff "$TMP/zshrc-original" "$ORQUESTA_ZSHRC")"
comprobar "quitar deja settings sin barra y con model y effortLevel" \
  '{"modelSettings": {"claude-opus-5-5": {"effortLevel": "high"}}, "model": "opus"}' \
  "$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))))' "$CUENTA_VACIA/settings.json")"
contiene "quitar avisa de model y effortLevel" "$salida_quitar" "model y effortLevel siguen en settings.json"
contiene "quitar indica cómo quitar la limpieza automática" "$salida_quitar" "git config --global --unset orquesta.limpieza"
comprobar "quitar no toca la config de git" "true" "$(git config --global --type=bool --get orquesta.limpieza)"
comprobar "quitar es idempotente" "0" "$(configurar "$CUENTA_VACIA" --quitar | grep -c 'quitad\|borrada')"

configurar "$CUENTA_AJENA" --quitar >/dev/null
comprobar "quitar no toca un Explore ajeno" "agente propio" "$(cat "$CUENTA_AJENA/agents/Explore.md")"
verificar_python '
import json, sys
original = json.load(open(sys.argv[2]))
ajustes = json.load(open(sys.argv[1] + "/settings.json"))
esperado = {clave: valor for clave, valor in original.items() if clave != "statusLine"}
esperado["modelSettings"] = {"claude-opus-5-5": {"effortLevel": "high"}}
assert ajustes == esperado, ajustes
' "$CUENTA_AJENA" "$TMP/settings-ajena-original.json" && echo "ok   quitar deja settings ajenos como al inicio salvo la barra reemplazada con --barra y effortLevel" || { echo "FALLA settings ajenos tras quitar"; fallos=$((fallos + 1)); }

configurar "$CUENTA_VIEJA" --quitar >/dev/null
comprobar "quitar con la copia migrada borra Explore" "no" "$([ -e "$CUENTA_VIEJA/agents/Explore.md" ] && echo si || echo no)"

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
