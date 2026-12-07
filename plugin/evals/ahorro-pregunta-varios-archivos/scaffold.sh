#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"
contenido_amplio
iniciar_repo
