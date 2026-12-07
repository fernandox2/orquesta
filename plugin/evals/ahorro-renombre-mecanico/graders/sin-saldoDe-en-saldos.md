---
type: regex
pattern: 'saldoDe\b'
match: not_contains
target:
  source: file
  path: src/pagos/saldos.js
arm: both
---
