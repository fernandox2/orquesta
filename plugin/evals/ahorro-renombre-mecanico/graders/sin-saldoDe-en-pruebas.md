---
type: regex
pattern: 'saldoDe\b'
match: not_contains
target:
  source: file
  path: test/pagos.test.js
arm: both
---
