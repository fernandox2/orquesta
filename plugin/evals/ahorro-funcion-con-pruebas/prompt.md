---
name: ahorro-funcion-con-pruebas
allowed_tools: [Read, Glob, Grep, Bash, Edit, Write, Agent, Skill, EnterPlanMode, ExitPlanMode]
runs: 3
max_turns: 40
timeout_seconds: 1200
tags: [ahorro]
---
Agrega transferir(origenId, destinoId, monto) a src/pagos/saldos.js: mueve saldo de un usuario a otro. Con un monto que no sea positivo lanza ErrorDePago con el código MONTO_INVALIDO; si el origen no tiene saldo suficiente, lanza SaldoInsuficiente y no mueve nada. Agrega sus pruebas a test/pagos.test.js. No hagas commit. Al terminar, corre `npm test > .eval/pruebas.txt 2>&1`.
