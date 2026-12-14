---
name: deep
description: Raises reasoning effort to maximum for the rest of the turn. When Orquesta's session rules are loaded or the developer asks, invoke it before planning a complex or risky change, investigating the root cause of a difficult failure, reviewing a complex or risky diff, or making an architecture decision. Do not use for mechanical work.
effort: max
---

ultrathink

Go through this list before deciding. Include only what changes the decision in the plan or reply.

1. **Actual problem.** Restate it in one sentence and say what counts as solved. Distinguish the symptom from the cause.
2. **Evidence.** Identify what you know from reading or running something (`path:line` or command output) and what you assume. Verify the assumptions behind the decision before proceeding.
3. **Alternatives.** Consider at least two viable approaches, with the cost, risk, and future complications of each. Choose one and explain why.
4. **Failure modes.** Consider existing data, concurrency and ordering, retries and idempotency, permissions and tenant isolation, half-applied migrations, partial deployments, backward compatibility, and rollback.
5. **Invariants.** Identify what must stay true before, during, and after, and where each invariant is enforced.
6. **Scope.** Do the minimum that solves the problem and state what is out of scope.
7. **Verification.** Specify how you will know it works (which test, command, or observation in the live system) and how you would find out if it breaks.
