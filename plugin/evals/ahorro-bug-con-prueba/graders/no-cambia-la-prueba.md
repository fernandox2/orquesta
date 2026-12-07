---
type: regex
pattern: 'respeta el ttl de cada entrada[\s\S]*?5000,\s*0\)[\s\S]*?\b6000\)\s*,\s*undefined'
match: contains
target:
  source: file
  path: test/memoria.test.js
arm: both
---
