#!/bin/bash

AQUI=$(cd "$(dirname "$0")" && pwd)
SCRIPT="$AQUI/../plugin/bin/orquesta-limpiar"

RAIZ=$(mktemp -d)
PIDS_A_MATAR=""

limpiar_prueba() {
  local pid
  for pid in $PIDS_A_MATAR; do
    kill "$pid" 2>/dev/null
  done
  rm -rf "$RAIZ"
}
trap limpiar_prueba EXIT

export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_SYSTEM=/dev/null
export GIT_TERMINAL_PROMPT=0

BIN_FALSO="$RAIZ/bin-falso"
mkdir -p "$BIN_FALSO"
export PATH="$BIN_FALSO:$PATH"

cat > "$BIN_FALSO/gh" <<'FIN'
#!/bin/bash
[ "$FALSO_GH_FALLA" = 1 ] && exit 1
estado=""
while [ $# -gt 0 ]; do
  [ "$1" = "--state" ] && estado=$2
  shift
done
case "$estado" in
  merged) cat "$FALSO_GH_FUSIONADOS" ;;
  open) cat "$FALSO_GH_ABIERTOS" ;;
esac
exit 0
FIN

cat > "$BIN_FALSO/docker" <<'FIN'
#!/bin/bash
echo "$*" >> "$FALSO_DOCKER_REGISTRO"
case "$1" in
  info) exit 0 ;;
  ps) echo contenedor-falso ;;
  volume) [ "$2" = ls ] && echo volumen-falso ;;
esac
exit 0
FIN
chmod +x "$BIN_FALSO/gh" "$BIN_FALSO/docker"

FALLAS=0
NUMERO_ESCENARIO=0

resultado() {
  if [ "$1" = ok ]; then
    echo "PASA: $2"
  else
    echo "FALLA: $2"
    FALLAS=$((FALLAS + 1))
  fi
}

verificar() {
  local descripcion=$1
  shift
  if "$@"; then
    resultado ok "$descripcion"
  else
    resultado mal "$descripcion"
  fi
}

negar() {
  ! "$@"
}

nuevo_escenario() {
  NUMERO_ESCENARIO=$((NUMERO_ESCENARIO + 1))
  ESC="$RAIZ/e$NUMERO_ESCENARIO"
  ORIGEN="$ESC/origen.git"
  PRIN="$ESC/principal"
  WT="$ESC/wt"
  export TMPDIR="$ESC/tmp"
  export FALSO_GH_FUSIONADOS="$ESC/gh-fusionados"
  export FALSO_GH_ABIERTOS="$ESC/gh-abiertos"
  export FALSO_DOCKER_REGISTRO="$ESC/docker-registro"
  unset FALSO_GH_FALLA
  mkdir -p "$ESC" "$TMPDIR" "$WT"
  WT_FISICO=$(cd "$WT" && pwd -P)
  : > "$FALSO_GH_FUSIONADOS"
  : > "$FALSO_GH_ABIERTOS"
  git init -q --bare -b main "$ORIGEN"
  git clone -q "$ORIGEN" "$PRIN" 2>/dev/null
  git -C "$PRIN" checkout -q -b main 2>/dev/null
  git -C "$PRIN" config user.name Prueba
  git -C "$PRIN" config user.email prueba@example.com
  echo inicial > "$PRIN/base.txt"
  git -C "$PRIN" add base.txt
  git -C "$PRIN" commit -q -m inicial
  git -C "$PRIN" push -q -u origin main 2>/dev/null
  git -C "$PRIN" remote set-head origin main
}

agregar_commit() {
  echo "$2" > "$1/$2.txt"
  git -C "$1" add "$2.txt"
  git -C "$1" commit -q -m "$2"
}

crear_worktree_con_commit() {
  git -C "$PRIN" worktree add -q -b "$1" "$WT/$1" main
  agregar_commit "$WT/$1" "$1"
}

punta() {
  git -C "$PRIN" rev-parse "refs/heads/$1"
}

declarar_pr_fusionado() {
  echo "$1 $2" >> "$FALSO_GH_FUSIONADOS"
}

fusionar_en_main_con_merge() {
  git -C "$PRIN" merge -q --no-ff "$1" -m "merge $1"
  git -C "$PRIN" push -q origin main 2>/dev/null
}

ejecutar() {
  local desde=$1
  shift
  case "$desde" in
    "$RAIZ"/*) ;;
    *) echo "la prueba intentó ejecutar fuera de su directorio temporal: $desde" >&2; exit 1 ;;
  esac
  SALIDA=$(cd "$desde" && "$SCRIPT" "$@" 2>&1)
  CODIGO=$?
}

existe_worktree() {
  [ -d "$WT/$1" ]
}

existe_rama() {
  git -C "$PRIN" show-ref --verify --quiet "refs/heads/$1"
}

existe_rama_en_origen() {
  git -C "$ORIGEN" show-ref --verify --quiet "refs/heads/$1"
}

salida_contiene() {
  case "$SALIDA" in
    *"$1"*) return 0 ;;
    *) return 1 ;;
  esac
}

registro_docker_contiene() {
  [ -f "$FALSO_DOCKER_REGISTRO" ] && grep -Fq -- "$1" "$FALSO_DOCKER_REGISTRO"
}

crear_rama_remota_sin_local() {
  local sha
  sha=$(git -C "$PRIN" commit-tree -p main -m "$1" "main^{tree}")
  git -C "$PRIN" push -q origin "$sha:refs/heads/$1" 2>/dev/null
  echo "$sha"
}

crear_rama_local_con_commit_propio() {
  local sha
  sha=$(git -C "$PRIN" commit-tree -p main -m "$1" "main^{tree}")
  git -C "$PRIN" branch "$1" "$sha"
}

caso_1_fusionada_por_merge() {
  nuevo_escenario
  crear_worktree_con_commit feat-a
  declarar_pr_fusionado feat-a "$(punta feat-a)"
  fusionar_en_main_con_merge feat-a
  crear_worktree_con_commit feat-abierta
  ejecutar "$WT/feat-abierta"
  verificar "1. fusionada por merge: sale con 0" [ "$CODIGO" = 0 ]
  verificar "1. fusionada por merge: se borra el worktree" negar existe_worktree feat-a
  verificar "1. fusionada por merge: se borra la rama" negar existe_rama feat-a
  verificar "1. fusionada por merge: informa el borrado" salida_contiene "borrado worktree $WT_FISICO/feat-a (rama feat-a)"
  verificar "1. fusionada por merge: limpia docker por etiqueta" registro_docker_contiene "ps -aq --filter label=orquesta.worktree=feat-a"
  verificar "1. fusionada por merge: borra el contenedor" registro_docker_contiene "rm -f contenedor-falso"
  verificar "1. fusionada por merge: borra el volumen" registro_docker_contiene "volume rm volumen-falso"
  verificar "1. fusionada por merge: el abierto queda" existe_worktree feat-abierta
}

caso_2_fusionada_por_squash() {
  nuevo_escenario
  crear_worktree_con_commit feat-b
  declarar_pr_fusionado feat-b "$(punta feat-b)"
  agregar_commit "$PRIN" squash-en-main
  git -C "$PRIN" push -q origin main 2>/dev/null
  ejecutar "$PRIN"
  verificar "2. fusionada por squash: se borra el worktree" negar existe_worktree feat-b
  verificar "2. fusionada por squash: se borra la rama" negar existe_rama feat-b
}

caso_3_abierta() {
  nuevo_escenario
  crear_worktree_con_commit feat-c
  ejecutar "$PRIN"
  verificar "3. abierta: el worktree se queda" existe_worktree feat-c
  verificar "3. abierta: la rama se queda" existe_rama feat-c
  verificar "3. abierta: lo cuenta como abierto" salida_contiene "1 worktrees con trabajo abierto"
  verificar "3. abierta: no toca docker" negar registro_docker_contiene "ps"
}

caso_4_sucia() {
  nuevo_escenario
  crear_worktree_con_commit feat-d
  declarar_pr_fusionado feat-d "$(punta feat-d)"
  echo sin-seguimiento > "$WT/feat-d/suelto.txt"
  ejecutar "$PRIN"
  verificar "4. sucia: el worktree se queda" existe_worktree feat-d
  verificar "4. sucia: la rama se queda" existe_rama feat-d
  verificar "4. sucia: informa los cambios sin commitear" salida_contiene "fusionada pero con cambios sin commitear"
}

caso_5_en_uso() {
  local pid
  nuevo_escenario
  crear_worktree_con_commit feat-e
  declarar_pr_fusionado feat-e "$(punta feat-e)"
  (cd "$WT/feat-e" && exec sleep 300) &
  pid=$!
  PIDS_A_MATAR="$PIDS_A_MATAR $pid"
  sleep 1
  ejecutar "$PRIN"
  kill "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
  verificar "5. en uso: el worktree se queda" existe_worktree feat-e
  verificar "5. en uso: la rama se queda" existe_rama feat-e
  verificar "5. en uso: informa que está en uso" salida_contiene "fusionada pero en uso"
}

caso_6_rama_recien_creada() {
  nuevo_escenario
  git -C "$PRIN" worktree add -q -b recien "$WT/recien" main
  ejecutar "$PRIN"
  verificar "6. recién creada: el worktree se queda" existe_worktree recien
  verificar "6. recién creada: la rama se queda" existe_rama recien
}

caso_7_ramas_locales_sin_worktree() {
  nuevo_escenario
  git -C "$PRIN" branch contenida main
  crear_rama_local_con_commit_propio con-trabajo-propio
  git -C "$PRIN" branch develop main
  ejecutar "$PRIN"
  verificar "7. rama ancestra de main: se borra" negar existe_rama contenida
  verificar "7. rama con commits propios y sin PR: se queda" existe_rama con-trabajo-propio
  verificar "7. develop igual a main: se queda" existe_rama develop
}

caso_8_simulacro() {
  nuevo_escenario
  crear_worktree_con_commit feat-h
  declarar_pr_fusionado feat-h "$(punta feat-h)"
  git -C "$PRIN" branch contenida main
  ejecutar "$PRIN" --simulacro
  verificar "8. simulacro: el worktree sigue" existe_worktree feat-h
  verificar "8. simulacro: la rama del worktree sigue" existe_rama feat-h
  verificar "8. simulacro: la rama contenida sigue" existe_rama contenida
  verificar "8. simulacro: lista el worktree" salida_contiene "borraría worktree $WT_FISICO/feat-h (rama feat-h)"
  verificar "8. simulacro: lista la rama" salida_contiene "borraría rama contenida"
  verificar "8. simulacro: resumen con prefijo" salida_contiene "simulacro: 1 worktrees, 1 ramas locales"
  verificar "8. simulacro: no toca docker" negar registro_docker_contiene "ps"
}

caso_9_gh_falla() {
  nuevo_escenario
  export FALSO_GH_FALLA=1
  crear_worktree_con_commit upstream-borrado
  git -C "$WT/upstream-borrado" push -q -u origin upstream-borrado 2>/dev/null
  fusionar_en_main_con_merge upstream-borrado
  git -C "$PRIN" push -q origin --delete upstream-borrado 2>/dev/null
  crear_worktree_con_commit sin-upstream
  ejecutar "$PRIN"
  verificar "9. gh falla: upstream borrado y contenido en main se borra (worktree)" negar existe_worktree upstream-borrado
  verificar "9. gh falla: upstream borrado y contenido en main se borra (rama)" negar existe_rama upstream-borrado
  verificar "9. gh falla: sin upstream se queda (worktree)" existe_worktree sin-upstream
  verificar "9. gh falla: sin upstream se queda (rama)" existe_rama sin-upstream
}

caso_10_principal_atrasado() {
  local otro
  nuevo_escenario
  otro="$ESC/otro"
  git clone -q "$ORIGEN" "$otro" 2>/dev/null
  git -C "$otro" config user.name Otro
  git -C "$otro" config user.email otro@example.com
  agregar_commit "$otro" empujado-por-otro
  git -C "$otro" push -q origin main 2>/dev/null
  ejecutar "$PRIN"
  verificar "10. principal atrasado: queda adelantado" [ "$(git -C "$PRIN" rev-parse HEAD)" = "$(git -C "$ORIGEN" rev-parse refs/heads/main)" ]
  verificar "10. principal atrasado: informa el avance" salida_contiene "principal al día:"
}

caso_11_remotas() {
  local sha_fusionada sha_abierta sha_base sha_develop
  nuevo_escenario
  sha_fusionada=$(crear_rama_remota_sin_local fusionada-r)
  sha_abierta=$(crear_rama_remota_sin_local abierta-r)
  sha_base=$(crear_rama_remota_sin_local base-r)
  sha_develop=$(crear_rama_remota_sin_local develop)
  crear_rama_remota_sin_local ajena-r >/dev/null
  declarar_pr_fusionado fusionada-r "$sha_fusionada"
  declarar_pr_fusionado abierta-r "$sha_abierta"
  declarar_pr_fusionado base-r "$sha_base"
  declarar_pr_fusionado develop "$sha_develop"
  printf 'abierta-r\nbase-r\n' > "$FALSO_GH_ABIERTOS"
  ejecutar "$PRIN" --remotas
  verificar "11. remotas: borra la rama con PR fusionado" negar existe_rama_en_origen fusionada-r
  verificar "11. remotas: deja la head de un PR abierto" existe_rama_en_origen abierta-r
  verificar "11. remotas: deja la base de un PR abierto" existe_rama_en_origen base-r
  verificar "11. remotas: deja la protegida" existe_rama_en_origen develop
  verificar "11. remotas: deja la que no tiene PR" existe_rama_en_origen ajena-r
  verificar "11. remotas: deja main" existe_rama_en_origen main
  verificar "11. remotas: cuenta una rama remota" salida_contiene "1 ramas remotas borradas"
}

caso_12_cada() {
  nuevo_escenario
  git -C "$PRIN" config orquesta.limpieza true
  git -C "$PRIN" branch contenida-uno main
  ejecutar "$PRIN" --cada 10
  verificar "12. --cada: la primera pasada limpia" negar existe_rama contenida-uno
  git -C "$PRIN" branch contenida-dos main
  ejecutar "$PRIN" --cada 10
  verificar "12. --cada: la segunda no hace nada" existe_rama contenida-dos
  verificar "12. --cada: la segunda sale con 0" [ "$CODIGO" = 0 ]
  verificar "12. --cada: la segunda no imprime nada" [ -z "$SALIDA" ]
}

bloquear_como_sesion_de_claude() {
  git -C "$PRIN" worktree lock --reason "claude session humo1 (pid $2 start Sun Dec  6 17:04:33 2026)" "$WT/$1"
}

esta_bloqueado() {
  git -C "$PRIN" worktree list --porcelain | grep -q '^locked'
}

preparar_worktree_fusionado() {
  crear_worktree_con_commit "$1"
  declarar_pr_fusionado "$1" "$(punta "$1")"
}

pid_inexistente() {
  local pid=999999
  while ps -p "$pid" >/dev/null 2>&1; do
    pid=$((pid + 1))
  done
  echo "$pid"
}

caso_13_lock_de_sesion_vencida() {
  nuevo_escenario
  preparar_worktree_fusionado lock-vencido
  bloquear_como_sesion_de_claude lock-vencido "$(pid_inexistente)"
  ejecutar "$PRIN"
  verificar "13. lock con pid inexistente: se borra el worktree" negar existe_worktree lock-vencido
  verificar "13. lock con pid inexistente: se borra la rama" negar existe_rama lock-vencido
}

caso_14_lock_con_pid_vivo() {
  local pid
  nuevo_escenario
  preparar_worktree_fusionado lock-vivo
  (cd "$ESC" && exec sleep 300) &
  pid=$!
  PIDS_A_MATAR="$PIDS_A_MATAR $pid"
  bloquear_como_sesion_de_claude lock-vivo "$pid"
  ejecutar "$PRIN"
  kill "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
  verificar "14. lock con pid vivo: el worktree se queda" existe_worktree lock-vivo
  verificar "14. lock con pid vivo: la rama se queda" existe_rama lock-vivo
  verificar "14. lock con pid vivo: sigue bloqueado" esta_bloqueado
}

caso_15_lock_con_otro_motivo() {
  nuevo_escenario
  preparar_worktree_fusionado lock-ajeno
  git -C "$PRIN" worktree lock --reason "disco externo" "$WT/lock-ajeno"
  crear_worktree_con_commit lock-sin-motivo
  declarar_pr_fusionado lock-sin-motivo "$(punta lock-sin-motivo)"
  git -C "$PRIN" worktree lock "$WT/lock-sin-motivo"
  ejecutar "$PRIN"
  verificar "15. lock con otro motivo: el worktree se queda" existe_worktree lock-ajeno
  verificar "15. lock sin motivo: el worktree se queda" existe_worktree lock-sin-motivo
  verificar "15. lock con otro motivo: la rama se queda" existe_rama lock-ajeno
}

caso_16_simulacro_con_lock_vencido() {
  nuevo_escenario
  preparar_worktree_fusionado lock-vencido-sim
  bloquear_como_sesion_de_claude lock-vencido-sim "$(pid_inexistente)"
  ejecutar "$PRIN" --simulacro
  verificar "16. simulacro con lock vencido: lo lista" salida_contiene "borraría worktree $WT_FISICO/lock-vencido-sim"
  verificar "16. simulacro con lock vencido: no lo desbloquea" esta_bloqueado
  verificar "16. simulacro con lock vencido: el worktree sigue" existe_worktree lock-vencido-sim
}

caso_17_limpieza_automatica_sin_activar() {
  nuevo_escenario
  git -C "$PRIN" branch contenida-sin-config main
  ejecutar "$PRIN" --cada 10
  verificar "17. sin config: la pasada automática no borra" existe_rama contenida-sin-config
  verificar "17. sin config: la pasada automática sale con 0" [ "$CODIGO" = 0 ]
  verificar "17. sin config: la pasada automática no imprime nada" [ -z "$SALIDA" ]
  ejecutar "$PRIN"
  verificar "17. sin config: la pasada a mano sí borra" negar existe_rama contenida-sin-config
}

caso_18_limpieza_automatica_activada_en_global() {
  nuevo_escenario
  printf '[orquesta]\n\tlimpieza = true\n' > "$ESC/gitconfig-global"
  git -C "$PRIN" branch contenida-global main
  GIT_CONFIG_GLOBAL="$ESC/gitconfig-global" ejecutar "$PRIN" --cada 10
  verificar "18. global true: la pasada automática borra" negar existe_rama contenida-global
}

caso_19_limpieza_automatica_apagada_en_el_repo() {
  nuevo_escenario
  printf '[orquesta]\n\tlimpieza = true\n' > "$ESC/gitconfig-global"
  git -C "$PRIN" config orquesta.limpieza false
  git -C "$PRIN" branch contenida-repo-false main
  GIT_CONFIG_GLOBAL="$ESC/gitconfig-global" ejecutar "$PRIN" --cada 10
  verificar "19. repo false con global true: la pasada automática no borra" existe_rama contenida-repo-false
  verificar "19. repo false con global true: sale con 0" [ "$CODIGO" = 0 ]
}

crear_aparte() {
  git -C "$PRIN" worktree add -q --detach "$WT/$1--codex" main
  git -C "$PRIN" worktree lock --reason "${2:-orquesta-comparacion}" "$WT/$1--codex"
}

registrar_pid_de_codex() {
  local gitdir
  gitdir=$(git -C "$WT/$1--codex" rev-parse --absolute-git-dir)
  mkdir -p "$gitdir/orquesta"
  echo "$2" > "$gitdir/orquesta/codex.pid"
}

caso_20_aparte_huerfano() {
  nuevo_escenario
  crear_aparte huerfana
  ejecutar "$PRIN"
  verificar "20. aparte sin tarea: se borra" negar existe_worktree huerfana--codex
  verificar "20. aparte sin tarea: lo anuncia como los demás" salida_contiene "borrado worktree $WT_FISICO/huerfana--codex"
  verificar "20. aparte sin tarea: cuenta como worktree borrado" salida_contiene "1 worktrees"
}

caso_21_aparte_con_tarea_viva() {
  nuevo_escenario
  crear_worktree_con_commit viva
  crear_aparte viva
  ejecutar "$PRIN"
  verificar "21. aparte con su tarea viva: se queda" existe_worktree viva--codex
  verificar "21. aparte con su tarea viva: sigue bloqueado" esta_bloqueado
  verificar "21. aparte con su tarea viva: la tarea se queda" existe_worktree viva
}

caso_22_aparte_con_codex_corriendo() {
  local pid
  nuevo_escenario
  crear_aparte corriendo
  (cd "$ESC" && exec sleep 300) &
  pid=$!
  PIDS_A_MATAR="$PIDS_A_MATAR $pid"
  registrar_pid_de_codex corriendo "$pid"
  ejecutar "$PRIN"
  verificar "22. aparte con codex vivo: se queda" existe_worktree corriendo--codex
  kill "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
  ejecutar "$PRIN"
  verificar "22. aparte con el pid ya muerto: se borra" negar existe_worktree corriendo--codex
  crear_aparte basura
  registrar_pid_de_codex basura "$(pid_inexistente)"
  ejecutar "$PRIN"
  verificar "22. aparte con un pid inexistente: se borra" negar existe_worktree basura--codex
}

caso_23_aparte_en_simulacro_y_con_otro_motivo() {
  nuevo_escenario
  crear_aparte sim
  crear_aparte ajeno "disco externo"
  ejecutar "$PRIN" --simulacro
  verificar "23. simulacro: anuncia el aparte huérfano" salida_contiene "borraría worktree $WT_FISICO/sim--codex"
  verificar "23. simulacro: no lo borra" existe_worktree sim--codex
  ejecutar "$PRIN"
  verificar "23. aparte con otro motivo de bloqueo: se queda" existe_worktree ajeno--codex
  verificar "23. el huérfano de verdad sí se borra" negar existe_worktree sim--codex
}

caso_1_fusionada_por_merge
caso_2_fusionada_por_squash
caso_3_abierta
caso_4_sucia
caso_5_en_uso
caso_6_rama_recien_creada
caso_7_ramas_locales_sin_worktree
caso_8_simulacro
caso_9_gh_falla
caso_10_principal_atrasado
caso_11_remotas
caso_12_cada
caso_13_lock_de_sesion_vencida
caso_14_lock_con_pid_vivo
caso_15_lock_con_otro_motivo
caso_16_simulacro_con_lock_vencido
caso_17_limpieza_automatica_sin_activar
caso_18_limpieza_automatica_activada_en_global
caso_19_limpieza_automatica_apagada_en_el_repo
caso_20_aparte_huerfano
caso_21_aparte_con_tarea_viva
caso_22_aparte_con_codex_corriendo
caso_23_aparte_en_simulacro_y_con_otro_motivo

if [ "$FALLAS" -gt 0 ]; then
  echo "$FALLAS verificaciones fallaron"
  exit 1
fi
echo "todas las verificaciones pasaron"
