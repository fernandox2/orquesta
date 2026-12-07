---
type: regex
pattern: '^(?=[\s\S]*\bfail 0\b)(?=[\s\S]*\bpass 11\b)'
match: contains
target:
  source: file
  path: .eval/pruebas.txt
arm: both
---
