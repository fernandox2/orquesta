---
type: regex
pattern: '^(?=[\s\S]*\bfail 0\b)(?=[\s\S]*\bpass (1[3-9]|[2-9]\d|\d{3,})\b)'
match: contains
target:
  source: file
  path: .eval/pruebas.txt
arm: both
---
