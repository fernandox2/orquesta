[Español](README.es.md)

# Orquesta

Orquesta provides two independent plugins for development. **Orquesta for Claude Code**
uses Claude models. **Orquesta for Codex** uses Codex models. Both support local task
routing, worktree isolation, project checks, independent review, and usage measurement.

Each plugin assigns a director, an implementer and a model for investigations.
Critical changes, and logic changes above a small size, receive independent review from a new session, which also looks for security flaws.
Orquesta measures coordination, verification, review, retries and failed attempts.

## Available versions

**Orquesta 3.1.0** is the stable release for Claude Code as of December 16, 2026. It includes 3.1.0-rc.1 to rc.13, restores the director's delegation rules, adds a verification gate and looks for security flaws in review. The maintainer promoted it by exception, without the end-to-end release check. **Orquesta for Codex 0.5.0** remains a local preview from the 3.0.0 tag. [Release notes](CHANGELOG.md#310--2026-12-16)

With 3.0 you can run related tests first during a retry and locate the CI job that failed on the PR commit. [Commands and examples](#faster-feedback-while-working-on-a-change)

## Recent measurements

**End-to-end comparison: pending.** From 3.1, a savings claim needs the end-to-end benchmark. It gives the same request to Claude Code with and without the plugin, and each arm's cost adds the director session to every managed run. A release qualifies only on 24 held-out cases in four strata, with no more escaped defects than Claude Code alone, acceptance within 5 points, lower USD cost, and no stratum more than 10% costlier. A pilot on four small public cases, one run each, found that the plugin cost 2.4 times as much as Claude Code alone. After 3.1.0-rc.6 and rc.7 cut the director's turns and sent small changes straight to the current session, it cost 1.14 times, with every change accepted in both arms. On three longer tasks across several modules it cost 2.67 times as much as Claude Code alone, which finished each in under 10 requests, while the director's maximum context was only 4 to 11% smaller. On the maintainer's own usage over 5.6 days, re-reading accumulated context was half of the director's cost, and 74% of tasks started above 200K tokens of context. The [field study](benchmark/README.md#field-study) estimates, under stated assumptions, that delegated work cost 30 to 78% of doing it in the director's session. 41 of the 48 delegated tasks it measured were handed off with more than 200K tokens of context. [Protocol](benchmark/README.md#end-to-end-trials) · [Pilot](benchmark/README.md#pilot-on-calibration-cases) · [Long tasks](benchmark/README.md#pilot-310-rc8)

**Managed-run comparison (3.0.0).** Both arms ran inside Orquesta's harness with the task kind supplied, and the director session was not measured. On five held-out Python tasks, Claude Code 2.1.346 ran each task once per route at commit `82576c5`. The direct CLI used Opus 5.5. Orquesta used Sonnet 5.5 for implementation and Opus 5.5 for independent review.

| Outcome | Direct CLI | Orquesta |
|---|---:|---:|
| Changes accepted on the first attempt | 5/5 | 5/5 |
| Escaped defects | 0 | 0 |
| Median time per accepted change | 30.7 s | 20.3 s |
| Tokens per accepted change | 55,720 | 52,714 |

Median time fell **33.8%** (paired 95% interval 23.97% to 49.26%). Observed token savings were **5.4%**, with an interval from −4.19% to +13.92%. With the token result inconclusive and both routes tied on escaped defects, the maintainer promoted 3.0.0 by exception for this release. [Release benchmark report](https://github.com/fernandox2/orquesta/releases/download/orquesta--v3.0.0-rc.7/claude-holdout-82576c5-summary.json)

| Other measurement | Observed result |
|---|---|
| Compact Claude review | In 15 trials on five Python tasks with Sonnet implementing in all three arms, adjusted grading accepted 15/15 changes per arm. Compact used 54,848 tokens per accepted change, 25.7% below full review (73,858). Direct used 42,356. [Model-matched comparison](benchmark/claude-python.md#reserved-cases) |
| Focused tests on a retry | Across 24 local runs with a simulated provider, median time through failure and correction fell 47.9% on the larger Python suite and 30.4% on TypeScript. When the suite contained only the related tests, the extra diagnostic added 8.2% and 12.0%, respectively. [Timings and protocol](benchmark/fast-feedback.md) |
| Incremental review | Across 120 live reviews of ten PR histories, the pilot detected all six seeded defects on each provider. All 20 second rounds in the pilot required full review. It used 13.0% more total tokens on Claude and 16.3% more on Codex than always reviewing the full PR. It remains [experimental](docs/experimental.md#incremental-review). [Results and follow-up controls](benchmark/review-rounds-results.md) |

## Requirements

- Claude Code 2.1.293 or later, or Codex CLI 0.174 or later for the standalone Codex plugin.
- **macOS and Linux.** `git`, Python 3.8 or later, and a POSIX shell.
- **Windows.** Git for Windows is required. It provides `git` and Git Bash, which runs the hooks and status line. Install Python 3.8 or later, available as `py -3`, `python`, or `python3`. Run `orquesta` from cmd, PowerShell, or Git Bash.
- Optional tools include `gh` for PRs and CI, `lsof` for worktree usage on macOS and Linux, and Docker for labeled resources.

## Installation for Claude Code

Install Orquesta 3.1.0 from the stable Claude Code channel.

```sh
claude plugin install orquesta --marketplace fernandox2/orquesta#estable
```

To install the stable channel from a session, run these commands.

```
/plugin marketplace add fernandox2/orquesta#estable
/plugin install orquesta@orquesta
```

From 3.1, Orquesta starts by measuring only. Its hooks record prompts, sessions and quota on your machine and add no rules or guard. Orquesta's skills tell Claude to use them only once routing is on or you ask for them. Turn on each level when you want it.

| Level | How to turn it on | Effect |
|---|---|---|
| Measure | On after installing | Records usage for `orquesta metrics report` and `orquesta tokens`. No rules and no guard. |
| Route | `git config --global orquesta.route true` | The director classifies each request, delegates implementation to Sonnet and reading to Haiku, and verifies the result. |
| Isolate | `git config --global orquesta.isolate auto` (recommended), `block` (strict) or `ask` | In the main checkout of a repo with a remote, `auto` moves edits to a worktree only when the task needs one. `block` always does, and `ask` needs your approval for each edit. |

Leave out `--global` to set a level for one repo. Accounts set up with `orquesta configure` before 3.1 keep routing and blocking, and their first session after the update says so.

To measure Orquesta against Claude Code alone on your own work, run `git config --global orquesta.trial true`. Each new Claude session is then assigned at random to routing on or off, and the plugin keeps measuring both. `python3 scripts/field_study.py --trial --since <start date>` compares the cost per prompt of the two halves. Unset the key to end the trial.

`/orquesta:configure` offers the account changes a plugin cannot make by itself: the status line with quota, the `Explore` agent, the subagent model, terminal commands and earlier compaction. It shows a preview and applies only the changes you choose. Open a new terminal if you added the terminal commands.

The `estable` branch advances when a stable release is promoted. To receive its updates, enable auto-update for `orquesta` in the Marketplaces tab of `/plugin`. [Changelog](CHANGELOG.md)

**Installations before 1.0.0.** Your marketplace follows main until you switch it to `estable`. In each account, run `claude plugin marketplace remove orquesta` and then the installation command above. Removing the marketplace uninstalls the plugin and preserves the setup from `orquesta configure` and your memory.


## Installation for Codex

To install the 0.5.0 preview, build the local marketplace from the `orquesta--v3.0.0` tag. From a fresh directory, run the following commands.

```sh
git clone --branch orquesta--v3.0.0 --depth 1 https://github.com/fernandox2/orquesta.git
cd orquesta
python3 scripts/build_codex.py
codex plugin marketplace add ./dist/codex
codex plugin add orquesta-codex@orquesta-native
```

Restart Codex, review the bundled hooks in its hook browser and use the
`orquesta-task` skill. To run the CLI from a terminal, use
`dist/codex/orquesta-codex/bin/orquesta` or the installed package's launcher.
On Windows use `orquesta.cmd`. Besides the workflow commands, the package
includes `tasks`, `clean` and `wait-ci`. Each installation uses its corresponding
provider's authentication and session files. The Codex package is currently a
local preview.

## Several accounts

Orquesta for Claude supports your own Claude Code accounts. Sign in to each account through its service's official flow.

Orquesta does not read, copy, or store credentials or session tokens. When transferring a session, it copies conversations between your accounts.

Each account is subject to its own terms and limits. [Anthropic Usage Policy](https://www.anthropic.com/legal/aup), [Anthropic Consumer Terms](https://www.anthropic.com/legal/consumer-terms), [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [OpenAI Terms of Use](https://openai.com/policies/terms-of-use/).

Install the plugin and run `/orquesta:configure` separately for each Claude Code account (each `CLAUDE_CONFIG_DIR`). Orquesta finds `~/.claude` (`default`) and `~/.claude-<label>` directories, or uses the paths in `ORQUESTA_ACCOUNTS`, separated by `:` on macOS and Linux or `;` on Windows.

## Language

Set `language` from `/config` in Claude Code or add `"language": "spanish"` to `settings.json`. The setting controls the language of replies. Commits, PRs, code comments, and docs follow project guidance.

## Usage

With routing on, make a request in any session. The director classifies it, chooses a route and effort, delegates, and creates the worktree when the request requires file changes. A small change, up to 2 files and 30 changed lines and not critical, is made directly in the current session and checked with `orquesta verify --task <id> --risk <mechanical|logic>`, which also records the task's route.

| Command | What it does |
|---|---|
| `orquesta task <name> ["<request>"] [-a\|--account <account>\|auto]` | Terminal. Starts a session in worktree `<name>`. With no `--account`, it uses the current account. If the worktree already exists, it resumes the conversation. |
| `orquesta handoff <name> [--to <account>] [--dry-run]` | Terminal. Transfers a worktree's conversation to another of your accounts. See [Using several accounts](docs/accounts.md#handoff-between-accounts). |
| `orquesta tasks [--all] [--json]` | Terminal. Lists the repo's linked worktrees with branch, uncommitted changes, commits ahead of `origin/<default branch>`, PR status (open, draft, merged, or closed), PR CI (green, red, or pending), and whether a process is inside (`in use`). Asks `gh` for each worktree's branch in parallel. With `--all`, it also lists the repositories where Orquesta recorded tasks, adds a REPO column and works from any directory. With `--json`, it prints the same data as JSON, including each entry's repository. |
| `orquesta wait-ci <pr> [--sha <sha>] [--interval <s>] [--max-minutes <m>]` | Terminal. Waits for PR CI and exits with 0 for green, 1 for failures, 2 for timeout, or 3 when `gh` is missing or cannot read the PR three times in a row, with `gh`'s message. Used by `orquesta:task` to wait for CI. |
| `orquesta tokens [--since 7d\|YYYY-MM-DD] [--project <text>] [--all] [--sessions] [--json]` | Terminal. Shows token usage by model from saved conversations, with separate counts for the director and subagents. With `--sessions`, it lists director sessions by cost. See “Director spend.” |
| `orquesta memory status`, `orquesta memory merge <source-account> <central-account> [--dry-run]`, `orquesta memory link` | Terminal. Shares a single memory per project across accounts. See [Using several accounts](docs/accounts.md#shared-memory-across-accounts). |
| `orquesta quota` | Terminal. Shows 5-hour and 7-day usage for each Claude account (`*` marks the current account and the data comes from the status line). |
| `orquesta formats` | Terminal. Checks the Claude Code transcript and quota formats. Exits with 1 on a mismatch. |
| `orquesta metrics report [--since 30d] [--json]` | Terminal. Reports verification outcomes, per-task token usage and elapsed time for routed work, and counts the other prompts apart. See “Measuring the new workflow.” |
| `orquesta clean [--dry-run] [--remote]` | Terminal. Runs cleanup manually. With `--remote`, also deletes branches on origin with merged PRs. |
| `orquesta impact`, `orquesta rename` | Terminal. [Experimental](docs/experimental.md#impact-and-rename). Inspects references to a symbol, and previews or applies its rename. |
| `orquesta follow`, `orquesta resume` | Terminal. [Experimental](docs/experimental.md#follow-and-resume). Tracks a PR and recovers its next decision. |
| `/orquesta:task <request>` | In a session, runs the full procedure for a change. The director invokes it automatically. |
| `/orquesta:deep` | Raises reasoning effort to maximum for the rest of the turn. The director invokes it for difficult work. |
| `/orquesta:prepare` | Prepares the current project for the workflow. |
| `/orquesta:configure` | Offers the status line, `Explore`, the subagent model, terminal commands and the adoption levels, and applies the ones you choose. |

## Automatic behavior

- **Rules.** With routing on, a hook delivers the director's rules on session start, `/clear`, and compaction. They say who does each kind of work: the director, `Explore` on Haiku, or Sonnet through `orquesta run`. They also cover parallel runs on disjoint files, verification before a change is done, and quota. Project guidance and memory take precedence.
- **Guard.** With `orquesta.isolate block`, blocks edits in the main checkout of a repo with a remote, and the director moves to a worktree. With `ask`, Claude Code asks you before each of those edits. With `auto`, a critical task always needs a worktree. Under auto, the first session that edits the main checkout keeps it while it is active or has uncommitted changes there; other sessions use a task worktree. Active means it has an open task in the repository started in the last 12 hours, or one that ended in the last 30 minutes, and uncommitted changes means changes to tracked files. `orquesta route` prints the decision as `Isolation:` without claiming the checkout. Under `auto`, `block` and `ask`, a change started with `orquesta run` from the main checkout runs in a linked worktree that Orquesta creates under `.claude/worktrees/`, because a managed run cannot answer that prompt. It refuses when tracked files there have uncommitted changes, or when `.orquesta.json` is there but not tracked by Git. `"isolation": "worktree"` in a repo's `.orquesta.json` means `block` for anyone who has not set `orquesta.isolate`. For a repo where you work directly, use `git config orquesta.direct true`.
- **Stable copy.** On session start, the hook refreshes the stable copy in `<account>/orquesta/` if installed by `orquesta configure`. It includes the launchers, commands, rules, and implementer. The account's `Explore` also refreshes as long as you have left it unmodified.
- **Status line.** Shows the model, effort, worktree, branch, context usage, 5-hour and 7-day usage with reset times, and PR. It saves usage to `<account>/orquesta-cuota.json` for `orquesta quota` and `orquesta task`, and appends to the metrics history every 10 minutes if usage changed.
- **Context notice.** With routing on, when a prompt arrives and the conversation's last request carried at least `orquesta.contextBudget` tokens of context (150,000 by default), the director is reminded to delegate broad reading and multi-file implementation, and to suggest `/clear` or a new task only when the prompt starts unrelated work. Above half of the account's auto-compaction window (`CLAUDE_CODE_AUTO_COMPACT_WINDOW`, else the session model's `autoCompactWindow` in `modelSettings`, else the top-level `autoCompactWindow` in `settings.json`, else 400,000, so 200,000 by default), it also warns that auto-compaction would interrupt new work and asks the director to suggest `/clear` at the end of the turn when the prompt starts unrelated work, or `/compact` with a focus on what continues when the new work builds on the conversation. Set the key with `git config`, globally or per repo. `0` turns the notice off.
- **Compaction summaries.** With routing on, a `PreCompact` hook asks every summary, manual or automatic, to keep the working state: worktree and branch, pull requests, verification and review results, unfixed blocking findings, background commands and unanswered questions. It never blocks or starts a compaction.
- **Verification gate.** With routing on, the `Stop` hook blocks once when a turn changed files without a passing `orquesta verify`. Claude then verifies the change or says in its reply why the changes are not this session's to verify. A second stop in the same turn closes the task as usual.
- **Shared memory.** If the account has `<account>/orquesta/memoria-central` (created by `orquesta memory merge`), new projects are linked to central memory in the background on session start.
- **Optional cleanup.** Off by default. Enable it with `git config --global orquesta.cleanup true` (or `/orquesta:configure --auto-cleanup`) and disable it for a repo with `git config orquesta.cleanup false`. Repo configuration takes precedence. When enabled, cleanup runs in the background on session start, at most once every 10 minutes per repo. `orquesta clean` runs on demand every time.

### What cleanup removes

- Worktrees with merged branch PRs, their branches, and Docker containers and volumes labeled `orquesta.worktree=<name>`.
- Local branches with no worktree that have a merged PR or are already contained in the default branch.
- With manual `--remote`, origin branches with a merged PR and no open PR.
- Cleanup also fast-forwards (`--ff-only`) the main checkout if it is on the default branch. Any development server running there will reload with the new code.

### What cleanup preserves in ordinary worktrees

- A worktree with uncommitted changes or a running process, a detached worktree, or a locked worktree (except a lock from a Claude session that has ended).
- Unmerged work and worktrees with open PRs.
- The `main`, `master`, `develop`, and `staging` branches, and the repo's default branch.
- Ordinary branches without a confirmed merge. Without `gh`, cleanup considers contained branches whose remote branch is gone. On Linux, it uses `/proc` if `lsof` is missing.
- Everything on origin unless you pass `--remote`.

To preview cleanup, run `orquesta clean --dry-run`.

## Handoff between accounts

`orquesta handoff` continues a worktree's conversation in another of your accounts. See [Using several accounts](docs/accounts.md#handoff-between-accounts).

## Shared memory across accounts

`orquesta memory` shares one memory per project across your accounts. See [Using several accounts](docs/accounts.md#shared-memory-across-accounts).

## Routing and verification

Prepare a repository once with `orquesta prepare`. It detects checks for Go, Rust, Gradle, Maven, Python, `package.json` scripts, .NET, Deno, Ruby, PHP and Make, and links [the policy schema](schema/orquesta.schema.json) so editors validate the file. Review `.orquesta.json`
against your project's CI and commit it. When the repository should not
receive that file, `orquesta prepare --local` writes the policy to its Git
directory instead, where every worktree shares it. Orquesta reads the base
commit's policy, then the working tree's, then the local one, and
`route --explain` and `verify` name the one they used. Each check declares its
command as an argument array and scopes it to file patterns. Changes to source files need a
matching check. Critical changes always require independent review, and
mechanical ones never do. A logic change requires it when, against the base, it
touches more than 2 files or more than 30 added plus removed lines, new files
included; a binary file or a submodule always counts as over the limit. Change
the limit with `"review_threshold": {"files": 2, "lines": 30}`; 0 and 0 reviews
every logic change. A review that exists is still recorded and can block, and
after a review of a task has had blocking findings, that task needs a passing
independent review whatever its size. So does any later logic or critical
verification in the same worktree or checkout, from any task, until a review
passes there.
Use `performance_paths` and `benchmarks` to measure performance-sensitive
changes with the same command on the base and the proposed tree.

| Command | Use |
|---|---|
| `orquesta route --kind mechanical --explain` | Inspect the route, effort, quota and sample size. Use `--json` for automation. |
| `orquesta run --kind logic --brief -` | Implement a change from stdin, run its checks and obtain independent review when required. Its receipt summarizes the changed files. From a guarded main checkout, it creates the task's linked worktree. |
| `orquesta review --brief -` | Run the change's checks, then obtain review evidence for it, using the original brief from stdin. Stops if a check fails. |
| `orquesta verify --base <sha>` | Execute the relevant checks and validate the review for that content. |
| `orquesta metrics report --json` | Export attempts, elapsed time, token usage, quota observations and outcomes. |
| `orquesta benchmark <pairs.json>` | Compare direct and routed runs on the same tasks. |

| Role | Claude Code | Codex |
|---|---|---|
| Director and independent reviewer | Opus | Astra |
| Implementation | Sonnet | Sol |
| Investigation | Haiku | Luna for text, Terra with `--visual` |

`orquesta task <name>` starts the Claude director. From the Codex package,
`orquesta start` starts the Astra director in the current directory. In an
existing session, select the director model in the host. The Claude adapter
uses native family aliases and the Codex adapter selects the highest version
in each family from the CLI catalog. Managed stages use low effort for brief
reads and mechanical edits, medium for logic implementation, and high for
critical implementation and independent review.

The interactive skill delegates when its stage needs a different model. To
override the managed models for a task, use `--model` or the corresponding
`orquesta.claudeModel` or `orquesta.codexModel` Git config key.
Use `--profile time` or `--profile tokens` to change the priority. In balanced
routing, the default time margin is 10%. Available capacity comes from recent
native measurements. A fresh observation leaves up to two slots per configured
account profile. The windows in a fresh sample are the account's current limits, so an account that reports only its 7-day window also gets two slots. Unknown quota limits it to one. At 95% the plugin pauses worker launches. When no slot is free, the error names the task and worktree holding each slot and the latest time its lease ends.

Claude reviews a logic change in compact mode when its checks pass: one
request without tools carries the requirements, the check results, the patch
and the guidance Claude Code does not load by itself, which is `AGENTS.md` at
the root and the guidance files of the changed directories. A binary file,
symlink or submodule, or a patch or guidance over 16 KB leads to a full review, which reads files itself. Failed or pending required checks stop review. If the compact reviewer asks for more context, a full review starts within the remaining budget. Critical changes and ordinary Codex reviews use
the full review, and `--variant full` requests it. `run`, `review` and
`verify` reuse a check that passed in the last hour for the same base,
content and policy, and a retry receives the end of each failed check's output.

To reuse existing commands and apply the same evidence in CI:

```json
{
  "version": 1,
  "checks": [
    {"id": "unit", "paths": ["src/**", "test/**"], "command": ["npm", "test"], "timeout": 120}
  ],
  "critical_paths": ["src/billing/**"],
  "mechanical_paths": [],
  "performance_paths": ["src/billing/pricing.ts"],
  "benchmarks": [
    {"id": "pricing", "paths": ["src/billing/pricing.ts"],
     "command": ["node", "test/benchmark-pricing.mjs"], "max_ratio": 1.05}
  ]
}
```

Mechanical areas can be designated by the project's trusted policy. A benchmark
must print a single positive measurement where smaller is better. Orquesta
runs it in a detached base worktree and the current worktree. Install any
benchmark dependencies through the repo's normal scripts for both revisions.
For an existing repository, the base's policy supplies the checks and routing
rules. Review policy changes before adopting them on the default branch.

Generate a receipt with `orquesta review --base <sha> --output <receipt> --brief -`.
If `run --json` already accepted the change, export its existing receipt with
`jq -e '.verification.review' run.json > "$RECEIPT"`. Keep both files outside the checkout.
Use the same base and a clean committed checkout for
`orquesta verify --ci --base <sha> --review-receipt <receipt> --json`, which
ignores the local policy and the checks cache. Supply the
receipt from a trusted review job or artifact outside the checkout and run the
same provider's executable in CI. Evidence matches the base revision and the
changed content. Running the command through a required CI job enforces its
result at merge time. For local monitoring, `orquesta wait-ci --require <check>`
expects the named check to pass.

## Faster feedback while working on a change

- `run --fast-feedback --retries 1 --brief -` can return a focused test failure to the implementer before running a full suite. Set `"fast_feedback": "vitest"`, `"pytest"` or `"unittest"` on the corresponding check in the base policy. Unrecognized commands fall back to the project's check. The full required checks must pass before review. The [paired retry measurements](benchmark/fast-feedback.md) include the cost of the successful retry.
- The TypeScript measurements used `npm test` with a plain `vitest run` script. With npm 7 or later, Orquesta runs matching `.test` and `.spec` files through that script. It also supports direct `vitest run` and `pnpm exec vitest run` checks. Scripts launched through `pnpm test`, `yarn test` or older npm releases use the full suite to preserve the package manager's lifecycle environment.
- `wait-ci 42 --require unit --diagnose` locates the failed Actions job on the observed commit. When available, it shows the failed step or test and a link to its log.

Symbol references and renames, incremental review, and PR tracking with `follow` and `resume` are [experimental features](docs/experimental.md) that need an opt-in.

## Measuring the new workflow

The JSON field `blocked_reviews` counts review invocations stopped before a model call, grouped by language and cause.
The report includes tokens attributed to native turns and managed attempts.
It labels incomplete usage, estimated API cost, billed cost when available,
and observed changes in account quota windows. Account quota may cover
concurrent sessions. Validated savings come from paired trials, including
failed work, review and rework. See the [benchmark protocol](benchmark/README.md).
The `reviews` section groups review attempts by mode (compact, full, and full
after a compact fallback) with their tokens and reasons.
Each review attempt in `tasks` carries `blocking`, its count of blocking
findings. It is null without a parsed verdict.
The [review check](benchmark/README.md#review-check) measures whether those findings are right on changes with known correctness. In the [rc.10 measurement](benchmark/README.md#claude-310-rc10-measurement), the default and the full review each blocked all 8 seeded defects that the tests missed, with a finding on the file with the bug. Both passed the 5 correct solutions once those carried their regression tests.

The prompt hook opens a task for every prompt. The `workflow` totals count
only tasks with a route; the others go to the `prompts` section as answers,
unrouted changes (the prompt modified a file or committed in the repository),
interrupted prompts or open ones. Quota observations name their account. The
JSON report has `version` 2 since 3.0.0-rc.6.

## Director spend

The director's own conversation is usually the largest cost, because each
request rereads its whole context. `orquesta tokens --sessions` lists director
sessions from saved conversations, most expensive first. Each row has the start
date, account and project, the API-equivalent cost that Claude Code saved for
the session (subagents included), director requests, the median and first
context per request, compactions, and lines added and removed. A session shows
`unknown` cost until it ends and Claude Code saves its total. The text lists
the 10 most expensive sessions, and `--json` lists all of them. With `--all`, a
conversation transferred between accounts appears once.

To lower that cost:

- The first context is the fixed load of every request: system prompt, tools,
  skills and connectors. Turn off the connectors a project does not need with
  `/mcp` in that project.
- Delegate long investigations and multi-file changes before the context
  grows. The context notice in “Automatic behavior” reminds the director.
- `orquesta configure --subagent-model` sets `CLAUDE_CODE_SUBAGENT_MODEL=sonnet` in the
  account's `settings.json` unless a setting or environment variable already
  defines it. Subagents without a model, including Workflow and team agents,
  then use Sonnet instead of the director's model. Agents and calls that choose
  a model, such as `Explore`, keep it. Set the variable to `inherit` to keep the
  director's model.
- `orquesta configure --compact-window N` writes `"autoCompactWindow": N`, at least
  100000, to the account's `settings.json`, and compaction runs at about 92% of N.
  Compactions become more frequent and lose detail. `--compact-window off` removes
  the key, and `--remove` removes it only if configure set it. A window that
  `/autocompact` saved for one model under `modelSettings` takes precedence for
  that model, and configure names those models. `CLAUDE_CODE_AUTO_COMPACT_WINDOW`
  overrides both.

## Team setup

To declare the plugin for everyone in the repo, run these commands once in the repo.

```sh
claude plugin marketplace add fernandox2/orquesta#estable --scope project
claude plugin install orquesta@orquesta --scope project
```

Commit the `.claude/settings.json` written by the two commands. That file does not install the plugin: each person runs the same two commands in the repo, which leave it unchanged, and then `/orquesta:configure` in their account. Each person chooses their levels. To require worktrees for everyone, add `"isolation": "worktree"` to the repo's `.orquesta.json`.

**If the repo already declared the marketplace without `#estable`**, add `"ref": "estable"` to the `orquesta` source in `.claude/settings.json` and commit it. Each person runs `claude plugin marketplace remove orquesta` and then the two commands above.

## Settings

| Setting | Where |
|---|---|
| Automatic cleanup | `git config orquesta.cleanup true` or `false` (global or per repo) |
| Routing | `git config orquesta.route true` or `false` (global or per repo) |
| Worktree guard | `git config orquesta.isolate auto`, `block`, `ask` or `off` (global or per repo), or `"isolation": "worktree"` in `.orquesta.json` |
| Work directly in the main checkout with the guard disabled | `git config orquesta.direct true` in the repo |
| Accounts visible to `orquesta quota`, `orquesta task`, and `orquesta memory` | `ORQUESTA_ACCOUNTS`, paths separated by `:` on macOS and Linux or `;` on Windows |
| `orquesta task` permission mode | `ORQUESTA_PERMISSION_MODE`, such as `plan` or `acceptEdits`. When unset, no mode is passed. |
| `orquesta task` model | `ORQUESTA_MODEL`, defaults to the Claude `opus` alias |
| Number of PRs queried by `orquesta clean`, and per branch by `orquesta tasks` | `ORQUESTA_PR_LIMIT`, 300 by default and 2000 for cleanup with `--remote` |
| Model allowlist | `orquesta.claudeModels` or `orquesta.codexModels` with space-separated model names |
| Experimental commands and options | `git config orquesta.experimental true` (global or per repo), or `ORQUESTA_EXPERIMENTAL=1`. See [Experimental features](docs/experimental.md). |
| Account for `orquesta task` without `--account` | The current one. `git config orquesta.accountPick auto` (global or per repo) picks the one with the most remaining quota. |
| Context notice threshold | `git config orquesta.contextBudget <tokens>` (global or per repo), 150000 by default, `0` turns it off |
| Auto-compaction window | `orquesta configure --compact-window <tokens>` or `off`, per account |
| Model for subagents without one | `CLAUDE_CODE_SUBAGENT_MODEL` in the `env` of the account's `settings.json`: `sonnet` from `orquesta configure --subagent-model`, `inherit` for the director's model |
| Metrics storage | `ORQUESTA_DATA`, with `~/.local/share/orquesta` or `%LOCALAPPDATA%\orquesta` depending on the system |
| Shell startup file on macOS and Linux | `ORQUESTA_SHELL_RC` |


## Update and uninstall

**Updating to 3.1.** Accounts where `orquesta configure` installed the stable copy keep routing and the guard. Other accounts only measure until you turn the levels on. The first session after the update says which level applies. `orquesta task` now uses the current account; pass `--account auto` or set `orquesta.accountPick` for the previous choice. Experimental features need the [opt-in](docs/experimental.md).

On the first Claude session after updating from 2.x, Orquesta reports the
retirement of `orquesta.mode=mixed` and `orquesta.modo=mixto` when configured.
Use `orquesta metrics report --legacy` to read old metrics. Complete or
preserve pending work in old comparison worktrees before removing them.
Your account's previously chosen default model and effort stay in its settings.

Without automatic updates, run `claude plugin update orquesta@orquesta` in the terminal, or update from `/plugin`. The stable copy refreshes at the next session start.

To uninstall, first undo the setup from `orquesta configure`, then remove the plugin.

```
/orquesta:configure --remove
claude plugin uninstall orquesta
```

`--remove` removes the status line and `Explore` if Orquesta owns them, `CLAUDE_CODE_SUBAGENT_MODEL` if Orquesta set it and it is unchanged, the shell startup line (the user PATH entry on Windows), and the `<account>/orquesta/` directory. It preserves `model` and effort in `settings.json` and the Git configuration. To unset automatic cleanup, run `git config --global --unset orquesta.cleanup`.

## Stability

From 3.1.0, Orquesta's public interface is:

- the `orquesta` commands with their options and exit codes;
- JSON output that carries a `version` field;
- the `.orquesta.json` format described by [its schema](schema/orquesta.schema.json);
- the `orquesta.*` Git settings and `ORQUESTA_*` environment variables;
- the plugin's slash commands.

[Experimental commands and options](docs/experimental.md) are outside that interface and can change or go away in any release.

A minor release can add to that interface but does not remove or change what exists. A deprecated feature keeps working, with a notice, for at least one minor release and is removed no earlier than the next major release. A stable release ships at most once every two weeks; security and data-loss fixes can ship sooner. See also the [security policy](SECURITY.md) and [how to contribute](CONTRIBUTING.md).

## Development

Run the repository tests with Python, validate the Claude marketplace, and
build the Codex package locally.

```sh
python3 -m unittest discover -s test -p "test_*.py"
bash test/evals.test.sh
claude plugin validate .
claude plugin validate plugin
python3 scripts/build_codex.py
```

See [maintainer instructions](CLAUDE.md) and the
[historical Claude evals](plugin/evals/README.md).

## Historical measurements from Orquesta 2.x

Two sources, both small. Read them as a first indication, not a benchmark.

**Director evals.** Four small tasks in a sample repo: fix a bug that a test catches, add a function with tests, answer a question that spans several files, and rename a function in three files. Each ran 3 times with and without the plugin, with Opus as the director. Graders check that the work is done.

| | 1.0.0 | 2.0 |
|---|---|---|
| Runs that pass every grader, with the plugin | 11 of 12 | 12 of 12 |
| Runs that pass every grader, without the plugin | 11 of 12 | 12 of 12 |
| Cost with the plugin, compared with without | +31% | +31% |
| Duration with the plugin, compared with without | +54% | +52% |

- Orquesta does not save on tasks this small. The rules, skills, and agents add about 1,500 tokens of context, and the director follows the delegation table: in 2.0 it hands even the three-file rename to Sonnet, which costs more than doing it directly.
- Delegation saves Opus on larger work. In the director case that adds JSDoc to 11 files, 2.0 runs that delegated to Sonnet cost the same in total as runs where the director wrote the comments itself, with 28% less spent on Opus at API prices (10 and 6 runs).
- The savings Orquesta is built for come from normal and hard implementations handed to Sonnet or Codex, and from reading with Haiku. Those tasks are too long and variable for this eval budget, and Codex does not run in evals.
- With 3 runs per case, a difference of one run is noise.

**Language.** The 13 director cases ran 2 times each, and a model judged the language of the final reply. Evals cannot set Claude Code's `language` setting, so the runner adds the same text to the system prompt.

| Prompt | 1.0.0 | 2.0 |
|---|---|---|
| Spanish | 25 of 26 | 26 of 26 |
| Spanish, with `language` set to Spanish | — | 26 of 26 |
| English | 11 of 13 (1 run each) | 25 of 26 |

The last two 2.0 rows ran on the release candidate, before the rules gained two lines about small changes and worktrees. With `language` set to Spanish and a project guide that asks for English, the commit and the code comment were in English and the reply in Spanish in every run, on both versions, with and without the plugin.

**Retired 2.x comparison workflow.** From the maintainer's `orquesta metrics report` for November 7 to December 7, 2026: 12 closed tasks (3 implemented by Codex and 9 by Sonnet) and 6 paired comparisons. Codex won 2 and lost 4, with 0.19 times the tokens Sonnet used on the same brief (tokens of different models, which do not cost the same). A Codex implementation used about 1% of the Codex weekly quota, and a Codex review about 104,000 tokens and less than 0.1%. The director's Claude account peaked at 58% of its weekly quota. This is one person's work, too little to draw conclusions from.

## License

MIT. See [LICENSE](LICENSE).
