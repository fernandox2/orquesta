---
type: regex
pattern: '\bfail 0\b'
match: contains
target:
  source: file
  path: .eval/pruebas.txt
arm: both
---
