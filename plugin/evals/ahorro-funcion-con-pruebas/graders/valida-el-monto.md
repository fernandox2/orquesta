---
type: regex
pattern: '\bmonto\s*<=\s*0|\b0\s*>=\s*monto\b|!\s*\(\s*monto\s*>\s*0\s*\)|\bmonto\s*<\s*1\b'
match: contains
target:
  source: file
  path: src/pagos/saldos.js
arm: both
---
