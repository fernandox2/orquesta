[Español](README.es.md)

# Orquesta

Orquesta provides two independent plugins for development. **Orquesta for Claude Code**
uses Claude models. **Orquesta for Codex** uses Codex models. Both support local task
routing, worktree isolation, project checks, independent review, and usage measurement.

Each plugin assigns a director, an implementer and a model for investigations.
Logic and critical changes receive independent review from a new session.
Orquesta measures coordination, verification, review, retries and failed attempts.

## Available versions

**Orquesta 3.0.0** is the stable release for Claude Code as of December 13, 2026. It includes the changes from 3.0.0-rc.7. The same tag contains **Orquesta for Codex 0.5.0**, available as a local preview. [Release notes](CHANGELOG.md#300--2026-12-13)

With 3.0 you can run related tests first during a retry, locate the CI job that failed on the PR commit, and check a rename before applying it. You can also resume a PR in another session with `follow` and `resume`, and try reusing evidence between reviews. [Commands and examples](#faster-feedback-while-working-on-a-change)

## Recent measurements

**End-to-end comparison: pending.** From 3.1, a savings claim needs the end-to-end benchmark. It gives the same request to Claude Code with and without the plugin, and each arm's cost adds the director session to every managed run. A release qualifies only on 24 held-out cases in four strata, with no more escaped defects than Claude Code alone, acceptance within 5 points, lower USD cost, and no stratum more than 10% costlier. [Protocol](benchmark/README.md#end-to-end-trials)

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
| Incremental review | Across 120 live reviews of ten PR histories, the pilot detected all six seeded defects on each provider. All 20 second rounds in the pilot required full review. It used 13.0% more total tokens on Claude and 16.3% more on Codex than always reviewing the full PR. It remains opt-in. [Results and follow-up controls](benchmark/review-rounds-results.md) |

## Requirements

- Claude Code 2.1.293 or later, or Codex CLI 0.174 or later for the standalone Codex plugin.
- **macOS and Linux.** `git`, Python 3.8 or later, and a POSIX shell.
- **Windows.** Git for Windows is required. It provides `git` and Git Bash, which runs the hooks and status line. Install Python 3.8 or later, available as `py -3`, `python`, or `python3`. Run `orquesta` from cmd, PowerShell, or Git Bash.
- Optional tools include `gh` for PRs and CI, `lsof` for worktree usage on macOS and Linux, and Docker for labeled resources.

## Installation for Claude Code

Install Orquesta 3.0.0 from the stable Claude Code channel.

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
| Isolate | `git config --global orquesta.isolate block` (or `ask`) | Edits in the main checkout of a repo with a remote are blocked, or need your approval, until the work moves to a worktree. |

Leave out `--global` to set a level for one repo. Accounts set up with `orquesta configure` before 3.1 keep routing and blocking, and their first session after the update says so.

`/orquesta:configure` offers the account changes a plugin cannot make by itself: the status line with quota, the `Explore` agent, the subagent model and terminal commands. It shows a preview and applies only the changes you choose. Open a new terminal if you added the terminal commands.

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

With routing on, make a request in any session. The director classifies it, chooses a route and effort, delegates, and creates the worktree when the request requires file changes.

| Command | What it does |
|---|---|
| `orquesta task <name> ["<request>"] [-a\|--account <account>]` | Terminal. Starts a session in worktree `<name>`. With no `--account`, it uses your account with the most remaining quota. If the worktree already exists, it resumes the conversation. |
| `orquesta handoff <name> [--to <account>] [--dry-run]` | Terminal. Transfers a worktree's conversation to another of your accounts and resumes it with `claude --resume`. With no `--to`, it chooses the account with the most remaining quota, excluding the source. See “Handoff between accounts.” |
| `orquesta tasks [--all] [--json]` | Terminal. Lists the repo's linked worktrees with branch, uncommitted changes, commits ahead of `origin/<default branch>`, PR status (open, draft, merged, or closed), PR CI (green, red, or pending), and whether a process is inside (`in use`). Asks `gh` for each worktree's branch in parallel. With `--all`, it also lists the repositories where Orquesta recorded tasks, adds a REPO column and works from any directory. With `--json`, it prints the same data as JSON, including each entry's repository. |
| `orquesta wait-ci <pr> [--sha <sha>] [--interval <s>] [--max-minutes <m>]` | Terminal. Waits for PR CI and exits with 0 for green, 1 for failures, 2 for timeout, or 3 when `gh` is missing or cannot read the PR three times in a row, with `gh`'s message. Used by `orquesta:task` to wait for CI. |
| `orquesta tokens [--since 7d\|YYYY-MM-DD] [--project <text>] [--all] [--sessions] [--json]` | Terminal. Shows token usage by model from saved conversations, with separate counts for the director and subagents. With `--sessions`, it lists director sessions by cost. See “Director spend.” |
| `orquesta memory status`, `orquesta memory merge <source-account> <central-account> [--dry-run]`, `orquesta memory link` | Terminal. Shares a single memory per project across accounts. See “Shared memory across accounts.” |
| `orquesta quota` | Terminal. Shows 5-hour and 7-day usage for each Claude account (`*` marks the current account and the data comes from the status line). |
| `orquesta formats` | Terminal. Checks the Claude Code transcript and quota formats. Exits with 1 on a mismatch. |
| `orquesta metrics report [--since 30d] [--json]` | Terminal. Reports verification outcomes, per-task token usage and elapsed time for routed work, and counts the other prompts apart. See “Measuring the new workflow.” |
| `orquesta clean [--dry-run] [--remote]` | Terminal. Runs cleanup manually. With `--remote`, also deletes branches on origin with merged PRs. |
| `/orquesta:task <request>` | In a session, runs the full procedure for a change. The director invokes it automatically. |
| `/orquesta:deep` | Raises reasoning effort to maximum for the rest of the turn. The director invokes it for difficult work. |
| `/orquesta:prepare` | Prepares the current project for the workflow. |
| `/orquesta:configure` | Offers the status line, `Explore`, the subagent model, terminal commands and the adoption levels, and applies the ones you choose. |

## Automatic behavior

- **Rules.** With routing on, a hook delivers the director's rules on session start, `/clear`, and compaction. They cover classification, delegation, effort, and quota. Project guidance and memory take precedence.
- **Guard.** With `orquesta.isolate block`, blocks edits in the main checkout of a repo with a remote, and the director moves to a worktree. With `ask`, Claude Code asks you before each of those edits. Under `block` and `ask`, `orquesta run` needs a worktree, because a managed run cannot answer that prompt. `"isolation": "worktree"` in a repo's `.orquesta.json` means `block` for anyone who has not set `orquesta.isolate`. For a repo where you work directly, use `git config orquesta.direct true`.
- **Stable copy.** On session start, the hook refreshes the stable copy in `<account>/orquesta/` if installed by `orquesta configure`. It includes the launchers, commands, rules, and implementer. The account's `Explore` also refreshes as long as you have left it unmodified.
- **Status line.** Shows the model, effort, worktree, branch, context usage, 5-hour and 7-day usage with reset times, and PR. It saves usage to `<account>/orquesta-cuota.json` for `orquesta quota` and `orquesta task`, and appends to the metrics history every 10 minutes if usage changed.
- **Context notice.** With routing on, when a prompt arrives and the conversation's last request carried at least `orquesta.contextBudget` tokens of context (150,000 by default), the director is reminded to delegate broad reading and multi-file implementation, and to suggest `/clear` or a new task only when the prompt starts unrelated work. Set the key with `git config`, globally or per repo. `0` turns the notice off.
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

`orquesta handoff <name> [--to <account>]` transfers the conversation to another of your accounts.

1. It finds worktree `<name>` in the repo's `.claude/worktrees/`.
2. It uses the account with the most recent conversation for that worktree as the source. The destination is the account specified by `--to`. With no `--to`, `orquesta quota --pick` chooses the account with the most remaining quota, skipping the source and any signed-out accounts.
3. It copies the conversation, its subagent directory, and tool results to the destination. It preserves destination files newer than the source and leaves the source intact.
4. It opens `claude --resume <id>` in the worktree with the destination account and the same model and permission mode as `orquesta task` (`ORQUESTA_MODEL` and `ORQUESTA_PERMISSION_MODE`).

If a process is still in the worktree, the command advises closing the previous session and proceeds. With `--dry-run`, it shows the files it would copy and the session it would resume.

## Shared memory across accounts

Each account saves its own project memory, so sessions in different accounts cannot see what others learn. `orquesta memory` shares one memory per project across accounts using links.

- `orquesta memory status` shows how each account's memory relates to the central memory.
- `orquesta memory merge <source-account> <central-account> [--dry-run] [--project <text>]` merges the source account's memory into the central memory and creates links. It first backs up what it replaces to `<account>/orquesta/respaldo-memoria/`. `<account>/orquesta/memoria-central` records which memory is central. With `--dry-run`, it previews the changes.
- `orquesta memory link` links projects that are not yet connected to the central memory.

After merging, each new session runs `orquesta memory link --quiet` in the background if `<account>/orquesta/memoria-central` exists. This links new projects at session start only, excluding `/clear` and compaction.

## Routing and verification

Prepare a repository once with `orquesta prepare`. It detects checks for Go, Rust, Gradle, Maven, Python, `package.json` scripts, .NET, Deno, Ruby, PHP and Make, and links [the policy schema](schema/orquesta.schema.json) so editors validate the file. Review `.orquesta.json`
against your project's CI and commit it. When the repository should not
receive that file, `orquesta prepare --local` writes the policy to its Git
directory instead, where every worktree shares it. Orquesta reads the base
commit's policy, then the working tree's, then the local one, and
`route --explain` and `verify` name the one they used. Each check declares its
command as an argument array and scopes it to file patterns. Changes to source files need a
matching check. Critical paths and changed behavior require independent review.
Use `performance_paths` and `benchmarks` to measure performance-sensitive
changes with the same command on the base and the proposed tree.

| Command | Use |
|---|---|
| `orquesta route --kind mechanical --explain` | Inspect the route, effort, quota and sample size. Use `--json` for automation. |
| `orquesta run --kind logic --brief -` | Implement a change from stdin, run its checks and obtain independent review. Run it inside the task's linked worktree. |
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
account profile. Unknown quota limits it to one. At 95% the plugin pauses worker launches.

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
- `impact src/price.ts:8:12` lists references to the symbol at the one-based position. `rename src/price.ts:8:12 --to unitPrice` previews a patch. TypeScript uses the project's compiler and tsconfig. Python uses Rope from the project's `.venv` or the launcher's Python environment.
- Add `--check` to run the project's applicable checks against the proposed rename in a disposable local Git checkout. This optional preview leaves your source files and index in place. Use `--apply` in the task worktree to run the checks and write the patch if they pass and the inputs are still current. You can go straight from the ordinary preview to `--apply`. Running both `--check` and `--apply` runs the checks twice. A failing check or a project that Orquesta cannot reproduce leaves the proposed edits in preview.
- The result identifies the checks that ran. A test of the public API can catch a broken consumer. A policy that runs only `git diff --check` provides whitespace evidence. In eight local Python and TypeScript scenarios, verification blocked all four renames that broke the configured test and applied the four that preserved it. A recognized test runner must report a passing test. When the project has no committed policy, local rules supplement the detected checks. Performance budgets compare the candidate with the trusted Git base. [Scenarios, commands and limits](benchmark/rename.md)
- Python's automatic rename supports ordinary module-level functions with verifiable static callers, including the module initialization and helper bodies needed for analysis. TypeScript supports module constants with primitive literal values and synchronous functions that return a literal or use verified numeric inputs. For example, `price(n) { return n * 2 + 1 }` can be renamed when its visible callers use values such as `price(5)`. A static caller can combine that numeric result with a literal. Exponentiation requires an ES2016 target or later, and BigInt arithmetic requires ES2020 or later. An unknown numeric input, a dynamic lookup or a consumer that can observe an edited function's source requires manual review. Other preview-only cases include Python classes and parameters, TypeScript properties and JSX components. When `markdown-it-py` is available, Orquesta uses CommonMark to find executable examples in documentation. Otherwise it scans potential code blocks conservatively.
- Verification copies Git-visible working files, staged state and supported local dependencies. It invokes no model. Project checks run as your user in a temporary directory and can access resources your account permits. Use checks you trust. If relevant files, dependencies or Git state change during verification, rerun the command on the new inputs. After applying, Orquesta prints a recovery directory under the shared Git directory. Its manifest maps edited paths to their displaced originals. Keep it until editors have finished saving, then remove it to reclaim disk space.
- To try evidence reuse, use `review --incremental` or `run --incremental-review` and keep the same worktree, PR base and brief so Orquesta can check earlier claims against the new revision. The pilot narrows a review only when it can verify the earlier revision, its references and the specific test execution. The required check always runs with its configured command on a fresh check or a witness replay. After an eligible Python check passes, the pilot runs it once more to observe the specific unittest method and the source function it calls. A direct Node test uses the original run. A cached witness gets the project check’s configured timeout. When the total budget cannot fit an optional observation, the reviewer receives the full change. If Orquesta times out during a replay, it retains the original cached pass. A failure or signal from the required command invalidates that pass. For Python, a nested package consumer needs a verifiable explicit relative import. Contract or caller changes reopen the full PR. Use `review --full --base <sha> --brief -` to request a fresh review of the whole change. Compare full-PR review, latest-diff review and reusable evidence with the [Python and TypeScript benchmark](benchmark/review-rounds.md). In the [120 live review invocations](benchmark/review-rounds-results.md), every second round required full review. The pilot remains opt-in.
- `follow 42 --until approval --require unit` starts a local background watcher. `resume 42` shows the current head, changes since the last visit and the next action from either provider. `--once` takes a single observation. `resume 42 --stop` stops the watcher. If GitHub confirms the PR identity but restricts details, `resume` reports its current SHA and state, marks checks and reviews as unavailable, and labels the previous result with its SHA and time. If the PR identity cannot be refreshed, it returns the last observation with its time and exits with code 3. The offline replay returned the expected decision and SHA for all ten synthetic histories. The three-developer study still awaits human timing and accuracy measurements. [Follow protocol](benchmark/follow.md)

## Measuring the new workflow

The JSON field `blocked_reviews` counts review invocations stopped before a model call, grouped by language and cause.
The report includes tokens attributed to native turns and managed attempts.
It labels incomplete usage, estimated API cost, billed cost when available,
and observed changes in account quota windows. Account quota may cover
concurrent sessions. Validated savings come from paired trials, including
failed work, review and rework. See the [benchmark protocol](benchmark/README.md).
The `reviews` section groups review attempts by mode (compact, full, and full
after a compact fallback) with their tokens and reasons.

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
| Worktree guard | `git config orquesta.isolate block`, `ask` or `off` (global or per repo), or `"isolation": "worktree"` in `.orquesta.json` |
| Work directly in the main checkout with the guard disabled | `git config orquesta.direct true` in the repo |
| Accounts visible to `orquesta quota`, `orquesta task`, and `orquesta memory` | `ORQUESTA_ACCOUNTS`, paths separated by `:` on macOS and Linux or `;` on Windows |
| `orquesta task` permission mode | `ORQUESTA_PERMISSION_MODE`, such as `plan` or `acceptEdits`. When unset, no mode is passed. |
| `orquesta task` model | `ORQUESTA_MODEL`, defaults to the Claude `opus` alias |
| Number of PRs queried by `orquesta clean`, and per branch by `orquesta tasks` | `ORQUESTA_PR_LIMIT`, 300 by default and 2000 for cleanup with `--remote` |
| Model allowlist | `orquesta.claudeModels` or `orquesta.codexModels` with space-separated model names |
| Context notice threshold | `git config orquesta.contextBudget <tokens>` (global or per repo), 150000 by default, `0` turns it off |
| Model for subagents without one | `CLAUDE_CODE_SUBAGENT_MODEL` in the `env` of the account's `settings.json`: `sonnet` from `orquesta configure --subagent-model`, `inherit` for the director's model |
| Metrics storage | `ORQUESTA_DATA`, with `~/.local/share/orquesta` or `%LOCALAPPDATA%\orquesta` depending on the system |
| Shell startup file on macOS and Linux | `ORQUESTA_SHELL_RC` |


## Update and uninstall

**Updating to 3.1.** Accounts where `orquesta configure` installed the stable copy keep routing and the guard. Other accounts only measure until you turn the levels on. The first session after the update says which level applies.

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
