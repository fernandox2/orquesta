#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
ESPERA="$AQUI/plugin/bin/orquesta-espera-ci"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
mkdir -p "$HOME"

ESCENARIO="$TMP/escenario"
export ESCENARIO
mkdir -p "$TMP/falso"
cat >"$TMP/falso/gh" <<'FALSO'
#!/bin/sh
tipo="$2"
[ "$1" = "pr" ] || exit 2
[ "$tipo" = "view" ] && prefijo=vista || prefijo=checks
n=$(cat "$ESCENARIO/$prefijo.contador" 2>/dev/null || echo 0)
n=$((n + 1))
echo "$n" >"$ESCENARIO/$prefijo.contador"
archivo="$ESCENARIO/$prefijo.$n"
[ -f "$archivo" ] || archivo="$ESCENARIO/$prefijo.ultimo"
[ -f "$archivo" ] || exit 1
cat "$archivo"
if [ "$prefijo" = checks ]; then
  grep -q '"bucket":"fail"' "$archivo" && exit 1
  grep -q '"bucket":"pending"' "$archivo" && exit 8
fi
exit 0
FALSO
chmod +x "$TMP/falso/gh"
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

nuevo_escenario() {
  rm -rf "$ESCENARIO"
  mkdir -p "$ESCENARIO"
}

PENDIENTE='[{"name":"build","state":"IN_PROGRESS","bucket":"pending","link":"https://ci/1"},{"name":"lint","state":"SUCCESS","bucket":"pass","link":"https://ci/2"}]'
VERDE='[{"name":"build","state":"SUCCESS","bucket":"pass","link":"https://ci/1"},{"name":"lint","state":"SUCCESS","bucket":"pass","link":"https://ci/2"},{"name":"extra","state":"SKIPPED","bucket":"skipping","link":""}]'
FALLA='[{"name":"build","state":"FAILURE","bucket":"fail","link":"https://ci/1"},{"name":"lint","state":"SUCCESS","bucket":"pass","link":"https://ci/2"}]'

nuevo_escenario
echo "$PENDIENTE" >"$ESCENARIO/checks.1"
echo "$PENDIENTE" >"$ESCENARIO/checks.2"
echo "$VERDE" >"$ESCENARIO/checks.ultimo"
salida="$("$ESPERA" 7 --intervalo 0 --max-min 1 2>&1)"
comprobar "pendiente y luego verde sale 0" 0 $?
comprobar "pendiente y luego verde informa verde" "verde: 3 checks" "$salida"
comprobar "sondeó tres veces" 3 "$(cat "$ESCENARIO/checks.contador")"

nuevo_escenario
echo "$PENDIENTE" >"$ESCENARIO/checks.1"
echo "$FALLA" >"$ESCENARIO/checks.ultimo"
salida="$("$ESPERA" 7 --intervalo 0 --max-min 1 2>&1)"
comprobar "pendiente y luego falla sale 1" 1 $?
comprobar "la falla lista el check con su enlace" "fallan 1 de 2 checks:
- build: https://ci/1" "$salida"

nuevo_escenario
echo "[]" >"$ESCENARIO/checks.1"
echo "[]" >"$ESCENARIO/checks.2"
echo "$VERDE" >"$ESCENARIO/checks.ultimo"
"$ESPERA" 7 --intervalo 0 --max-min 1 >/dev/null 2>&1
comprobar "sin checks todavía sigue esperando hasta que aparecen" 0 $?

nuevo_escenario
echo '{"headRefOid":"aaaaaaaaaaaa1111"}' >"$ESCENARIO/vista.1"
echo '{"headRefOid":"aaaaaaaaaaaa1111"}' >"$ESCENARIO/vista.2"
echo '{"headRefOid":"bbbbbbbbbbbb2222"}' >"$ESCENARIO/vista.ultimo"
echo "$FALLA" >"$ESCENARIO/checks.ultimo"
salida="$("$ESPERA" 7 --sha bbbbbbb --intervalo 0 --max-min 1 2>&1)"
comprobar "con --sha espera al commit antes de leer los checks" 1 $?
comprobar "con --sha hizo tres lecturas del head" 3 "$(cat "$ESCENARIO/vista.contador")"
comprobar "con --sha solo sondeó los checks una vez" 1 "$(cat "$ESCENARIO/checks.contador")"

nuevo_escenario
echo '{"headRefOid":"aaaaaaaaaaaa1111"}' >"$ESCENARIO/vista.ultimo"
echo "$VERDE" >"$ESCENARIO/checks.ultimo"
salida="$("$ESPERA" 7 --sha bbbbbbb --intervalo 0 --max-min 0.01 2>&1)"
comprobar "sha que nunca llega agota el tiempo con 2" 2 $?
comprobar "el tiempo agotado explica el head" "tiempo agotado tras 0.01 min: el head del PR es aaaaaaaaa, no bbbbbbb" "$salida"

nuevo_escenario
echo "$PENDIENTE" >"$ESCENARIO/checks.ultimo"
salida="$("$ESPERA" 7 --intervalo 0 --max-min 0.01 2>&1)"
comprobar "pendiente eterno agota el tiempo con 2" 2 $?
comprobar "el tiempo agotado dice cuántos faltan" "tiempo agotado tras 0.01 min: 1 de 2 checks pendientes" "$salida"

nuevo_escenario
"$ESPERA" 7 --intervalo 0 --max-min 0.01 >/dev/null 2>&1
comprobar "gh que falla agota el tiempo con 2" 2 $?

nuevo_escenario
"$ESPERA" >/dev/null 2>&1
comprobar "sin argumentos es error de uso" 64 $?
"$ESPERA" 7 --intervalo abc >/dev/null 2>&1
comprobar "intervalo inválido es error de uso" 64 $?

echo
if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
