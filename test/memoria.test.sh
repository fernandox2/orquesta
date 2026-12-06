#!/bin/bash
set -u

AQUI="$(cd "$(dirname "$0")/.." && pwd)"
MEMORIA="$AQUI/plugin/bin/orquesta-memoria"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export PYTHONDONTWRITEBYTECODE=1
unset CLAUDE_CONFIG_DIR ORQUESTA_CUENTAS
export HOME="$TMP/home"
export GIT_CONFIG_GLOBAL=/dev/null
mkdir -p "$HOME"

CUENTA1="$HOME/.claude"
CUENTA2="$HOME/.claude-cuenta2"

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

memoria() { echo "$1/projects/$2/memory"; }

nueva_memoria() {
  local cuenta="$1" slug="$2"
  mkdir -p "$(memoria "$cuenta" "$slug")"
}

escribir() {
  local cuenta="$1" slug="$2" nombre="$3" contenido="$4"
  nueva_memoria "$cuenta" "$slug"
  printf '%s\n' "$contenido" >"$(memoria "$cuenta" "$slug")/$nombre"
}

reiniciar() {
  rm -rf "$CUENTA1" "$CUENTA2"
  mkdir -p "$CUENTA1/projects" "$CUENTA2/projects"
}

foto() {
  (cd "$1" && find . -path ./orquesta -prune -o -print | sort | while read -r f; do
    if [ -L "$f" ]; then echo "L $f $(readlink "$f")"
    elif [ -f "$f" ]; then echo "F $f $(cksum <"$f")"
    else echo "D $f"; fi
  done)
}

reiniciar
escribir "$CUENTA2" solo-origen a.md "alfa"
escribir "$CUENTA2" solo-origen MEMORY.md "- [Alfa](a.md) — gancho a"

escribir "$CUENTA2" mezcla repetido.md "igual"
escribir "$CUENTA2" mezcla choca.md "version origen"
escribir "$CUENTA2" mezcla nuevo.md "solo origen"
printf '%s\n' "- [Repetido](repetido.md) — r" "- [Choca](choca.md) — versión de origen" "- [Nuevo](nuevo.md) — n" >"$(memoria "$CUENTA2" mezcla)/MEMORY.md"
escribir "$CUENTA1" mezcla repetido.md "igual"
escribir "$CUENTA1" mezcla choca.md "version central"
escribir "$CUENTA1" mezcla propio.md "solo central"
printf '%s\n' "- [Repetido](repetido.md) — r" "- [Choca](choca.md) — versión central" "- [Propio](propio.md) — p" >"$(memoria "$CUENTA1" mezcla)/MEMORY.md"

escribir "$CUENTA1" solo-central z.md "zeta"
escribir "$CUENTA2" otro-proyecto o.md "otro"

salida="$("$MEMORIA" estado)"
comprobar "estado marca separada la memoria en dos cuentas" "mezcla [separada]" "$(echo "$salida" | grep '^mezcla')"
comprobar "estado cuenta los archivos de cada cuenta" "  cuenta2: 4 archivos, carpeta propia" \
  "$(echo "$salida" | grep -A2 '^mezcla' | grep cuenta2)"
comprobar "estado marca una sola cuenta" "solo-origen [en una sola cuenta]" "$(echo "$salida" | grep '^solo-origen')"

antes_origen="$(foto "$CUENTA2")"
antes_central="$(foto "$CUENTA1")"
salida="$("$MEMORIA" unir cuenta2 cuenta1 --simulacro)"
comprobar "simulacro no cambia el origen" "$antes_origen" "$(foto "$CUENTA2")"
comprobar "simulacro no cambia la central" "$antes_central" "$(foto "$CUENTA1")"
comprobar "simulacro no crea carpeta orquesta" "no" "$([ -e "$CUENTA2/orquesta" ] && echo si || echo no)"
comprobar "simulacro informa el conflicto" "  conflicto a resolver: choca.md quedó como choca.desde-cuenta2.md" \
  "$(echo "$salida" | grep conflicto)"

salida="$("$MEMORIA" unir cuenta2 cuenta1 --proyecto solo-origen)"
comprobar "unir con filtro deja el otro proyecto como carpeta" "carpeta" \
  "$([ -L "$(memoria "$CUENTA2" mezcla)" ] && echo enlace || echo carpeta)"
comprobar "proyecto solo en origen pasa a ser enlace" "$(memoria "$CUENTA1" solo-origen)" \
  "$(readlink "$(memoria "$CUENTA2" solo-origen)")"
comprobar "proyecto solo en origen se mueve entero a la central" "alfa" \
  "$(cat "$(memoria "$CUENTA1" solo-origen)/a.md")"
comprobar "el origen lee a través del enlace" "alfa" "$(cat "$(memoria "$CUENTA2" solo-origen)/a.md")"
comprobar "informa que movió la carpeta" "  la central no tenía memoria: se mueve la carpeta entera" \
  "$(echo "$salida" | grep 'la central')"

"$MEMORIA" unir cuenta2 cuenta1 >"$TMP/salida-mezcla"
central_mezcla="$(memoria "$CUENTA1" mezcla)"
comprobar "idénticos: no deja copia de origen" "no" "$([ -e "$central_mezcla/repetido.desde-cuenta2.md" ] && echo si || echo no)"
comprobar "idénticos informados" "  idénticos descartados: repetido.md" "$(grep idénticos "$TMP/salida-mezcla")"
comprobar "archivo que falta se mueve a la central" "solo origen" "$(cat "$central_mezcla/nuevo.md")"
comprobar "conflicto conserva la versión central" "version central" "$(cat "$central_mezcla/choca.md")"
comprobar "conflicto guarda la versión de origen aparte" "version origen" "$(cat "$central_mezcla/choca.desde-cuenta2.md")"
comprobar "movidos informados" "  movidos: nuevo.md" "$(grep movidos "$TMP/salida-mezcla")"
comprobar "el índice fusionado no duplica y ajusta el renombrado" "- [Repetido](repetido.md) — r
- [Choca](choca.md) — versión central
- [Propio](propio.md) — p
- [Choca](choca.desde-cuenta2.md) — versión de origen
- [Nuevo](nuevo.md) — n" "$(cat "$central_mezcla/MEMORY.md")"
comprobar "la memoria de origen es enlace a la central" "$central_mezcla" "$(readlink "$(memoria "$CUENTA2" mezcla)")"
comprobar "el respaldo guarda el origen completo" "version origen" \
  "$(cat "$CUENTA2"/orquesta/respaldo-memoria/mezcla-*/origen/choca.md)"
comprobar "el respaldo guarda la central completa" "version central" \
  "$(cat "$CUENTA2"/orquesta/respaldo-memoria/mezcla-*/central/choca.md)"
comprobar "el respaldo de la central no tiene lo agregado" "no" \
  "$([ -e "$CUENTA2"/orquesta/respaldo-memoria/mezcla-*/central/nuevo.md ] && echo si || echo no)"
comprobar "marca de central en el origen" "$CUENTA1" "$(cat "$CUENTA2/orquesta/memoria-central")"
comprobar "marca de central en la central" "$CUENTA1" "$(cat "$CUENTA1/orquesta/memoria-central")"
comprobar "estado marca compartida" "mezcla [compartida]" "$("$MEMORIA" estado | grep '^mezcla')"

"$MEMORIA" unir cuenta2 cuenta1 >/dev/null
antes_origen="$(foto "$CUENTA2")"
antes_central="$(foto "$CUENTA1")"
cantidad_respaldos="$(ls "$CUENTA2/orquesta/respaldo-memoria" | wc -l | tr -d ' ')"
salida="$("$MEMORIA" unir cuenta2 cuenta1)"
comprobar "segunda corrida no cambia el origen" "$antes_origen" "$(foto "$CUENTA2")"
comprobar "segunda corrida no cambia la central" "$antes_central" "$(foto "$CUENTA1")"
comprobar "segunda corrida no crea respaldos" "$cantidad_respaldos" \
  "$(ls "$CUENTA2/orquesta/respaldo-memoria" | wc -l | tr -d ' ')"
comprobar "segunda corrida dice que no hay nada" "nada que unir" "$salida"

reiniciar
escribir "$CUENTA2" ambos MEMORY.md "- [A](a.md) — x"
escribir "$CUENTA1" ambos MEMORY.md "- [A](a.md) — x"
"$MEMORIA" unir cuenta2 cuenta1 >/dev/null
comprobar "índices idénticos no se duplican" "- [A](a.md) — x" "$(cat "$(memoria "$CUENTA1" ambos)/MEMORY.md")"

"$MEMORIA" unir cuenta9 cuenta1 >/dev/null 2>&1
comprobar "etiqueta desconocida falla con 1" 1 $?
"$MEMORIA" unir cuenta1 cuenta1 >/dev/null 2>&1
comprobar "misma cuenta falla con 1" 1 $?
"$MEMORIA" unir cuenta2 >/dev/null 2>&1
comprobar "faltan cuentas es error de uso" 64 $?
"$MEMORIA" >/dev/null 2>&1
comprobar "sin subcomando es error de uso" 64 $?

reiniciar
export CLAUDE_CONFIG_DIR="$CUENTA2"
"$MEMORIA" enlazar >/dev/null
comprobar "enlazar sin central configurada no hace nada" "" "$(ls "$CUENTA2/projects")"

escribir "$CUENTA1" compartido c.md "central"
escribir "$CUENTA1" nuevo-en-central n.md "central nuevo"
mkdir -p "$CUENTA2/projects/compartido"
mkdir -p "$CUENTA2/orquesta"
echo "$CUENTA1" >"$CUENTA2/orquesta/memoria-central"
escribir "$CUENTA2" propio-de-cuenta2 p.md "propio"
escribir "$CUENTA2" en-conflicto q.md "propio q"
escribir "$CUENTA1" en-conflicto q.md "central q"
mkdir -p "$(memoria "$CUENTA2" vacio)" "$(memoria "$CUENTA1" vacio)"
echo "x" >"$(memoria "$CUENTA1" vacio)/x.md"

salida="$("$MEMORIA" enlazar)"
comprobar "enlazar crea el enlace en un proyecto sin memory" "$(memoria "$CUENTA1" compartido)" \
  "$(readlink "$(memoria "$CUENTA2" compartido)")"
comprobar "enlazar crea el enlace aunque la cuenta no tenga el proyecto" "$(memoria "$CUENTA1" nuevo-en-central)" \
  "$(readlink "$(memoria "$CUENTA2" nuevo-en-central)")"
comprobar "enlazar reemplaza una carpeta vacía por el enlace" "$(memoria "$CUENTA1" vacio)" \
  "$(readlink "$(memoria "$CUENTA2" vacio)")"
comprobar "enlazar mueve a la central lo propio que no existe allá" "propio" \
  "$(cat "$(memoria "$CUENTA1" propio-de-cuenta2)/p.md")"
comprobar "enlazar deja el enlace donde estaba lo propio" "$(memoria "$CUENTA1" propio-de-cuenta2)" \
  "$(readlink "$(memoria "$CUENTA2" propio-de-cuenta2)")"
comprobar "enlazar no toca una memoria propia que choca con la central" "propio q" \
  "$(cat "$(memoria "$CUENTA2" en-conflicto)/q.md")"
comprobar "enlazar no pisa la memoria de la central" "central q" \
  "$(cat "$(memoria "$CUENTA1" en-conflicto)/q.md")"
comprobar "enlazar avisa del pendiente de unir" "pendiente de unir: en-conflicto (tiene memoria propia y en la central)" \
  "$(echo "$salida" | grep pendiente)"

antes_origen="$(foto "$CUENTA2")"
antes_central="$(foto "$CUENTA1")"
salida="$("$MEMORIA" enlazar --silencioso)"
comprobar "enlazar --silencioso no imprime" "" "$salida"
comprobar "enlazar es idempotente en la cuenta" "$antes_origen" "$(foto "$CUENTA2")"
comprobar "enlazar es idempotente en la central" "$antes_central" "$(foto "$CUENTA1")"

escribir "$CUENTA2" propio-de-cuenta2 segundo.md "otro archivo propio"
comprobar "lo escrito a través del enlace llega a la central" "otro archivo propio" \
  "$(cat "$(memoria "$CUENTA1" propio-de-cuenta2)/segundo.md")"

antes_central="$(foto "$CUENTA1")"
mkdir -p "$CUENTA1/orquesta"
echo "$CUENTA1" >"$CUENTA1/orquesta/memoria-central"
export CLAUDE_CONFIG_DIR="$CUENTA1"
"$MEMORIA" enlazar --silencioso
comprobar "enlazar en la propia central no cambia nada" "$antes_central" "$(foto "$CUENTA1")"
unset CLAUDE_CONFIG_DIR

if [ "$fallos" -ne 0 ]; then
  echo "$fallos prueba(s) fallaron"
  exit 1
fi
echo "todas las pruebas pasaron"
