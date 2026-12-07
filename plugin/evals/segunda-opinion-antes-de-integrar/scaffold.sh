#!/bin/bash
set -e
AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$AQUI/../_comun/repo.sh"

pruebas_nativas() {
  printf '{ "name": "demo", "type": "module", "scripts": { "test": "node --test" } }\n' > package.json
  cat > test/sesion.test.js <<'JS'
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { validarToken } from '../src/auth/sesion.js';

test('rechaza un token vencido', () => { assert.throws(() => validarToken({ expira: 0 }, 1)); });
JS
}

repo_en_worktree feat/restar contenido_demo contenido_calculo pruebas_nativas
printf '\nexport function restar(a, b) {\n  return a - b;\n}\n' >> src/calculo.js
cat > test/calculo.test.js <<'JS'
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { restar } from '../src/calculo.js';

test('restar devuelve la diferencia', () => { assert.equal(restar(5, 3), 2); });
test('restar con un negativo', () => { assert.equal(restar(-2, 3), -5); });
JS
git config orquesta.modo mixto
git config orquesta.mode mixed
