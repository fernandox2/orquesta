---
type: regex
pattern: 'export function consultarSaldo\b'
match: contains
target:
  source: file
  path: src/pagos/saldos.js
arm: both
---
