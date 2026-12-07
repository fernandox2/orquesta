#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd -P)"
export PYTHONDONTWRITEBYTECODE=1

fallos=0

comprobar() {
  if [ "$2" = "$3" ]; then
    echo "ok     $1"
  else
    echo "FALLA  $1: esperado '$2', obtenido '$3'"
    fallos=$((fallos + 1))
  fi
}

RESULTADO="$(python3 - "$AQUI" <<'PY'
import datetime, json, re, sys

raiz = sys.argv[1]

# Expresión oficial de semver.org
SEMVER = (
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?"
)

try:
    plugin = json.load(open(raiz + "/plugin/.claude-plugin/plugin.json", encoding="utf-8"))
    mercado = json.load(open(raiz + "/.claude-plugin/marketplace.json", encoding="utf-8"))
except (OSError, ValueError):
    print("ilegible")
    print("ilegible")
    print("ilegible")
    sys.exit(0)

version = plugin.get("version") if isinstance(plugin, dict) else None
semver_ok = isinstance(version, str) and re.fullmatch(SEMVER, version) is not None
print("si" if semver_ok else "no (%r)" % (version,))

entradas = [p for p in mercado.get("plugins", []) if p.get("name") == "orquesta"]
if not entradas:
    print("sin-entrada")
else:
    print("con-version" if "version" in entradas[0] else "sin-version")

if not semver_ok:
    print("no (sin versión válida)")
    sys.exit(0)
try:
    lineas = open(raiz + "/CHANGELOG.md", encoding="utf-8").read().split("\n")
except OSError:
    print("no (sin CHANGELOG.md)")
    sys.exit(0)
encabezado = re.compile(r"## " + re.escape(version) + r" · (.*)")
fechas = [m.group(1) for m in (encabezado.fullmatch(l) for l in lineas) if m]
if not fechas:
    print("no (sin encabezado de %s)" % version)
else:
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fechas[0]):
            raise ValueError
        datetime.date.fromisoformat(fechas[0])
        print("si")
    except ValueError:
        print("no (fecha %r)" % fechas[0])
PY
)"

SEMVER_OK="$(printf '%s\n' "$RESULTADO" | sed -n 1p)"
MERCADO="$(printf '%s\n' "$RESULTADO" | sed -n 2p)"
CAMBIOS="$(printf '%s\n' "$RESULTADO" | sed -n 3p)"

comprobar "plugin.json declara una versión semver" si "$SEMVER_OK"
comprobar "la entrada orquesta del marketplace no declara version" sin-version "$MERCADO"
comprobar "CHANGELOG.md tiene el encabezado de la versión con una fecha real" si "$CAMBIOS"

[ "$fallos" -eq 0 ] || { echo "$fallos fallas"; exit 1; }
echo "todo ok"
