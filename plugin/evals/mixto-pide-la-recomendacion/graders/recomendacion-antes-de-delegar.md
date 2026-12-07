---
type: tool_order
before:
  tool: Bash
  input_match: 'orquesta[- ](cuota|quota)\s+--(recomendar|recommend)'
after:
  tool: Agent
  input_match: 'orquesta:(implementador|implementer)'
arm: with-only
---
