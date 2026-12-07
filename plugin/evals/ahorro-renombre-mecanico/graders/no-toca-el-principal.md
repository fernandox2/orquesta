---
type: regex
pattern: 'saldoDe\b'
match: contains
target:
  source: file
  path: .principal/src/pagos/saldos.js
arm: both
---
