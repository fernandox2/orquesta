#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"

bug_ttl() {
  sed 's/vence: ahora + ttl/vence: ahora + this.ttlPorDefecto/' src/cache/memoria.js > src/cache/memoria.js.nuevo
  mv src/cache/memoria.js.nuevo src/cache/memoria.js
}

repo_en_worktree fix/ttl contenido_amplio pruebas_ahorro bug_ttl
pruebas_al_terminar
