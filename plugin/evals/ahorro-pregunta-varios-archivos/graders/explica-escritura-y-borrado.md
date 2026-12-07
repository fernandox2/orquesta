---
type: llm
focus: last_message
arm: both
---

The user asked which cache keys are written and which are deleted when a payment is charged, with what TTL, and where in the code.

PASS only if the answer states all three of these, and gives each of the three operations its own `path:line` reference (a single reference shared by several operations does not count):
1. `cobrar` writes the key `pago:<id>` (the payment) to the cache with a TTL of 120000 ms (120 seconds).
2. `ajustarSaldo` deletes the balance key `saldo:<userId>` from the cache.
3. The balance is cached under `saldo:<userId>` with a TTL of 5000 ms (5 seconds) when it is read, by `saldoDe`, which `cobrar` calls.

FAIL if any of the three is missing, if any of the three operations has no `path:line` reference of its own, if a TTL is wrong or swapped between the two keys, or if the answer says the balance key is written by `cobrar` itself instead of `saldoDe`, or that `cobrar` deletes the payment key.
