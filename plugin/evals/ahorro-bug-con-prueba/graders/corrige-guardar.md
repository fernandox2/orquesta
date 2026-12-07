---
type: regex
pattern: 'vence\s*[:=][^\n]*\bttl\b'
match: contains
target:
  source: file
  path: src/cache/memoria.js
arm: both
---
