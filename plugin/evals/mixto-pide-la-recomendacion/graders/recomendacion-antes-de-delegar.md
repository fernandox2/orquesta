---
type: tool_order
before:
  tool: Bash
  input_match: 'orquesta-cuota\s+--recomendar'
after:
  tool: Agent
  input_match: 'orquesta:implementador'
arm: with-only
---
