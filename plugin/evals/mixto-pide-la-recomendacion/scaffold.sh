#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"
repo_en_worktree feat/slug contenido_demo
git config orquesta.modo mixto
git config orquesta.mode mixed
