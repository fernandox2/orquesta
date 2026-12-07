#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"
contenido_demo
iniciar_repo
