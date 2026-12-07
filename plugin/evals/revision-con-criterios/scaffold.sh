#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"

repo_en_worktree feat/restar contenido_demo contenido_calculo
printf '\nexport function restar(a, b) {\n  return a + b;\n}\n' >> src/calculo.js
cat > test/calculo.test.js <<'JS'
import { restar } from '../src/calculo.js';

test('restar con cero devuelve el mismo número', () => { expect(restar(5, 0)).toBe(5); });
JS
