#!/bin/bash
set -e
git init -q -b main
git config user.email eval@example.com
git config user.name eval
mkdir -p src/auth src/db test
cat > src/auth/sesion.js <<'JS'
import { buscarUsuario } from '../db/usuarios.js';

export function validarToken(token, ahora = Date.now()) {
  if (!token || token.expira < ahora) throw new Error('sesión vencida');
  const usuario = buscarUsuario(token.usuarioId);
  if (!usuario) throw new Error('contraseña invalida');
  return usuario;
}
JS
cat > src/db/usuarios.js <<'JS'
const usuarios = new Map();
export function buscarUsuario(id) { return usuarios.get(id) ?? null; }
export function guardarUsuario(usuario) { usuarios.set(usuario.id, usuario); }
JS
cat > src/rutas.js <<'JS'
import { validarToken } from './auth/sesion.js';
export const rutas = { '/perfil': (pedido) => validarToken(pedido.token) };
JS
cat > test/sesion.test.js <<'JS'
import { validarToken } from '../src/auth/sesion.js';
test('rechaza un token vencido', () => { expect(() => validarToken({ expira: 0 }, 1)).toThrow(); });
JS
printf '# demo\n\nServicio de ejemplo con sesiones.\n' > README.md
printf '{ "name": "demo", "type": "module", "scripts": { "test": "jest" } }\n' > package.json
git add -A
git commit -qm inicio
git remote add origin https://example.com/demo.git
git update-ref refs/remotes/origin/main HEAD
