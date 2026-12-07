[Español](README.es.md)

# Orquesta

A workflow for Claude Code, packaged as a plugin.

- **Opus directs.** The main session classifies requests, plans, and reviews.
- **Haiku reads.** The `Explore` agent locates and explains code without changing it.
- **Sonnet implements.** The `orquesta:implementer` agent executes the approved plan and reports back.
- **Codex is optional.** In mixed mode, Codex can implement in place of Sonnet based on available quota. Orquesta measures savings and quality for both implementers.
- **One worktree per change.** Each change starts in its own worktree and ends in a PR, with no edits in the main checkout.
- **Optional cleanup.** Remove merged work manually or automatically.

## Why

The cost of a session depends on who does each job and how much reasoning they use. Orquesta assigns roles and records the assignments.

| Work | Agent | Model | Effort |
|---|---|---|---|
| Direct, plan, review | main session | Opus | high |
| Locate, list, search | `Explore` | Haiku | low |
| Understand an area or a flow | `Explore` | Haiku | medium |
| Nuanced analysis of complex logic, concurrency, or contracts | `Explore` | Sonnet | high |
| Mechanical change such as renames, boilerplate, or test adjustments | `orquesta:implementer` | Sonnet | medium |
| Normal implementation | `orquesta:implementer` | Sonnet | high |
| Hard implementation | `orquesta:implementer` | Sonnet | max |

Orquesta controls costs in the following ways.

- Opus directs while less expensive models read and write.
- Effort rises only where needed. The `orquesta:deep` skill raises reasoning effort to maximum only for complex or risky work.
- Before launching agents in parallel, the director checks quota with `orquesta quota`. At 85% or more of 5-hour usage, it stops launching new agents. At 80% or more of 7-day usage, it reduces parallelism and uses the cheapest adequate row.
- In mixed mode, the director follows Orquesta's implementation recommendation. See “Mixed mode with Codex.”

## Measured savings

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

**Mixed mode in real use.** From the maintainer's `orquesta metrics report` for November 7 to December 7, 2026: 12 closed tasks (3 implemented by Codex and 9 by Sonnet) and 6 paired comparisons. Codex won 2 and lost 4, with 0.19 times the tokens Sonnet used on the same brief (tokens of different models, which do not cost the same). A Codex implementation used about 1% of the Codex weekly quota, and a Codex review about 104,000 tokens and less than 0.1%. The director's Claude account peaked at 58% of its weekly quota. This is one person's work, too little to draw conclusions from.

## Requirements

- Claude Code 2.1.292 or later.
- **macOS and Linux.** `git`, Python 3.8 or later, and a POSIX shell.
- **Windows.** Git for Windows is required. It provides `git` and Git Bash, which runs the hooks and status line. Install Python 3.8 or later, available as `py -3`, `python`, or `python3`. Run `orquesta` from cmd, PowerShell, or Git Bash.
- Optional tools include `gh` (detect squash-merged PRs, show PRs and CI in `orquesta tasks`, wait with `orquesta wait-ci`, and record the first CI result with `orquesta metrics close`), `lsof` on macOS and Linux (detect worktrees in use before cleaning or listing them), `docker` (clean up labeled containers and volumes), and `codex` (signed-in Codex CLI 0.174 or later for mixed mode).

## Installation

```sh
claude plugin install orquesta --marketplace fernandox2/orquesta#estable
```

Or run these commands in a session.

```
/plugin marketplace add fernandox2/orquesta#estable
/plugin install orquesta@orquesta
```

Then run `/orquesta:configure`. It previews the changes, asks for confirmation, and applies them. A plugin cannot set the status line or model, replace the built-in `Explore`, or add terminal commands. `orquesta configure` handles those steps while preserving your existing setup. Open a new terminal when it finishes.

**Releases.** The plugin declares a `version`, and the `estable` branch advances only to published releases. Updates arrive only when a version is released. To receive them automatically, turn on auto-update: `/plugin`, Marketplaces tab, `orquesta`. See [the changelog](CHANGELOG.md).

**Installations before 1.0.0.** Your marketplace follows main until you switch it to `estable`. In each account, run `claude plugin marketplace remove orquesta` and then the installation command above. Removing the marketplace uninstalls the plugin and preserves the setup from `orquesta configure` and your memory.

## Several accounts

Orquesta works with multiple Claude Code and Codex accounts of your own. Sign in to each account through its service's official flow.

Orquesta does not read, copy, or store credentials or session tokens. It only checks whether a Codex sign-in exists. When transferring a session, it copies conversations or session logs between your accounts.

Each account is subject to its own terms and limits. [Anthropic Usage Policy](https://www.anthropic.com/legal/aup), [Anthropic Consumer Terms](https://www.anthropic.com/legal/consumer-terms), [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [OpenAI Terms of Use](https://openai.com/policies/terms-of-use/).

Install the plugin and run `/orquesta:configure` separately for each Claude Code account (each `CLAUDE_CONFIG_DIR`). Orquesta finds `~/.claude` (`default`) and `~/.claude-<label>` directories, or uses the paths in `ORQUESTA_ACCOUNTS`, separated by `:` on macOS and Linux or `;` on Windows. For Codex, see “Mixed mode with Codex.”

## Language

Set `language` from `/config` in Claude Code or add `"language": "spanish"` to `settings.json`. The setting controls the language of replies. Commits, PRs, code comments, and docs follow project guidance.

## Usage

Make a request in any session. The director classifies it, chooses a mode and effort, delegates, and creates the worktree when the request requires file changes.

| Command | What it does |
|---|---|
| `orquesta task <name> ["<request>"] [-a\|--account <account>]` | Terminal. Starts a session in worktree `<name>`. With no `--account`, it uses your account with the most remaining quota. If the worktree already exists, it resumes the conversation. |
| `orquesta handoff <name> [--to <account>] [--dry-run]` | Terminal. Transfers a worktree's conversation to another of your accounts and resumes it with `claude --resume`. With no `--to`, it chooses the account with the most remaining quota, excluding the source. See “Handoff between accounts.” |
| `orquesta tasks [--json]` | Terminal. Lists the repo's linked worktrees with branch, uncommitted changes, commits ahead of `origin/<default branch>`, PR status (open, draft, merged, or closed), PR CI (green, red, or pending), and whether a process is inside (`in use`). Uses one `gh` call for all PRs. With `--json`, it prints the same data as JSON. |
| `orquesta wait-ci <pr> [--sha <sha>] [--interval <s>] [--max-minutes <m>]` | Terminal. Waits for PR CI and exits with 0 for green, 1 for failures, or 2 for timeout. Used by `orquesta:task` to wait for CI. |
| `orquesta tokens [--since 7d\|YYYY-MM-DD] [--project <text>] [--all] [--json]` | Terminal. Shows token usage by model from saved conversations, with separate counts for the director and subagents. |
| `orquesta memory status`, `orquesta memory merge <source-account> <central-account> [--dry-run]`, `orquesta memory link` | Terminal. Shares a single memory per project across accounts. See “Shared memory across accounts.” |
| `orquesta quota` | Terminal. Shows 5-hour and 7-day usage for each Claude account (`*` marks the current account and the data comes from the status line) and quota for each Codex account. |
| `orquesta formats` | Terminal. Checks whether Claude Code and Codex internal formats still match what Orquesta expects. Exits with 1 on a mismatch. See “Mixed mode with Codex.” |
| `orquesta metrics report [--since 30d] [--json]` | Terminal. Reports measured savings and quality by implementer (Sonnet or Codex). See “Mixed mode with Codex.” |
| `orquesta clean [--dry-run] [--remote]` | Terminal. Runs cleanup manually. With `--remote`, also deletes branches on origin with merged PRs. |
| `/orquesta:task <request>` | In a session, runs the full procedure for a change. The director invokes it automatically. |
| `/orquesta:deep` | Raises reasoning effort to maximum for the rest of the turn. The director invokes it for difficult work. |
| `/orquesta:prepare` | Prepares the current project for the workflow. |
| `/orquesta:configure` | Sets up the current account. |

## Automatic behavior

- **Rules.** A hook delivers the director's rules on session start, `/clear`, and compaction. They cover classification, delegation, effort, and quota. Project guidance and memory take precedence.
- **Guard.** Blocks edits in the main checkout of a repo with a remote, and the director moves to a worktree. For a repo where you work directly, use `git config orquesta.direct true`.
- **Stable copy.** On session start, the hook refreshes the stable copy in `<account>/orquesta/` if installed by `orquesta configure`. It includes the launchers, commands, rules, and implementer. The account's `Explore` also refreshes as long as you have left it unmodified.
- **Status line.** Shows the model, effort, worktree, branch, context usage, 5-hour and 7-day usage with reset times, and PR. In mixed mode it also shows Codex quota. It saves usage to `<account>/orquesta-cuota.json` for `orquesta quota` and `orquesta task`, and appends to the metrics history every 10 minutes if usage changed.
- **Shared memory.** If the account has `<account>/orquesta/memoria-central` (created by `orquesta memory merge`), new projects are linked to central memory in the background on session start.
- **Optional cleanup.** Off by default. Enable it with `git config --global orquesta.cleanup true` (or `/orquesta:configure --auto-cleanup`) and disable it for a repo with `git config orquesta.cleanup false`. Repo configuration takes precedence. When enabled, cleanup runs in the background on session start, at most once every 10 minutes per repo. `orquesta clean` runs on demand every time.

### What cleanup removes

- Worktrees with merged branch PRs, their branches, and Docker containers and volumes labeled `orquesta.worktree=<name>`.
- Local branches with no worktree that have a merged PR or are already contained in the default branch.
- Comparison worktrees (`<task>--codex`) whose task is gone and whose `codex.pid` does not belong to a running process, even if the worktree has pending changes.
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

## Mixed mode with Codex

With `git config --global orquesta.mode mixed`, Codex can implement in place of Sonnet. Opus still directs, reviews, and integrates, and Haiku still reads. A trivial Codex query already costs about 26,000 tokens and several seconds of startup. The default mode is `claude`, and nothing changes.

**Recommendation.** Before delegating implementation, the director runs `orquesta quota --recommend <class>` with `mechanical`, `normal`, or `hard`.

- `codex` if a Codex account has more quota available than the reserve (`orquesta.codexReserve`, 20% by default) set aside for your direct use of Codex. Orquesta selects the account with the most remaining quota, breaking ties by earliest reset. An expired window counts as available.
- `compare` in place of `codex` while `orquesta.compare` is greater than 0. See “Paired comparison” below.
- `claude` if Codex is unavailable, no account is signed in, or all accounts are below the reserve.

| Delegation row | Sonnet | Codex |
|---|---|---|
| Mechanical change | medium | medium |
| Normal implementation | high | high |
| Hard implementation | max | xhigh |

The model comes from `orquesta.codexModel` or, if unset, the account's `config.toml`.

**Codex accounts.** Orquesta finds `~/.codex` and each signed-in `~/.codex-<label>`, or uses the paths in `ORQUESTA_CODEX_ACCOUNTS` (or `orquesta.codexAccounts`), separated by `:` on macOS and Linux or by `;` on Windows. To add one, run `CODEX_HOME=~/.codex-2 codex login`.

**`orquesta codex`.** Runs `codex exec` in the task worktree in the background.

- It receives the implementer rules and the brief from stdin (`--brief -`) or a file.
- It uses `--ignore-user-config` to omit user MCP servers and Codex settings. Orquesta sets the model and effort.
- It runs in an isolated environment that can write only inside the worktree, has network access, and requires no approvals.
- It has a 40-minute limit (`--max-minutes`).

The director handles commits and pushes. The isolated environment prevents writes to `.git` and paths outside the worktree, so the director installs dependencies before launch or uses `--setup "<command>"`. For corrections, resume the same session with `--continue "<what to fix>"`.

**Implementation routing.** If Claude usage reaches 85% in 5 hours or 80% in 7 days, the recommendation may choose Codex below the reserve if enough quota is available. The director follows the recommendation. A Codex run that exits with 3 ends with `Continue with: orquesta:implementer model=sonnet effort=<effort>` (medium, high, or max).

If Sonnet stops at a usage limit, the director continues with Codex: the same brief plus the work already in the worktree.

At 95% of 5 h or 7 d on the director's account, the director tells you the usage, when it resets, and your options: wait for the reset, or `orquesta handoff <name>` to continue the conversation in another of your own Claude accounts. In mixed mode, it first delegates the rest of the plan to Codex.

**Codex session logs.** When a session transfers between your Codex accounts, `orquesta codex` copies the log and attempts to resume with the same model and effort. If resume fails, it starts a new session on the work already in the worktree.

**Internal formats.** Orquesta reads Claude Code and Codex formats outside a stable API. Each source (status line input, saved conversations, and Codex session logs) is read as *data*, *no data* (files are absent or the source reports no data, shown as usual), or *unknown format* (files exist but expected keys are missing). Unknown formats never count as zero usage or available quota. The status line shows `?`, `orquesta quota`, `orquesta codex`, `orquesta tokens`, and `orquesta metrics` report the missing key, and the recommendation excludes affected Codex accounts. Run `orquesta formats` after updating Claude Code or Codex or when you see a `?`. It checks the installed versions without writing anything and exits with 1 on a mismatch.

**Metrics.** Metrics stay on the machine at `~/.local/share/orquesta/` on macOS and Linux, `%LOCALAPPDATA%\orquesta` on Windows, or the path in `ORQUESTA_DATA`.

- `orquesta metrics verify -- <command>` runs verification for any implementer. It returns the command's exit code and records whether it passed on the first attempt.
- `orquesta metrics close …` records a delegated task's class, implementer, correction rounds, and review findings. It gets the first CI result from `gh`.
- `orquesta metrics report [--since 30d] [--json]` reports the following.
  - **Savings.** Claude tokens per task (director and implementer, from conversations across accounts), Codex tokens and quota per task, Sonnet tokens avoided, and peak weekly quota usage for each Claude account.
  - **Quality by implementer and class.** First-attempt verification, correction rounds, findings, and first-attempt CI.
  - The sample size for each figure, with a warning when it is too small to draw conclusions.

**Paired comparison.** With `git config --global orquesta.compare 6`, Sonnet and Codex run the next 6 implementations in parallel with the same brief. Codex works in `<worktree>--codex`. The director verifies both with the same commands, reviews both diffs, and keeps the better implementation. `orquesta codex --adopt` brings in the Codex changes and backs up Sonnet's. Closing records the winner, removes the Codex worktree, and decrements the comparison count. The report compares verification, findings, tokens, and minutes for each pair.

## Reviewing the implementer's work

In the Verify step of `orquesta:task`, the director reviews the implementation before accepting it.

1. **Review the diff against fixed criteria.**
   - Meets the brief and stays within scope.
   - Handles edge cases and errors correctly.
   - Tests the requested behavior.
   - Keeps the implementation simple.
   - Follows project rules.

   Classify each finding as blocking or minor.
2. **Ask for a second opinion** from a different model without sharing the director's conclusions. Do this for tasks beyond small. A second opinion is mandatory for complex or risky work.
   - If Sonnet implemented, `orquesta codex --review --brief -` runs read-only `codex exec review` against Sonnet's original brief and the same criteria. The review request includes the full diff and list of changed files, with instructions to read only those files and group reads in a few commands. If the diff exceeds 150 KB or `git` fails, Codex finds the changes itself as before.
   - If Codex implemented or cannot review (no quota, no account, or timeout), `Explore` reviews with Sonnet at `high`.
3. **Verify each finding** against the code. Return blockers to the same implementer and verify again, up to 3 rounds.

Metrics count correction rounds, the director's findings, and new findings from the second opinion (`--reviewer-findings`). In a test with a seeded bug (`restar` added instead of subtracting and the existing test passed), `--review` flagged the bug as blocking and pointed out the weak test. Including the diff in the brief cut input tokens from 115k to 31k for the seeded bug on a copy of this repo and from 2.2M to 1.5M on average for a 690-line diff, with the same findings. On the feature's own PR, the second opinion identified three blockers in the director's instructions that the director had missed.

## Prepare a project

`/orquesta:prepare` uses your answers and follows `orquesta:task`, including a worktree and PR.

1. Creates or completes `.worktreeinclude` with the ignored files each worktree needs, such as development `**/.env` files. It excludes production credentials and backups.
2. Adds `.claude/worktrees/` to `.gitignore` and any existing deployment exclusions (`.gcloudignore`, `.dockerignore`, etc.), with a warning if the edit triggers a deployment.
3. Adds an “Orquesta” section to the project's `CLAUDE.md` covering tests, wrappers for heavy commands, whether to ask before committing, and the CI wait script if one exists.

## Team setup

To declare the plugin for everyone in the repo, run these commands once in the repo.

```sh
claude plugin marketplace add fernandox2/orquesta#estable --scope project
claude plugin install orquesta@orquesta --scope project
```

Commit the `.claude/settings.json` written by the two commands. That file does not install the plugin: each person runs the same two commands in the repo, which leave it unchanged, and then `/orquesta:configure` in their account.

**If the repo already declared the marketplace without `#estable`**, add `"ref": "estable"` to the `orquesta` source in `.claude/settings.json` and commit it. Each person runs `claude plugin marketplace remove orquesta` and then the two commands above.

## Settings

| Setting | Where |
|---|---|
| Automatic cleanup | `git config orquesta.cleanup true` or `false` (global or per repo) |
| Work directly in the main checkout with the guard disabled | `git config orquesta.direct true` in the repo |
| Accounts visible to `orquesta quota`, `orquesta task`, and `orquesta memory` | `ORQUESTA_ACCOUNTS`, paths separated by `:` on macOS and Linux or `;` on Windows |
| `orquesta task` permission mode | `ORQUESTA_PERMISSION_MODE`, such as `plan` or `acceptEdits`. When unset, no mode is passed. |
| `orquesta task` model | `ORQUESTA_MODEL`, `opus` by default |
| Number of PRs queried by `orquesta clean` and `orquesta tasks` | `ORQUESTA_PR_LIMIT`, 300 by default and 2000 for cleanup with `--remote` |
| Mixed mode with Codex | `git config --global orquesta.mode mixed`, `claude` by default |
| Codex quota reserved for your direct use | `orquesta.codexReserve`, 20 by default |
| Codex model | `orquesta.codexModel` or the account's `config.toml` |
| Codex accounts | `ORQUESTA_CODEX_ACCOUNTS` or `orquesta.codexAccounts`, paths separated by `:` on macOS and Linux or `;` on Windows |
| Pending paired comparisons | `orquesta.compare`, 0 by default |
| Metrics storage | `ORQUESTA_DATA`, with `~/.local/share/orquesta` or `%LOCALAPPDATA%\orquesta` depending on the system |
| Shell startup file on macOS and Linux | `ORQUESTA_SHELL_RC` |

## Update and uninstall

Without automatic updates, run `claude plugin update orquesta@orquesta` in the terminal, or update from `/plugin`. The stable copy refreshes at the next session start.

To uninstall, first undo the setup from `orquesta configure`, then remove the plugin.

```
/orquesta:configure --remove
claude plugin uninstall orquesta
```

`--remove` removes the status line and `Explore` if Orquesta owns them, the shell startup line (the user PATH entry on Windows), and the `<account>/orquesta/` directory. It preserves `model` and effort in `settings.json` and the Git configuration. To unset automatic cleanup, run `git config --global --unset orquesta.cleanup`.

## Known limitations

- Plugins cannot set the status line, default model, or default effort, and their agents cannot replace the built-in `Explore`. `orquesta configure` covers this by editing the account's `settings.json` and copying `Explore` to `<account>/agents/`.
- Claude Code skips `CLAUDE.md` inside a plugin. A SessionStart hook delivers the rules with a 10,000-character limit.
- Claude Code adds the `bin/` launchers to its Bash PATH. For terminal use, `orquesta configure` installs a stable copy in `<account>/orquesta/` and adds it to your shell PATH or user PATH on Windows.
- Plugin agents ignore `permissionMode`, `hooks`, `mcpServers`, and `initialPrompt`.
- Codex's isolated environment can write only inside the worktree, so it cannot write to `.git` or package caches. Install dependencies before launching it.
- Tested on macOS with Claude Code 2.1.337 and Codex CLI 0.174.

## Development

```sh
python3 -m unittest discover -s test -p "test_*.py"
claude plugin validate .
claude plugin validate plugin
claude --plugin-dir ./plugin
```

Tests run in temporary directories with a fake `gh` and test accounts and never touch your accounts or repos. See [the development guide](CLAUDE.md).

### Director evals

`plugin/evals/` measures the director's decisions in thirteen cases using sample repos. It checks request classification, delegation with the correct model and effort, leaving the main checkout untouched, asking for approval for risky changes, requesting a second opinion, checking quota, and omitting AI co-author trailers.

```sh
plugin/evals/correr.sh --runs 2 -j 4 --json /path/base.json
python3 plugin/evals/resumen.py /path/base.json
```

Each case runs with and without the plugin, and the summary shows the difference (`Δ`). A pass with 2 runs costs around USD 12 in quota. Test unsupported behaviors such as `EnterWorktree` and plan mode manually. See [the eval guide](plugin/evals/README.md).

## License

MIT. See [LICENSE](LICENSE).
