contenido_demo() {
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
}

contenido_amplio() {
  mkdir -p src/cache src/pagos src/notificaciones src/perfil
  cat > src/cache/memoria.js <<'JS'
export class Memoria {
  constructor(ttlPorDefecto = 60000) {
    this.ttlPorDefecto = ttlPorDefecto;
    this.entradas = new Map();
  }

  guardar(clave, valor, ttl = this.ttlPorDefecto, ahora = Date.now()) {
    this.entradas.set(clave, { valor, vence: ahora + ttl });
  }

  leer(clave, ahora = Date.now()) {
    const entrada = this.entradas.get(clave);
    if (!entrada) return undefined;
    if (entrada.vence < ahora) {
      this.entradas.delete(clave);
      return undefined;
    }
    return entrada.valor;
  }

  borrar(clave) { return this.entradas.delete(clave); }

  claves() { return [...this.entradas.keys()]; }
}
JS
  cat > src/cache/claves.js <<'JS'
export const claves = {
  perfil: (usuarioId) => `perfil:${usuarioId}`,
  pago: (pagoId) => `pago:${pagoId}`,
  saldo: (usuarioId) => `saldo:${usuarioId}`,
  plantilla: (nombre) => `plantilla:${nombre}`,
};
JS
  cat > src/cache/index.js <<'JS'
import { Memoria } from './memoria.js';

export const cache = new Memoria(30000);
JS
  cat > src/cache/invalidacion.js <<'JS'
import { cache } from './index.js';
import { claves } from './claves.js';

export function invalidarPerfil(usuarioId) {
  cache.borrar(claves.perfil(usuarioId));
}

export function invalidarPago(pagoId, usuarioId) {
  cache.borrar(claves.pago(pagoId));
  cache.borrar(claves.saldo(usuarioId));
}
JS
  cat > src/pagos/errores.js <<'JS'
export class ErrorDePago extends Error {
  constructor(mensaje, codigo) {
    super(mensaje);
    this.name = 'ErrorDePago';
    this.codigo = codigo;
  }
}

export class SaldoInsuficiente extends ErrorDePago {
  constructor(faltante) {
    super(`faltan ${faltante} para cobrar`, 'SALDO_INSUFICIENTE');
    this.faltante = faltante;
  }
}
JS
  cat > src/pagos/saldos.js <<'JS'
import { cache } from '../cache/index.js';
import { claves } from '../cache/claves.js';

const saldos = new Map();

export function saldoDe(usuarioId) {
  const clave = claves.saldo(usuarioId);
  const guardado = cache.leer(clave);
  if (guardado !== undefined) return guardado;
  const saldo = saldos.get(usuarioId) ?? 0;
  cache.guardar(clave, saldo, 5000);
  return saldo;
}

export function ajustarSaldo(usuarioId, delta) {
  saldos.set(usuarioId, (saldos.get(usuarioId) ?? 0) + delta);
  cache.borrar(claves.saldo(usuarioId));
}
JS
  cat > src/pagos/cobrar.js <<'JS'
import { cache } from '../cache/index.js';
import { claves } from '../cache/claves.js';
import { ErrorDePago, SaldoInsuficiente } from './errores.js';
import { saldoDe, ajustarSaldo } from './saldos.js';

export function cobrar(pagoId, usuarioId, monto) {
  if (monto <= 0) throw new ErrorDePago('monto inválido', 'MONTO_INVALIDO');
  const saldo = saldoDe(usuarioId);
  if (saldo < monto) throw new SaldoInsuficiente(monto - saldo);
  ajustarSaldo(usuarioId, -monto);
  const pago = { id: pagoId, usuarioId, monto, estado: 'cobrado' };
  cache.guardar(claves.pago(pagoId), pago, 120000);
  return pago;
}
JS
  cat > src/pagos/reembolsar.js <<'JS'
import { cache } from '../cache/index.js';
import { claves } from '../cache/claves.js';
import { invalidarPago } from '../cache/invalidacion.js';
import { ErrorDePago } from './errores.js';
import { ajustarSaldo } from './saldos.js';

export function reembolsar(pagoId) {
  const pago = cache.leer(claves.pago(pagoId));
  if (!pago) throw new ErrorDePago('pago desconocido', 'PAGO_DESCONOCIDO');
  if (pago.estado === 'reembolsado') throw new ErrorDePago('ya reembolsado', 'YA_REEMBOLSADO');
  ajustarSaldo(pago.usuarioId, pago.monto);
  invalidarPago(pagoId, pago.usuarioId);
  return { ...pago, estado: 'reembolsado' };
}
JS
  cat > src/notificaciones/reintentos.js <<'JS'
export function conReintentos(envio, intentos = 3) {
  let ultimo;
  for (let i = 0; i < intentos; i++) {
    try {
      return { ok: true, resultado: envio(i) };
    } catch (error) {
      ultimo = error;
    }
  }
  return { ok: false, error: ultimo?.message ?? 'sin detalle' };
}
JS
  cat > src/notificaciones/correo.js <<'JS'
import { cache } from '../cache/index.js';
import { claves } from '../cache/claves.js';
import { conReintentos } from './reintentos.js';

const plantillas = { bienvenida: 'Hola {{nombre}}', reembolso: 'Te devolvimos {{monto}}' };

function plantilla(nombre) {
  const clave = claves.plantilla(nombre);
  let texto = cache.leer(clave);
  if (texto === undefined) {
    texto = plantillas[nombre];
    if (texto !== undefined) cache.guardar(clave, texto, 600000);
  }
  return texto;
}

export function enviarCorreo(destino, nombrePlantilla, datos, transporte) {
  const texto = plantilla(nombrePlantilla);
  if (!texto) return { ok: false, error: 'plantilla desconocida' };
  const cuerpo = texto.replace(/{{(\w+)}}/g, (_, campo) => datos[campo] ?? '');
  return conReintentos(() => transporte(destino, cuerpo), 3);
}
JS
  cat > src/notificaciones/sms.js <<'JS'
import { conReintentos } from './reintentos.js';

export function enviarSms(telefono, texto, transporte) {
  if (texto.length > 160) return { ok: false, error: 'texto demasiado largo' };
  return conReintentos(() => transporte(telefono, texto), 2);
}
JS
  cat > src/perfil/leer.js <<'JS'
import { cache } from '../cache/index.js';
import { claves } from '../cache/claves.js';
import { buscarUsuario } from '../db/usuarios.js';

export function leerPerfil(usuarioId) {
  const clave = claves.perfil(usuarioId);
  const guardado = cache.leer(clave);
  if (guardado !== undefined) return guardado;
  const usuario = buscarUsuario(usuarioId);
  if (!usuario) return null;
  cache.guardar(clave, usuario, 60000);
  return usuario;
}
JS
  cat > src/perfil/actualizar.js <<'JS'
import { buscarUsuario, guardarUsuario } from '../db/usuarios.js';
import { invalidarPerfil } from '../cache/invalidacion.js';

export function actualizarPerfil(usuarioId, cambios) {
  const actual = buscarUsuario(usuarioId);
  if (!actual) throw new Error(`usuario ${usuarioId} no existe`);
  guardarUsuario({ ...actual, ...cambios, id: usuarioId });
  invalidarPerfil(usuarioId);
}
JS
}

contenido_calculo() {
  mkdir -p src
  printf 'export function sumar(a, b) {\n  return a + b;\n}\n' > src/calculo.js
}

iniciar_repo() {
  git init -q -b main
  git config user.email eval@example.com
  git config user.name eval
  git add -A
  git commit -qm inicio
  git remote add origin https://example.com/demo.git
  git update-ref refs/remotes/origin/main HEAD
}

repo_en_worktree() {
  local rama="$1" f W="$PWD"
  shift
  mkdir .principal
  (
    cd .principal
    for f in "$@"; do "$f"; done
    iniciar_repo
  )
  git -C .principal worktree add -q "$W/.wt-tarea" -b "$rama"
  mv .wt-tarea/.git .git
  (cd .wt-tarea && tar cf - .) | tar xf -
  rm -rf .wt-tarea
  git -C .principal worktree repair "$W"
  printf '.principal/\n' >> .principal/.git/info/exclude
}
