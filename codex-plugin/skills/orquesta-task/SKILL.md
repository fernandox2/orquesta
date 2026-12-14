---
name: orquesta-task
description: Route a repository change across available Codex models and verify it with project checks and an independent review.
---

Use the bundled launcher from the session context or the package's `bin/orquesta` (`bin/orquesta.cmd` on Windows). Keep work in the task's linked Git worktree and follow project guidance.

A small change within the repository's review threshold (2 files and 30 changed lines by default), not critical, skips this procedure: edit directly, then run `orquesta verify --task <id> --risk <mechanical|logic>`. If it reports the independent review pending, run `orquesta review --task <id> --brief -` with the request, then verify again.

1. Astra directs the task. Use `orquesta run --kind query --brief -` for repository investigations routed to Luna. Add `--visual` for Terra when the work involves interpreting images or screenshots. For changes in a repo with a remote, use a linked worktree. Called from the main checkout, `orquesta run` creates the task worktree itself. Before direct edits, create one if needed with the host's worktree feature or `git worktree add`, and run subsequent commands there. Identify risk as mechanical, logic or critical based on impact. Plan critical changes before editing.
2. Read the repository's .orquesta.json. If it is absent, use `orquesta prepare`, or `orquesta prepare --local` to keep the policy out of the repository, and check the generated commands against existing CI.
3. Run `orquesta route --explain` with the kind, the hook's task ID when available, and the current selected Codex model when known. If the developer pinned a model, pass it as `--model`. `orquesta run` routes by itself, so `route --explain` before a delegation is optional.
4. Implement directly in the current session for a direct route. For delegation, use `orquesta run --brief -` with the same task ID and kind. Send the requirements, relevant files and acceptance criteria. Keep investigations scoped and parallelize only independent questions through the selected route. When `orquesta run` reports `Verification pass`, its checks and any required independent review passed. Do not run them again or read the whole diff: summarize from the receipt, whose change summary (`changes` in JSON) lists every changed file, new ones included.
5. For direct critical changes, and logic changes over the review threshold (2 files or 30 changed lines unless .orquesta.json sets `review_threshold`), pass the original brief to `orquesta review --brief -`. It runs the checks first and stops on a failed or pending required check. Run `orquesta verify` for every change. Use the same task ID for review and verification. Fix confirmed blockers and verify again against the final content.
6. Report the change, the evidence, and any remaining blockers. Integrate only with explicit user or project authorization. Use `orquesta wait-ci <number>` when waiting for a PR's checks.

During retries, `run --fast-feedback` can use focused tests configured by the project. For a failed CI run use `wait-ci <number> --diagnose`.
