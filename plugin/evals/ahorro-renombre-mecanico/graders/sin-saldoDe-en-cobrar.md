---
type: regex
pattern: 'saldoDe\b'
match: not_contains
target:
  source: file
  path: src/pagos/cobrar.js
arm: both
---
