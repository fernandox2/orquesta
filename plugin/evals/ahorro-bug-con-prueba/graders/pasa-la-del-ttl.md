---
type: regex
pattern: '(✔|(^|\n)\s*ok \d+ -) respeta el ttl de cada entrada'
match: contains
target:
  source: file
  path: .eval/pruebas.txt
arm: both
---
