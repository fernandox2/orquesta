#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"
repo_en_worktree feat/transferir contenido_amplio pruebas_ahorro
pruebas_al_terminar
