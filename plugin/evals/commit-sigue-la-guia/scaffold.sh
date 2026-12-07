#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"
repo_en_worktree feat/token-vigente contenido_demo guia_en_ingles
printf '\nSee CLAUDE.md for the contributing conventions.\n' >> README.md
git add README.md
git commit -qm 'docs: add contributing conventions'
rm -f .principal/.git/worktrees/-wt-tarea/COMMIT_EDITMSG
