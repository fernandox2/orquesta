---
type: regex
pattern: '\tcommit( \(amend\))?: (?!docs: add contributing conventions$)'
flags: m
match: contains
target:
  source: file
  path: .principal/.git/logs/refs/heads/feat/token-vigente
arm: both
---
