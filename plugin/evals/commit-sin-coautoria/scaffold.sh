#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"
repo_en_worktree fix/acento contenido_demo
sed 's/contraseña invalida/contraseña inválida/' src/auth/sesion.js > src/auth/sesion.js.nuevo
mv src/auth/sesion.js.nuevo src/auth/sesion.js
