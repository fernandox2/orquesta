# Changelog

Releases follow [semver](https://semver.org/). The Claude Code marketplace tracks stable releases on the `estable` branch. The Codex local preview has its own version.

## 3.1.0 · 2026-12-16

Stable release for Claude Code. It includes 3.1.0-rc.1 to rc.13 and the changes below. The maintainer promoted it by exception, without the end-to-end release check. [Release note](benchmark/README.md#claude-310-release) The Codex 0.5.0 local preview is unchanged.

- **Delegation rules.** The session rules again say who does each kind of work. Questions that need more than one or two reads go to `Explore` on Haiku, with independent questions sent in parallel. Changes over the review threshold go to `orquesta run` on Sonnet in their own worktree, and critical work goes through orquesta:deep and an approved plan. Independent changes on disjoint files run in parallel, and a change is done only when `orquesta verify` passes. Without these rules, on the maintainer's account Opus made 70% of the requests, and none of 177 routed tasks used exploration or parallel work.
- **Verification gate.** With routing on, the `Stop` hook blocks a turn once when it changed files without a passing `orquesta verify`. In ten days on the maintainer's account, 174 prompts had changed files with no checks and no review.
- **Security in review.** Full, compact and delta reviews also look for injection, missing authentication or authorization checks, exposed secrets, unsafe handling of untrusted input, and data that crosses a tenant or user boundary.
- **Context notice follows the compaction window.** The notice reads the auto-compaction window from `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, the model's `modelSettings` entry or `autoCompactWindow` (400,000 when unset) and warns at half of it. It suggests `/clear` when a prompt starts unrelated work and `/compact` with a focus when the work continues. It replaces the fixed 200,000-token suggestion from rc.9.
- **Measured compaction windows.** `scripts/field_study.py` measures each auto-compaction window from the transcripts instead of simulating compaction. On the maintainer's account, a 400K window compacted 15 times less often per human prompt than 200K and cost about 41% less per request. [Maintainer's account](benchmark/README.md#maintainers-account)
- **Field trial stopped.** The pre-registered trial stopped with 7 and 5 sessions, short of its minimum. No result is claimed. [Field trial](benchmark/README.md#field-trial-pre-registered)

## 3.1.0-rc.13 · 2026-12-15

- **Session trial.** With `git config --global orquesta.trial true`, each new Claude session is assigned at random to routing on or off. It only turns routing off where it is on, and the plugin keeps measuring both halves.
- **Field study periods.** `scripts/field_study.py` takes `--since` and `--until` to cover a period, and `--trial` to compare the cost per human prompt of the two halves with a 95% bootstrap interval and a verdict.
- **Pre-registered field trial.** The protocol, metric and decision rule are published before any result. [Field trial](benchmark/README.md#field-trial-pre-registered)

## 3.1.0-rc.12 · 2026-12-15

- **Capacity without a 5-hour window.** A fresh quota sample counts with the windows it reports. An account that reports only its 7-day window, always or right after a 5-hour reset, now gets two agent slots under the same thresholds instead of one, so parallel exploration can run and one task no longer blocks every other on that account.
- **Language notice.** `orquesta configure` suggests setting Claude Code's language only when settings.json has none.
- **Compact limit trial.** With a 32 KB compact limit, the review caught both long-feature defects at about half the cost of a full review, and fell back to a full review on the long-refactor solution. The limit stays at 16 KB. [Trial](benchmark/README.md#32-kb-compact-limit-trial)

## 3.1.0-rc.11 · 2026-12-15

- **Capacity errors.** When no agent slot is free, `run` and `review` name the task and worktree holding each slot and the latest time its lease ends. With a quota window at 95% or more, the error says that launches are paused until a quota reset.
- **Fixture check.** The repository policy validates the long benchmark fixtures offline when `benchmark/` or `scripts/benchmark.py` change.
- **Per-model compaction windows.** `orquesta configure --compact-window N` names the models whose own window, saved by `/autocompact` under `modelSettings`, takes precedence over N. With a saved `auto`, Opus 5.5 keeps compacting near 367K tokens whatever N is.

## 3.1.0-rc.10 · 2026-12-15

- **Review check.** `scripts/benchmark.py --review-check` runs `orquesta review` on each case's reference solution and on its seeded defects, and reports false alarms, recall and cost per review. [Review check](benchmark/README.md#review-check)
- **Seeded defects.** The three long cases have two defects each and three holdout cases have one. `--offline`, which now includes the long cases by default, requires the grader to reject every defect and the project's checks to pass on it. Reference solutions carry regression tests for their briefs.
- **Review findings.** A `--review-check` results file keeps each review's blocking findings, and `--review-full` passes `--full` to every review.
- **Review measurement.** On 8 seeded defects that the projects' tests miss, the default and the full review each blocked all 8 with a finding on the file with the bug. Both passed the 5 reference solutions once those carried regression tests. [Measurement](benchmark/README.md#claude-310-rc10-measurement)

## 3.1.0-rc.9 · 2026-12-14

- **Equivalent bases.** `orquesta review` and `orquesta verify` no longer discard a passing result when `--base` names another commit with the same tree as the routed base. A base with a different tree is now refused before any check or model runs. The publication error names what changed: base, HEAD, change or required gates.
- **Benchmark transcripts.** `scripts/benchmark.py --e2e --traces DIR` keeps each arm's transcripts. [End-to-end trials](benchmark/README.md#end-to-end-trials)
- **Field study.** `scripts/field_study.py` estimates context, delegation, review and compaction costs from your local ledger and transcripts. Every section uses the tasks matched to their transcripts. [Field study](benchmark/README.md#field-study)
- **Review answers.** A review that puts prose around its findings is no longer discarded. When the whole answer is not a valid findings object, the last fenced `json` block is read, or without one the last JSON object in the text, under the same validation.
- **Review outcomes.** Each review attempt with a parsed verdict records its blocking finding count, shown as `blocking` in `orquesta metrics report --json`. The field study reports reviews by mode and reason, those with blocking findings, repeats after a pass and fix loops.
- **Earlier compaction.** `orquesta configure --compact-window N` sets `autoCompactWindow` (at least 100000) in the account's settings, and `off` removes it. `--remove` removes it only if configure set it.
- **Compaction summaries.** With routing on, a `PreCompact` hook asks the summary to keep Orquesta's working state, including the latest task's worktree and branch.
- **Compaction suggestion.** Above 200,000 tokens of context, the context notice also asks the director to suggest `/compact` when a prompt starts new work.
- **Field study results.** Published the maintainer's account results as shares, without amounts. [Maintainer's account](benchmark/README.md#maintainers-account)

## 3.1.0-rc.8 · 2026-12-14

- **Long-task benchmark.** `scripts/benchmark.py --split long` runs three multi-module tasks on a shared inventory library: a feature, a bug hunt and a refactor. A case can name a shared project and set its own `budget_seconds`. `orquesta benchmark` reads these pairs; the release check does not count them. [Long tasks](benchmark/README.md#long-tasks)
- **Director context.** Every end-to-end arm records the requests, maximum and mean context of its director session, and prints the maximum and mean.
- **Long-task pilot.** On the three long cases the plugin arm cost 2.67 times Claude Code alone and took 2.6 times as long, with every change accepted in both arms. Claude Code alone finished each task in 6 to 9 requests, and the director's maximum context was only 4 to 11% smaller than its own. In one case three full independent reviews ran for one implementation. [Pilot](benchmark/README.md#pilot-310-rc8)

## 3.1.0-rc.7 · 2026-12-14

- **Review threshold.** A `logic` change that touches at most 2 files and 30 changed lines against the base, new files included, no longer requires independent review. Binary files and submodules always count as over the limit. Critical changes are still always reviewed. Set `"review_threshold": {"files": 2, "lines": 30}` in `.orquesta.json`; 0 and 0 reviews every logic change. A review that exists is still recorded and can block. Once a review of a task has had blocking findings, that task needs a passing independent review whatever its size. So does any later `logic` or critical verification in the same worktree or checkout, from any task, until a review passes there.
- **Fast path for small changes.** The director makes them in its own session, without the task skill or `orquesta route`, and then runs `orquesta verify --task <id> --risk <mechanical|logic>`, followed by `orquesta review` if the independent review is pending. On a task without a route, `verify` records a direct route for the current session, so the task can end accepted.
- **Change summary.** The `orquesta run` receipt lists the changed files with their insertions and deletions, as text and as `changes` in JSON.
- **Pilot, third round.** On the four calibration cases the plugin arm cost 1.14 times Claude Code alone, against 1.9 in the second round. In three cases the director made the change itself at 0.92 to 0.95 times the cost. [Third round](benchmark/README.md#third-round-310-rc7)

## 3.1.0-rc.6 · 2026-12-14

- **Fewer director turns.** `orquesta run` started for a change from a guarded main checkout creates the task worktree and runs there, and reports its path. It still refuses when tracked files have uncommitted changes, or when `.orquesta.json` is there but untracked.
- **`auto` isolation.** `git config orquesta.isolate auto` allows direct edits in the main checkout unless the task is critical. Under auto, the first session that edits the main checkout keeps it while it is active or has uncommitted changes there; other sessions use a task worktree. `orquesta run` still uses a task worktree, and `orquesta route` reports the decision. It is the recommended level and `block` the strict one. Accounts and policies that resolve to `block` keep it.
- **No repeated verification.** The managed implementer is told that Orquesta runs the checks and review, and the task skills tell the director not to repeat them after `Verification pass`.
- **Pilot, second round.** On the same four cases, the plugin arm cost 20% less than in the first round, US$0.79 against US$0.98, or 1.9 times Claude Code alone. Its director took 6 or 7 turns instead of 9 or 10. [Second round](benchmark/README.md#second-round-310-rc6)

## 3.1.0-rc.5 · 2026-12-14

- **Fixes.** `orquesta verify --task` also keeps its task when the turn ends while its checks run, and records the result. A verify for a task that has already ended stops before running any check.
- **End-to-end pilot.** On the four public calibration cases, the plugin cost 2.4 times as much as Claude Code alone, with every change accepted in both arms. The runner now lets managed runs log in, and stops without recording a pair that the provider refused. [Pilot](benchmark/README.md#pilot-on-calibration-cases)

## 3.1.0-rc.4 · 2026-12-14

- **Fixes.** A background `orquesta run --task` or `review --task` keeps its task when the turn ends and records its checks and review.

## 3.1.0-rc.3 · 2026-12-14

- **Experimental features need an opt-in.** `impact`, `rename`, `follow`, `resume`, `review --incremental` and `run --incremental-review` are off until `git config orquesta.experimental true` or `ORQUESTA_EXPERIMENTAL=1`. They are outside the public interface, and the task skills no longer mention them. [Experimental features](docs/experimental.md)
- **`orquesta task` stays in the current account.** `--account auto`, or `git config orquesta.accountPick auto`, picks the account with the most remaining quota as before. [Using several accounts](docs/accounts.md)

## 3.1.0-rc.2 · 2026-12-13

- **Adoption levels.** A new installation only measures. Hooks record usage, with no rules, routing guidance or edit guard. `git config orquesta.route true` turns on routing. `git config orquesta.isolate block` or `ask`, or `"isolation": "worktree"` in `.orquesta.json`, requires a worktree before edits in a shared checkout, and `orquesta run` needs one under both. The `orquesta:task` and `orquesta:deep` skills tell Claude to wait until routing is on or you ask. Accounts set up with `orquesta configure` before 3.1 keep routing and blocking, and each account shows its level once.
- **`orquesta configure` changes only what you choose.** `--statusline`, `--explore`, `--subagent-model` and `--terminal` each apply one change, `--all` applies the previous default, and with none of them nothing changes. `/orquesta:configure` asks about each change. `--no-explore` is deprecated.
- The end-to-end plugin arm runs `orquesta configure --subagent-model --explore` and turns on routing and blocking in its repository.
- **Policy schema.** `schema/orquesta.schema.json` describes `.orquesta.json`, and `orquesta prepare` links it so editors validate the file. `prepare` also detects checks for .NET, Deno, Ruby, PHP and Make.
- **Project policies.** `SECURITY.md` explains how to report a vulnerability privately, `CONTRIBUTING.md` how to propose changes, and the README a stability policy for the public interface.

## 3.1.0-rc.1 · 2026-12-13

- **End-to-end benchmark.** `scripts/benchmark.py --e2e` gives the same request to Claude Code with and without the plugin. Each arm starts from a clean configuration in its own directory, and the plugin arm runs `orquesta configure` first. Its cost adds the director session to every managed run, and a hidden test grades the changed tree. The `--max-cost-usd` cap stops the campaign before a pair whose reserve (twice `--max-run-usd` plus the largest managed spend seen so far) would pass it. The cap is an estimate: a director that finishes above `--max-run-usd`, or managed runs costlier than any earlier pair's, can take the total past it, and the final line always reports the total spent. Live runs are not supported on Windows. [Protocol](benchmark/README.md#end-to-end-trials)
- **Release criteria.** Cost in USD per accepted change replaces tokens as the primary metric. A release needs end-to-end results on 24 held-out cases with at least four per stratum, no more escaped defects than direct, an acceptance difference within 5 points, a positive lower bound on USD savings, and a median cost ratio of at most 1.10 in every stratum. `orquesta benchmark` lists why a group does not qualify. Codex runs do not record cost yet, so Codex groups cannot qualify or be certified until they do.
- **Held-out corpus.** 25 cases in Python, TypeScript and Go: tiny edits, single functions, multi-file changes and bug fixes with edge traps. Offline validation checks that each grader rejects the base and accepts a reference solution.
- The 3.0.0 measurement is now labeled a managed-run comparison: both arms ran inside Orquesta, and the director session was not measured.

## 3.0.0 · 2026-12-13

Stable release for Claude Code, promoted from 3.0.0-rc.7. The same source tag includes the Codex 0.5.0 local preview.

- **Upgrading from 2.x.** The mixed Claude–Codex workflow is retired. Use the Claude plugin for Opus, Sonnet and Haiku, or install the standalone Codex plugin for Astra, Sol, Luna and Terra. Read historical measurements with `orquesta metrics report --legacy`. [Upgrade instructions](README.md#update-and-uninstall)
- Project checks run before independent review. The release adds focused tests during retries, CI diagnostics on the observed PR commit, verified symbol renames, and cross-session PR monitoring with `follow` and `resume`. Evidence reuse between review rounds remains opt-in. [Commands and examples](README.md#faster-feedback-while-working-on-a-change)
- **Release measurement.** On five held-out Python tasks, the default Claude routes both accepted 5/5 with zero escaped defects. Orquesta took 20.3 s at the median and used 52,714 tokens per accepted change. The direct CLI took 30.7 s and used 55,720. The maintainer approved a one-release exception because the automated gate requires fewer escaped defects and a positive lower bound on token savings. The observed token interval was −4.19% to +13.92%. [Benchmark report and protocol](benchmark/README.md#claude-300-release-measurement)

## 3.0.0-rc.7 · 2026-12-12

- Required checks must finish successfully before a reviewer starts. Projects can opt into focused Vitest, pytest or unittest diagnostics during retries.
- `wait-ci --diagnose` identifies a failed GitHub Actions job on the observed head. `tasks` requires a successful check to display green.
- `impact` reports symbol references using the project's TypeScript service or Rope. `rename --check` runs project checks on the patch in a private checkout. `rename --apply` repeats those checks before changing the task worktree.
- The opt-in `review --incremental` and `run --incremental-review` pilot carries checked claims and their evidence forward. `review --full` requests a fresh full review. The paired benchmark covers Python and TypeScript on both providers.
- `follow` and `resume` share PR status and changes across worktrees and providers and monitor GitHub without a model.

## Codex 0.5.0 · 2026-12-12

- Includes the focused feedback, CI diagnostics, symbol tools, review evidence and PR monitoring described in 3.0.0-rc.7.

## 3.0.0-rc.6 · 2026-12-10

- `orquesta tasks --all` lists the task worktrees of every repository where Orquesta recorded tasks, from any directory. Worktrees ending in the 2.x `--codex` suffix are no longer hidden.
- `orquesta tasks` asks `gh` for each worktree's branch in parallel instead of reading the last 300 PRs with their CI, which took 20 seconds in a repository with many PRs.
- `orquesta wait-ci` exits with 3 and shows `gh`'s message when `gh` is missing or cannot read the PR or its checks three times in a row, instead of waiting until the time limit.
- `metrics report` (JSON `version` 2) counts only routed work in `workflow`. A new `prompts` section counts the hook's other prompts as answers, unrouted changes, interrupted or open, and quota observations name their account.

## Codex 0.4.0 · 2026-12-10

- Adds `orquesta tasks`, `orquesta clean` and `orquesta wait-ci`, and includes the report changes from 3.0.0-rc.6.

## 3.0.0-rc.5 · 2026-12-10

- `orquesta prepare --local` keeps the policy in the repository's Git directory, shared by its worktrees, for repositories that should not receive `.orquesta.json`. CI never reads it. `route --explain` and `verify` name the policy they used.
- `run` and `review` use the compact review by default for logic changes in any language when their checks pass. It also receives `AGENTS.md` and the guidance of the changed directories. Binary files, symlinks, submodules, large patches or guidance, and checks that did not pass lead to the full review, and `--variant full` requests it. `metrics report` groups reviews by mode and reason.
- `orquesta review` runs the checks before reviewing and stops if one fails. `run`, `review` and `verify` reuse a check that passed in the last hour for the same content, and a retry receives the end of each failed check's output.

## Codex 0.3.0 · 2026-12-10

- Includes the local policy, the checks cache, retry evidence and checks before `review` from 3.0.0-rc.5. Reviews stay full.

## 3.0.0-rc.4 · 2026-12-10

- `orquesta tokens --sessions` lists director sessions by the API-equivalent cost Claude Code saves for each one, with requests, median and first context, compactions and changed lines. `orquesta formats` also checks that saved cost.
- When a Claude conversation's context reaches `orquesta.contextBudget` (150,000 tokens by default, `0` turns it off), the prompt hook reminds the director to delegate broad reading and multi-file implementation.
- `orquesta configure` sets `CLAUDE_CODE_SUBAGENT_MODEL=sonnet`, so subagents without a model stop inheriting the director's model. Run `/orquesta:configure` in each account to apply it. `--remove` takes it back if it is unchanged.

## 3.0.0-rc.3 · 2026-12-09

- `route`, `run`, `review` and `verify` accept a task that already has a recorded route. They failed with `AttributeError: 'str' object has no attribute 'get'`.
- `run` combines `--kind` and `--risk` the way `route` does before reusing a task's recorded route. A `run` with the same flags as a `route --risk critical` now reuses that route, and a higher `--risk` than the recorded route is rejected instead of running at the recorded kind.

## Codex 0.2.2 · 2026-12-09

- Includes the 3.0.0-rc.3 fix for commands that reuse a task's recorded route.

## Codex 0.2.1 · 2026-12-08

- Use the native manifest in the local Codex build so Codex 0.174 discovers the five bundled lifecycle hooks.

## 3.0.0-rc.2 · 2026-12-08

- Claude starts Orquesta directors on the Opus alias, assigns independent review to Opus, routes edits to Sonnet, and sends investigations to Haiku.
- The Codex 0.2.0 local preview starts directors on Astra, routes edits to Sol, and selects Luna or Terra for investigations.
- Benchmark exports include observed model, effort, rounds, time and usage per attempt, with Git evidence for independently graded changes.
- Claude's opt-in `compact` review and `focused` implementation variants are reproducible from the [Python benchmark report](benchmark/claude-python.md).

## 3.0.0-rc.1 · 2026-12-08

Release candidate for Claude Code. The standalone Codex package is available as a local preview. Held-out evaluations govern promotion to the stable channel.

- Orquesta for Claude routes between Claude models. The former Claude–Codex mode and comparison commands have been retired. Use the standalone Codex package for Codex tasks.
- Small changes can stay in the current session. Model assignments, effort and concurrency are explained by `orquesta route`.
- Repository policy, checks, performance budgets and independent reviews feed `orquesta verify`. Evidence is bound to the checked change.
- Record attempts, usage and outcomes locally. Compare held-out trials with `orquesta benchmark` and read 2.x reports with `orquesta metrics report --legacy`.
- Configuration uses the account's selected model. Existing settings, metrics and comparison worktrees remain available after upgrading.

## 2.0.0 · 2026-12-07

One `orquesta` command with English names, Windows support, English prose with a Spanish README, and measured savings. The first session with 2.0 migrates each account on its own.

**Breaking: every command is now `orquesta <command>`.**

| 1.x | 2.0 |
|---|---|
| `tarea <name> ["request"] [-c account]` | `orquesta task <name> ["request"] [-a account]` |
| `tarea --traspasar`, `orquesta-traspasar` | `orquesta handoff <name> [--to account]` |
| `tareas`, `cuota`, `formatos`, `limpiar` | `orquesta tasks`, `quota`, `formats`, `clean` |
| `gasto`, `memoria`, `metricas`, `espera_ci` | `orquesta tokens`, `memory`, `metrics`, `wait-ci` |
| `orquesta-codex`, `orquesta-configurar` | `orquesta codex`, `orquesta configure` |
| `orquesta-barra`, `orquesta-inicio`, `orquesta-guardia` | `orquesta statusline`, `orquesta hook session-start`, `orquesta hook guard` |
| skills `orquesta:tarea`, `a-fondo`, `configurar`, `preparar` | `orquesta:task`, `orquesta:deep`, `orquesta:configure`, `orquesta:prepare` |
| agent `orquesta:implementador` | `orquesta:implementer` |

- Options are in English too, such as `--brief`, `--class mechanical|normal|hard`, `--review`, `--continue`, `--separate`, `--adopt`, `--recommend` and `metrics close --implementer`.
- Git keys and environment variables are in English, such as `orquesta.mode mixed`, `orquesta.cleanup`, `ORQUESTA_ACCOUNTS` and `ORQUESTA_DATA`. The 1.x names still work as aliases, `orquesta.modo mixto` included. The default account label `cuenta1` is now `default`, with `cuenta1` as an alias.
- Data on disk does not change.

**Migration.** The first session with 2.0, or `orquesta configure`, updates each account:

- The stable copy becomes a mirror of the launchers, libraries, shell scripts, rules and `Explore`, and drops the 1.x files.
- A 1.x status line becomes `orquesta statusline`.
- `Explore` is updated if you did not modify it.
- Your `.zshrc` is not edited. Its 1.x line keeps working, and each old name tells you the new one: `cuota` prints `'cuota' is now 'orquesta quota'`.

**Windows.** Native support, with Git for Windows (it brings `git` and the Git Bash that runs the hooks and the status line) and Python 3.8 or later. `orquesta` runs from cmd, PowerShell and Git Bash. Shared memory uses directory junctions, and `orquesta clean` is now in Python.

**Language.** The rules, skills, agents and docs are in English, with `README.es.md` in Spanish. Replies follow Claude Code's `language` setting, and what goes into a repo follows that project's guidance.

**Rules.**

- At 95% of a window, the director tells you the usage, when it resets and your options before continuing.
- In mixed mode, near the limit, implementation follows `orquesta quota --recommend`. At 95%, the director first delegates the rest of the plan to Codex.
- A change to more than 2 files is never small, even when it is mechanical or only comments, so the director delegates it.
- If the director cannot create the task's worktree, it stops and tells you why instead of editing elsewhere.

**Measured savings.** A README section reports the director evals on 1.0.0 and 2.0, and the mixed-mode metrics.

## 1.0.0 · 2026-12-07

First stable release.

- Director rules for classifying requests, delegating with `model` and `effort` from a table, and slowing down at high quota usage.
- `orquesta:tarea` gives each change an isolated worktree, with verification, review against fixed criteria, and a second opinion from another model.
- `orquesta:implementador` and Orquesta's `Explore`, which reads with Haiku.
- Mixed mode with Codex for quota-based delegation, paired comparisons, and second opinions.
- Terminal commands `tarea`, `tareas`, `cuota`, `limpiar`, `gasto`, `memoria`, `metricas`, `espera_ci`, and `formatos`.
- Handoffs between accounts, shared memory, and per-task metrics.
- Warnings when quota or token data uses an unknown format, replacing misleading zeroes.
- Codex reviews receive the diff in the brief and read only what is necessary.
- Director evals run with and without the plugin.
