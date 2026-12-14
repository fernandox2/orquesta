---
name: task
description: Implements and verifies a repository change in an isolated worktree. When Orquesta's session rules are loaded or the developer asks, use it before editing code, tests or project configuration for a critical change or one over 2 files or 30 changed lines.
argument-hint: <request>
---

Request: $ARGUMENTS

Use the launcher bundled with this Claude plugin. Resolve bin/orquesta from the plugin root if the terminal provides a different Orquesta installation.

1. Opus directs the task. Use `orquesta run --kind query --brief -` for repository investigations routed to Haiku. Called from the main checkout for a change, `orquesta run` creates the task worktree itself. Before direct edits, follow the `Isolation:` line from `orquesta route` (step 3): `in place` means edit where you are, and `worktree` means enter the existing task worktree or use EnterWorktree first. Classify the work as mechanical, logic or critical according to its impact and uncertainty. A mechanical edit can span several files. Treat changes to data, migrations, security, production and service contracts as critical. Use orquesta:deep for critical work and get approval for the plan.
2. Read the project's guidance and .orquesta.json. Use `orquesta prepare` to discover checks when the policy is absent, or `orquesta prepare --local` when the repository should not receive the file, and confirm the resulting commands with the repo's existing test and CI configuration.
3. Run the bundled `orquesta route --explain` with the task kind. Include the hook's task ID with `--task <id>` and the current Claude model with `--current-model <model>` when known. Pass a model pin only when the developer asked for one. `orquesta run` routes by itself, so `route --explain` before a delegation is optional.
4. For a direct decision, work in this session. Keep reads targeted and add behavior tests where needed. For a delegation decision, call `orquesta run --brief -` with the same kind and task ID and supply a focused brief on stdin. Include the requirement, relevant paths, and how to validate the change. Use repeated `--explore <question>` on both commands only for genuinely independent investigations that can shorten a larger task. Resolve any reported blockers inside the same worktree. When `orquesta run` reports `Verification pass`, its checks and any required independent review passed. Do not run them again or read the whole diff: summarize from the receipt, whose change summary (`changes` in JSON) lists every changed file, new ones included.
5. For direct edits, run `orquesta review --brief -` on critical diffs, and on logic diffs over the review threshold (2 files or 30 changed lines unless .orquesta.json sets `review_threshold`), using the original brief and task ID. It runs the checks first and stops on a failed or pending required check. Then run `orquesta verify` with the same task ID; it reuses the checks that passed. Use the final risk and base from verification. Repeat review if the change or risk classification changes. Keep review evidence outside the tracked tree using `--output <path>` if CI consumes it. Treat failed or pending required checks and blocking findings as unfinished work.
6. Integrate according to the user's and project's instructions once verification passes. Report the change, verification, and any unresolved work. Use `orquesta wait-ci <number>` when waiting for a PR's checks.

During retries, `run --fast-feedback` can use focused tests configured by the project. For a failed CI run use `wait-ci <number> --diagnose`.
