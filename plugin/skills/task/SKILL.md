---
name: task
description: Procedure for any file change in a repo with a remote (fix, feature, refactor, docs, configuration), using an isolated worktree. Classify, enter the worktree, understand, plan, implement, verify, integrate, and close. Use before the first edit.
argument-hint: <request>
---

Request: $ARGUMENTS

Follow the steps in order. See the Orquesta rules for classification, the delegation table, and quota.

## 1. Classify
State the classification on one line, for example, “Normal: …”. The categories are question, small, normal, and complex. Answer a question here (using `Explore` if needed) and stop.

## 2. Worktree
- If you are already in this task's linked worktree (`git rev-parse --git-dir` differs from `--git-common-dir`), stay there.
- Otherwise, call `EnterWorktree` with a short kebab-case name.
- If you are in another task's worktree and created it in this session, call `ExitWorktree` with `keep` (or close it as in Close if it is finished), then create the new worktree. If the session started in that worktree, ask the user to open the new task in another terminal with `orquesta task <name> "<request>"`.
- Set up what you need to test inside the worktree (dependencies, environment), or assign it to the implementer.

## 3. Understand and plan
Ask `Explore` what you need to know about the area. Then write the plan required by the rules table. For complex or risky requests, use plan mode and wait for approval before proceeding.

## 4. Branch
Rename the branch according to project conventions before the first commit with `git branch -m <type>/<description>`. If the project has no convention, use `feat/`, `fix/`, `refactor/`, `chore/`, or `docs/`.

## 5. Implement
Edit small changes yourself. Delegate normal or complex changes.

- The brief is all the implementer will know. Include the goal, approved plan, files and patterns to follow with `path:line`, project verification commands (tests, type checks, wrappers for heavy commands, and available ports), and what to leave alone.
- In mixed mode (the Codex rules are loaded), run `orquesta quota --recommend <class>` and follow the Codex rules (`rules-codex.md`, two directories above this skill). Otherwise, or if it answers `claude` or fails, delegate to `orquesta:implementer` with `model` and `effort` from the table.
- If the implementer stops or something fails, adjust the plan and continue with the same implementer. Use `SendMessage` for Sonnet and follow the Codex rules for Codex.

## 6. Verify
- Run the area's tests and the project's required pre-PR checks with `orquesta metrics verify -- <command>`. It returns the command's exit code and records whether it passed on the first attempt.
- Always review the diff against these criteria and mark each finding as blocking or minor.
  - **Goal.** Satisfies every point of the brief and stays within scope.
  - **Correctness.** Handles edge cases, errors, existing data, and concurrency where applicable.
  - **Tests.** Cover the requested behavior. For a fix, they fail without the change.
  - **Simplicity.** Avoids unnecessary code or abstractions and reuses existing logic.
  - **Rules.** Follows the project's rules for comments, secrets, and conventions.
- For every task beyond small, ask the model that did not implement for a second opinion. Withhold your own opinion.
  - If Sonnet implemented, run `orquesta codex --review --brief -` with the original brief on stdin. For normal tasks, run it only if Codex has quota. For complex or risky tasks, always run it.
  - If Codex implemented or `--review` exits nonzero (no quota, no Codex, or timeout), give `Explore` the brief with `model: sonnet` and `effort: high`. Ask it to review the diff against the same criteria. Require a second opinion before integrating complex or risky work.
  - Verify each finding against the code before accepting it.
- Return blockers to the same implementer with `path:line` and the expected result, then verify again. Repeat until no blockers remain, up to 3 rounds. If that is insufficient, fix them yourself or revise the plan. Fix minor findings or record them in the PR.
- Count your confirmed findings and the new confirmed findings from the second opinion for the closing record.

## 7. Integrate
- Commit according to project conventions. If the project guidance requires asking before committing, ask once with the proposed message and a diff summary.
- Push and open a PR with the title and body required by project guidance.
- Wait for CI in the background (`run_in_background`) with a single call. Use the project's script if it exists, or `orquesta wait-ci <number>` (exit 0 for green, 1 for failures, and 2 for timeout).
- Fix real failures, using the same implementer if they wrote the code, then push and wait again. For known intermittent failures, rerun only the failed checks.

## 8. Close
- If you delegated implementation, record the task before removing the worktree, even if the PR is still open. Run `orquesta metrics close --class <class> --implementer codex|sonnet --rounds <requested corrections> --findings <n> --reviewer-findings <n>`. Include the last option if there was a second opinion.
- If the PR is merged and you created the worktree with `EnterWorktree` in this session, use `ExitWorktree` with `remove`. If it refuses because it cannot see commits on the original branch (for example, after a squash merge or when the main checkout is behind), use `keep` and run `orquesta clean`. Never use `discard_changes`. Cleanup removes the worktree and branch only after confirming the merge on GitHub.
- If the session started in the worktree (`claude -w`), the worktree is removed on exit if you choose to remove it, or when cleanup runs (`orquesta clean` manually, or automatic cleanup if enabled).
- If the PR is still open for review or a human merge, keep the worktree. Cleanup removes it once the PR is merged and cleanup runs.
- Give a brief final report covering the changes, the PR, the verification result, and any remaining work.
