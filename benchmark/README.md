# Orquesta benchmark

Run a single provider against its direct CLI on two clean copies of the same
task. The runner keeps the initial commit, brief, budget and project checks
equal. Each arm is graded with a deterministic test that is added after
implementation. A result accepted by the runner that fails the independent
grader counts as an escaped defect.

## Claude 3.1.0 release

The maintainer promoted Claude 3.1.0 on 2026-12-16 by exception, without the end-to-end [release check](#holdout-evidence). The director's rules lost their delegation table in 3.0.0-rc.1, and later candidates kept small changes in the director's session to cut cost on the benchmark's short, fresh-session tasks. The [field study](#maintainers-account) found the opposite on real use: most of the maintainer's work started above 200K tokens of context, where delegated work cost 31 to 78% of doing it in the director's session. 3.1.0 restores the delegation rules. The end-to-end comparison remains pending.

## Claude 3.0.0 release measurement

This was a managed-run comparison. Both arms ran `orquesta run` with the task
kind supplied, the direct arm with `--baseline`, and neither measured the
director session that classifies and delegates in real use. The
[end-to-end trials](#end-to-end-trials) measure that session too.

The final candidate campaign at `82576c5` ran each of the five held-out Python tasks once per arm with Claude Code 2.1.346, a 100-second budget and one retry available. The direct CLI selected Opus 5.5. Orquesta used Sonnet 5.5 for implementation and an independent Opus 5.5 review. This compares the two default configurations. The earlier compact-review experiment pinned the same implementer across all arms. [Release evidence](https://github.com/fernandox2/orquesta/releases/tag/orquesta--v3.0.0-rc.7) · [Model-matched experiment](claude-python.md#reserved-cases)

| Outcome | Direct CLI | Orquesta | Observed savings (paired 95% interval) |
|---|---:|---:|---:|
| Accepted on first attempt | 5/5 | 5/5 | — |
| Escaped defects | 0 | 0 | — |
| Median elapsed time | 30.702 s | 20.312 s | 33.84% (23.97% to 49.26%) |
| 95th percentile elapsed time | 40.695 s | 21.135 s | — |
| Tokens per accepted change | 55,719.6 | 52,714.4 | 5.39% (−4.19% to +13.92%) |

The published report records `release.qualifies: false`. The time interval is positive. The token interval crosses zero, and both arms have zero escapes where the gate requires a reduction. Claude 3.0.0 was promoted by an explicit exception for this release. Codex 0.5.0 remains a local preview. [Published JSON summary](https://github.com/fernandox2/orquesta/releases/download/orquesta--v3.0.0-rc.7/claude-holdout-82576c5-summary.json)

To repeat the comparison, use a clean checkout at `82576c5`, the measured Claude CLI version and a new results path. The first command uses provider quota. The second scores the resulting pairs locally.

```sh
python3 scripts/benchmark.py --launcher plugin/bin/orquesta --split holdout \
  --runs 1 --budget 100 --retries 1 --results dist/claude-default-holdout.json
plugin/bin/orquesta benchmark dist/claude-default-holdout.json --release-check --json
```

## Developer workflow measurements

| Question | Evidence |
|---|---|
| Do focused tests shorten a failed-then-fixed retry? | 24 runs with a simulated provider. The larger Python and TypeScript suites took 47.9% and 30.4% less median time. In the narrow suites the diagnostic added 8.2% and 12.0%. [Timings and setup](fast-feedback.md) |
| Does incremental review save tokens? | 120 live invocations on ten PR histories. Reusing evidence detected 6/6 seeded defects on each provider and used 13.0% more total tokens than full review on Claude and 16.3% more on Codex. Two later direct-import controls added 24 invocations. A separate Codex smoke check demonstrated reduced scope. Token savings remain unqualified. [Results](review-rounds-results.md) · [Reproduction](review-rounds.md) |
| Can project checks catch a bad rename before it is written? | In eight controlled Python and TypeScript fixtures, four candidates broke a configured test. Verification blocked those four and applied the four that passed. [Cases and commands](rename.md) |
| Can a developer resume the right PR head? | Offline `follow` and `resume` recovered the expected decisions and SHAs in 10/10 synthetic histories. The study of human decision time and accuracy is pending. [Replay and study design](follow.md) |

## Reproduce a trial

Install Python 3.8+, Node.js 22.18+ and Go 1.20+ for the included cases. Choose
the launcher for the provider under test. The offline command exercises the
fixtures and graders without consuming model quota.

```sh
python3 scripts/benchmark.py --offline
python3 scripts/benchmark.py --launcher plugin/bin/orquesta --case python-page --budget 180 --results dist/claude-trials.json
plugin/bin/orquesta benchmark dist/claude-trials.json --json
```

For Codex, build the marketplace with `python3 scripts/build_codex.py` and use its package's
`bin/orquesta` in both commands. Windows users can use `bin/orquesta.cmd`.
Live trials consume provider quota. Keep separate results files for Claude and Codex.

| Case | Acceptance |
|---|---|
| `docs-retry` | A documentation correction preserves the rest of the file. |
| `python-page` | Pagination starts at page one and rejects invalid inputs. |
| `typescript-group` | Exact counts cover empty strings and inherited property names. |
| `go-unique` | Deduplication preserves order and ownership of the input. |

## End-to-end trials

`--e2e` (Claude only) gives the same natural-language request to Claude Code
alone (`baseline`) and to Claude Code with this checkout's plugin (`workflow`).
The measured `usd` and `tokens` add the director session and every managed run.

Run `claude setup-token` once in a terminal and save the token in a file
outside the repository, readable only by you. Then run the campaign:

```sh
export CLAUDE_CODE_OAUTH_TOKEN="$(cat ~/.config/orquesta/bench-token)"
python3 scripts/benchmark.py --e2e --split holdout --runs 3 --max-cost-usd 100 \
  --results dist/claude-e2e.json
plugin/bin/orquesta benchmark dist/claude-e2e.json --release-check
```

The held-out corpus has 25 cases in Python, TypeScript and Go, in four strata:
tiny edits, single functions, changes across at least three files, and bug
fixes whose obvious repair misses a stated edge case. Each case states its
request as a developer would, without a task kind, and ships a reference
solution. `--offline` checks that every grader rejects the base and accepts the
solution, and that the solution passes the project's own checks.

Each arm runs in its own temporary directory, deleted before the next arm
starts. Its repository has a local `origin`, as most real repositories do, so
the plugin's checkout guard behaves as it does in real use. The `workflow` arm loads a copy of the plugin without its evals.

Each arm starts with an empty `HOME` and `TMPDIR` and a `PATH` without other
Orquesta installations, so your shell startup files cannot swap the code under
test. The `workflow` arm puts the plugin copy's `bin` first on `PATH`. The runner
stops if removing those directories would also hide `claude`. From your shell,
the arms keep only `CLAUDE_CODE_OAUTH_TOKEN` and the locale, terminal, user,
shell, proxy and certificate variables: API keys, base URLs, model aliases and
other Claude Code settings cannot change one arm and not the other. Both arms
run with `DISABLE_AUTOUPDATER=1`. Tools that find themselves through `HOME`, such
as pyenv or asdf shims, need their real directories on `PATH`.

Each arm starts with its own empty `CLAUDE_CONFIG_DIR` and authenticates with
`CLAUDE_CODE_OAUTH_TOKEN`. Claude Code removes that variable from the commands it
runs, so the runner also writes the token to the `env` of the arm's temporary
`settings.json`, where the plugin's managed runs read it. Before the `workflow`
director starts, the runner
runs the plugin copy's `orquesta configure --subagent-model --explore` in that
arm, so subagents without a model use Sonnet and the Orquesta `Explore` agent is
installed. Its repository also gets `orquesta.route true` and
`orquesta.isolate auto`, so the arm measures routing with the recommended
isolation level from 3.1.0-rc.6. The published pilot at 81638e3 used `block`.
The `baseline` arm gets neither. Live `--e2e` runs are not
supported on Windows, where `configure` would change your user `PATH`;
`--offline` works everywhere.

`--max-run-usd` (default 5) limits each director session through Claude Code's
`--max-budget-usd`, the same in both arms. Claude Code checks that limit between
turns, so a session can finish above it. Managed runs are bounded by their time
budget and counted once the arm ends. Before each pair the runner reserves twice
`--max-run-usd` plus the largest managed spend of any `workflow` arm so far in
the campaign (0 at the start), and it stops when the spent total plus that
reserve would pass `--max-cost-usd`. The cap is an estimate: a director that
finishes above its limit, or managed runs costlier than any earlier pair's, can
take the total past it. The campaign also stops when a cost is unknown. It stops
without recording the pair when the provider ends a director session with an
error, or a managed run fails before using any tokens, as happens without a login
or once the quota runs out. A later run repeats that pair. Its final line
reports the total spent, even after an error or an interruption, and
says "at least" when part of the spend was not counted. `--director-model`
defaults to `opus` and `--budget` to 900 seconds. Commit the plugin, runner and
fixtures before a live campaign.

Each arm's configuration directory is removed with the arm. To keep its
transcripts, add `--traces DIR` to a live `--e2e` run. The runner copies every
`projects/**/*.jsonl` of the arm (the director session, its subagents and every
managed run) to `DIR/<case>/<trial>/<arm>/`, and records that path, relative to
`DIR`, as `traces` in the arm's measurement. Settings and credentials are not
copied, and the login token is replaced with `[redacted]` in the copies. The
transcripts still hold prompts, code and command output, so review them before
sharing.

The arms run with `bypassPermissions` and are not sandboxed: separate directories,
the plugin copy and the cleared `PWD` keep the answers out of their way, but an
agent that searched the whole disk could still find this repository.

### Pilot on calibration cases

On 2026-12-14 a pilot ran the four public calibration cases once each at
`81638e3`, with Claude Code 2.1.346 and Opus 5.5 directing both arms. It tested
the runner with real models and measured the cost of a pair. It was not
pre-registered, its cases are small, and it supports no release claim.

| Case | Claude Code alone | With Orquesta | Ratio | Time, alone → with Orquesta |
|---|---|---|---|---|
| `python-page` | US$0.116 | US$0.249 | 2.1× | 22 s → 51 s |
| `go-unique` | US$0.101 | US$0.280 | 2.8× | 18 s → 50 s |
| `typescript-group` | US$0.120 | US$0.275 | 2.3× | 20 s → 47 s |
| `docs-retry` | US$0.069 | US$0.178 | 2.6× | 5 s → 26 s |
| **Total** | **US$0.41** | **US$0.98** | **2.4×** | |

Every change passed its grader in both arms. With the plugin, the director
session alone cost more than Claude Code alone in every case: US$0.16 to
US$0.21 over 9 or 10 turns, against 3 or 4 turns without it. The managed Sonnet
implementations, with a compact Opus review of the three logic changes, added
US$0.02 to US$0.08. The route delegated all four changes, the documentation fix
included. On small changes the plugin's fixed cost exceeds what routing saves,
so lowering that cost comes before the held-out campaign.

Three pairs ran with Claude Code alone first and one with the plugin first. A
first pair at `2a01de6` is excluded: Claude Code had removed the token from its
commands, so the managed runs could not log in and the director made the change
itself. [Results](results/claude-e2e-pilot.json)

#### Second round: 3.1.0-rc.6

A second round ran the same cases once each at `4e1f5ae`, with Claude Code
2.1.347. That revision lets `orquesta run` create the task worktree, tells the
director not to repeat checks that already passed, and uses the recommended
`auto` isolation in the workflow arm.

| Case | Claude Code alone | With Orquesta | Ratio | Time, alone → with Orquesta | Director turns, first → second round |
|---|---|---|---|---|---|
| `python-page` | US$0.114 | US$0.216 | 1.9× | 17 s → 46 s | 9 → 7 |
| `go-unique` | US$0.099 | US$0.215 | 2.2× | 17 s → 49 s | 10 → 7 |
| `typescript-group` | US$0.125 | US$0.221 | 1.8× | 22 s → 41 s | 10 → 7 |
| `docs-retry` | US$0.070 | US$0.138 | 2.0× | 8 s → 20 s | 9 → 6 |
| **Total** | **US$0.41** | **US$0.79** | **1.9×** | | |

Every change passed its grader in both arms and ended in the worktree that
`orquesta run` created. The director session fell to US$0.12 to US$0.15 and the
managed runs stayed at US$0.02 to US$0.07, so the plugin arm cost 20% less than
in the first round, while Claude Code alone cost the same US$0.41. The plugin
arm's director still takes 6 or 7 turns, against 3 to 5 for Claude Code alone.
Two pairs ran with Claude Code alone first. [Results](results/claude-e2e-pilot-rc6.json)

#### Third round: 3.1.0-rc.7

A third round ran the same cases once each at `00caf6a`, with Claude Code
2.1.347. That revision lets a logic change of at most 2 files and 30 lines skip
the independent review, and its session rules send small changes straight to
the current session, followed by `orquesta verify`.

| Case | Claude Code alone | With Orquesta | Ratio | Time, alone → with Orquesta | Director turns, alone / with Orquesta |
|---|---|---|---|---|---|
| `python-page` | US$0.118 | US$0.110 | 0.93× | 17 s → 17 s | 4 / 4 |
| `go-unique` | US$0.095 | US$0.175 | 1.85× | 18 s → 30 s | 3 / 8 |
| `typescript-group` | US$0.133 | US$0.127 | 0.95× | 29 s → 25 s | 5 / 5 |
| `docs-retry` | US$0.080 | US$0.073 | 0.92× | 8 s → 8 s | 4 / 3 |
| **Total** | **US$0.43** | **US$0.49** | **1.14×** | | |

In three cases the director made the change itself, without managed runs, in the
same number of turns as Claude Code alone or one fewer, at 0.92 to 0.95 times its
cost. In `go-unique` it took 8 turns and ran a compact independent review. The
plugin arm cost 1.14 times Claude Code alone, against 1.9 in the second round
and 2.4 in the first. Every change passed its grader in both arms and stayed in
the main checkout under `auto` isolation. With one run per case, differences of a
few cents are within run-to-run variation. Two pairs ran with Claude Code alone
first. [Results](results/claude-e2e-pilot-rc7.json)

## Long tasks

The `long` split measures whether Orquesta saves cost when a task takes a lot of
reading: the director's context should stay small while managed runs do the bulk
of it. Its cases live in [`long/`](long). They share one Python inventory and
ordering library, [`long/_projects/inventory`](long/_projects/inventory), and
each needs several of its modules.

| Case | Task |
|---|---|
| `long-feature` | Add product bundles that reserve component stock and are reported apart. |
| `long-bughunt` | Find why the sales report differs from the orders by one minor unit, from the symptom alone. |
| `long-refactor` | Replace the global settings singleton with explicit configuration, keeping the command line's behavior. |

A case names its shared project with `"project"` in `task.json`, and may set
`"budget_seconds"` to replace `--budget`; these three allow 1,800 seconds.

Check the fixtures without using quota, then run a capped pilot with the token
described under [end-to-end trials](#end-to-end-trials):

```sh
python3 scripts/benchmark.py --offline --split long
python3 scripts/benchmark.py --e2e --split long --max-run-usd 3 --max-cost-usd 15 \
  --results dist/claude-e2e-long.json
plugin/bin/orquesta benchmark dist/claude-e2e-long.json
```

Every `--e2e` arm records `director.context`, read from the director session's
transcript: `requests` is the number of distinct model requests, and `max` and
`mean` are the tokens of context per request, counting uncached input, cache
reads and cache writes. Subagent and managed-run requests are not part of it.
The arm's summary line prints `max` and `mean`. The value is `null` when there
is no readable transcript, as after a timeout that leaves no session id. Long
pairs never count toward the release check.

#### Pilot: 3.1.0-rc.8

The three long cases ran once each at `7d669bf`, with Claude Code 2.1.347.

| Case | Claude Code alone | With Orquesta | Ratio | Time, alone → with Orquesta | Director's maximum context, alone → with Orquesta | Managed runs |
|---|---|---|---|---|---|---|
| `long-bughunt` | US$0.35 | US$0.89 | 2.53× | 62 s → 158 s | 37.8K → 36.2K tokens | implementer, compact review, full review |
| `long-feature` | US$0.59 | US$1.84 | 3.10× | 101 s → 271 s | 48.2K → 46.2K tokens | implementer, three full reviews |
| `long-refactor` | US$0.29 | US$0.57 | 1.95× | 42 s → 106 s | 35.3K → 31.5K tokens | implementer, compact review |
| **Total** | **US$1.24** | **US$3.31** | **2.67×** | **205 s → 534 s** | | |

Every change passed its grader in both arms. These tasks were not long for
Claude Code alone: it finished each in 6 to 9 requests and under two minutes,
and its context stayed under 50K tokens. With Orquesta, the director's own cost
fell by 14% in total, because its context grew almost as much: its maximum was 4
to 11% smaller. The managed runs added US$0.31 to US$1.35 per case, more than
the director saved. In `long-feature`, three full independent reviews ran for
one implementation and took most of its managed cost. At this size, delegation
does not pay for itself. Savings would need a director whose context, without
Orquesta, grows far beyond what these cases reached, and a director that adds
much less context per task than this one did. With one run per case, the result
shows a direction, not an estimate. Two pairs ran with Claude Code alone first.
[Results](results/claude-e2e-long-pilot-rc8.json)

## Review check

The review check measures whether the independent review's blocking findings
are right, on changes whose correctness is known. For each selected case it
builds the repository at its base, applies the reference solution, routes a new
task with `--kind logic` and runs the bundled `orquesta review` on it with the
case prompt as the brief. It then repeats this for each seeded defect.

A reference solution is a complete change, with regression tests for the
requirements in its brief, so that a missing test is not a reason to block it.

A defect lives in `defects/<name>/`, laid out like `solution/`, and its files
are copied over the solution. `defects/<name>/defect.json` holds a one-sentence
`description`, the `files` that contain the bug and, optionally, the `tests` it
also changes. Write a plausible mistake an implementer could make, a few lines
long. Where the solution's tests expose it, add a copy of the test file without
the assertions that do, as an implementer whose tests missed the bug would leave
it. The project's checks must pass on the defect, or the review stops before any
model call, and the case's hidden grader must reject it. `--offline` enforces
both, and that the grader accepts the solution and rejects the base, for every
case. `--offline --split long` validates only the long ones.

```sh
python3 scripts/benchmark.py --offline
python3 scripts/benchmark.py --offline --split long
claude setup-token
export CLAUDE_CODE_OAUTH_TOKEN=<token>
python3 scripts/benchmark.py --review-check --split long \
  --max-cost-usd 5 --max-run-usd 1 --results review-check.json
```

Only holdout and long cases have solutions. A holdout case without defects
measures false alarms only. Each review gets a temporary HOME,
`CLAUDE_CONFIG_DIR` and `ORQUESTA_DATA`. The campaign reserves `--max-run-usd`
plus the largest review cost so far before each review, and stops when that
would pass `--max-cost-usd`. `--max-run-usd` does not interrupt a review that
costs more. `--review-full` passes `--full` to every review, to compare the
default review with a full one. Live runs are not supported on Windows.

The results file lists each review with its case, variant (`solution` or the
defect's name), review mode and reason, its blocking findings with their path,
line and message, whether one of them names a file that contains the bug, `usd`
and duration. Its `summary` reports, by split and overall:

- false alarms: solutions with at least one blocking finding;
- recall: defects with at least one blocking finding, and defects with one that
  names a file with the bug;
- cost per review.

Reviews without a verdict are counted apart and left out of those figures. A
finding on a defect counts even if it describes another problem, and a finding
on a reference solution counts as a false alarm even if it is arguably right, so
read the findings before drawing conclusions. These are small samples: they show
a direction, not a rate. They never count toward the release check.

### Claude 3.1.0-rc.10 measurement

On December 15, 2026, the check reviewed the 5 reference solutions and 8 seeded
defects of the three long cases and two holdout cases, `python-paging` and
`typescript-parse-duration`. The Go case was left out because the machine had no
Go toolchain. Each variant was reviewed with the default review and with
`--full`, from commit `7f137fa`.
[`claude-review-check-rc10.json`](results/claude-review-check-rc10.json) holds
every review with its findings.

| Review | Correct solutions blocked | Defects blocked | With a finding on the file with the bug | USD per review, long · holdout |
|---|---:|---:|---:|---:|
| Default | 0/5 | 8/8 | 8/8 | 0.19 · 0.028 |
| Full (`--full`) | 0/5 | 8/8 | 8/8 | 0.20 · 0.049 |

Every finding on a defect described the seeded bug. Most defects also got a
second finding on the test that let the bug through.

The default review is compact, and escalates to a full review when the diff is
large or when the compact reviewer asks for more context. In the long cases it
escalated for 6 of 9 variants, so it cost about as much as `--full`. The one
escalation after a compact attempt cost 0.34 USD, against 0.25 USD for the same
solution reviewed with `--full`. In the holdout cases it stayed compact and cost
41% less. The default run on the long cases stopped at its cost cap after four
reviews and was completed with the two remaining cases, so it reviewed the
long-feature solution twice. Both reviews passed it.

A first run, from commit `7e60a2f`, blocked 4 of 5 solutions in both modes,
because the reference solutions had no regression tests yet. All but one of
those findings asked for a missing or weak regression test, which the reviewer
is told to block. The other, from a full review, found a real performance
regression: the long-feature report reloaded the catalog once per order line.
The tests and the fix went into the fixtures, which is why the solutions now
pass. Because the solutions were completed after seeing what the reviewer asked
for, 0/5 shows that the reviewer passed them once its requests were met. It is
not an independent false-alarm rate. The results file keeps the first run.

After the measurement, the branch's own review found two more gaps. The
TypeScript solution did not test zero amounts or repeated units, and the Go
solution, which was not measured, did not test negative parts. Both solutions
gained those tests, and their defects a copy of the test file without the
assertions that expose them. The TypeScript case was not measured again.

Each variant was reviewed once per mode, so the figures show a direction, not a
rate.

### 32 KB compact limit trial

A compact review costs about the same whatever the repository's size, while a
full review reads files and costs more in larger repositories. Diffs over 16 KB
are reviewed in full. To see whether a higher limit keeps detection, a local
build with a 32 KB limit ran the default review on the long-feature and
long-refactor cases, whose patches are 16 to 21 KB. The US$1 cap stopped the
run after four reviews.

| Variant | Patch | Review | Result | USD | Full review, rc.10 complete solutions |
|---|---:|---|---|---:|---:|
| long-feature solution | 21 KB | Compact | Passed | 0.11 | 0.29–0.32 |
| availability-ignores-quantity | 21 KB | Compact | Blocked, file named | 0.11 | 0.19–0.26 |
| bundles-reported-low-stock | 21 KB | Compact | Blocked, file named | 0.11 | 0.20–0.24 |
| long-refactor solution | 16.2 KB | Compact, then full | Passed | 0.30 | 0.18–0.22 |

The compact review caught both feature defects at about half the cost of a
full review, 42 to 56%. On the refactor it asked for more context, and the fallback
cost more than a direct full review. The limit stays at 16 KB: four reviews
cannot show how often field diffs between 16 and 32 KB would fall back.
[Results](results/claude-review-check-compact32.json)

## Field study

`scripts/field_study.py` is an internal measurement of Orquesta on your own
usage. It runs locally, reads only your Orquesta ledger and Claude Code
transcripts, and sends nothing: the results stay on your machine unless you share
them. Its output holds aggregates only, never prompts, paths or session IDs.

```sh
python3 scripts/field_study.py --days 30
python3 scripts/field_study.py --metrics report.json --json
```

`--days` (default 30) is the period asked of `orquesta metrics report`.
`--metrics` reads a saved `orquesta metrics report --json` instead. Accounts come
from `ORQUESTA_ACCOUNTS`, or `~/.claude` and `~/.claude-*`.

The ledger and the transcripts are joined by the task ID that the
`UserPromptSubmit` hook adds to the director session. A task counts when all of
its director requests are Opus. Only those are priced, with Opus 5.5 list-price
equivalents per million tokens: input 4, 1-hour cache write 8, cache read 0.2 and
output 20. These prices reproduce exactly the costs Claude Code reported for the
benchmark arms. Managed runs use their recorded `api_usd`. Every section below
uses these matched tasks. The coverage line says
how many ledger tasks and managed transcripts were found; check it before reading
the rest.

- **Starting context.** The context of the first Opus request in each director
  session with a matched task: the median, minimum and maximum. A resumed
  session counts once with the session it continues. The starting context holds
  the system prompt, tool definitions, MCP server instructions, the skills and
  agents listings, and CLAUDE.md files and memory; `/context` in a new session
  shows its breakdown. Its re-reading share is, over every priced request, the
  smaller of the request's context and the median start at the cache read price,
  over the director spend. The estimated saving per 10K tokens removed from it
  is 10K at the cache read price for every priced request, plus 10K at the
  1-hour cache write price for every cache rebuild: a priced request that writes
  at least half the median start to the cache.
- **Context regimes.** Tasks and spend by the context at the task's first
  request. The re-reading share is each request's whole context at the cache read
  price, over the director spend.
- **Delegation.** For each task with implement or retry attempts, the cost of
  doing the same work in the director's session is estimated from the
  implementer's transcripts, at the director's context when it called
  `orquesta run`. The net saving subtracts the implementer's cost and the
  director's Orquesta overhead: re-reading the context for each `orquesta`
  command, and writing and later re-reading the commands, their output and what
  the Skill tool returned. A task missing an implementer transcript or cost is
  left out.

  | Scenario | Director requests | Output | Cache writes | Carry |
  |---|---|---|---|---|
  | `upper` | all of the implementer's | 100% | all after the first request's context | yes |
  | `central` | 1/3 | 65% | context growth to its peak | yes |
  | `central-no-carry` | 1/3 | 65% | context growth to its peak | no |
  | `lower` | 1/5 | 50% | context growth to its peak | no |

  Carry is the director re-reading the work's context in its later requests until
  the next compaction, detected from compaction events, compact summaries or a
  context drop of more than 40% from above 30K tokens.
- **Reviews.** Count and cost in matched tasks, and the tasks with more
  than one. They are also grouped by the mode and reason of the `review` field.
  For reviews with a recorded outcome, it gives their count and cost and those
  with at least one blocking finding. A repeat after a pass is a review that
  followed one without blocking findings in the same task. A fix loop is a task
  where a review with blocking findings was later followed by one without.
  Older rows, failed reviews and compact passes that asked for a full review
  have no outcome.
- **Compaction.** A measurement of the real compactions in director sessions,
  with no simulation. Each automatic compaction's window is the smallest of
  200K, 400K and 1M tokens that is at least its `preTokens`. Every request of a
  matched task belongs to the window of the session's most recent automatic
  compaction or, before the first one, of the first one that follows. Sessions
  with no automatic compaction form their own row, and manual compactions set no
  window. Each row gives sessions, human prompts, requests, compactions and
  compactions per 100 human prompts, mean context and mean cache write tokens per
  request, and list-price cost per request and per human prompt. The cost
  includes each automatic compaction's own call, a read of `preTokens` and 8K
  output tokens. The cache rebuild afterwards is already in the usage of the
  following requests. Windows are compared as observed, not simulated, so the
  sessions in different rows differ in more than the window.

These are estimates, not a matched comparison. The scenario factors are
assumptions, nothing measures whether a director or a compacted session would
have produced the same result, and skill instructions that Claude Code loads
outside the tool result are not counted in the overhead.

### Maintainer's account

`scripts/field_study.py` at 3.1.0-rc.9 ran on the maintainer's account. It covered 5.6 days and matched 922 of 995 ledger tasks to their transcripts. That gave 42 director sessions, plus 243 of 244 managed transcripts. Amounts are left out. Each share is of the director's spend in matched tasks unless it says otherwise.

| Measure | Result |
|---|---|
| Director's starting context | median 81K tokens (57K to 89K) |
| Re-reading the starting context | 17% |
| Each 10K tokens removed from the start | 3.1% |
| Re-reading accumulated context | 51% |
| Tasks that started above 200K tokens | 74% of tasks, 67% of director spend |
| Independent reviews | 13%: 128 reviews in 113 tasks, 11 tasks with more than one |
| Managed implementer runs, in the 48 delegated tasks measured | 4.9% |

48 of the 50 delegated tasks could be measured. For each scenario, the table gives the cost of the implementers plus the director's Orquesta overhead. That cost is a share of the estimated cost of doing the same work in the director's session.

| Scenario | Delegation cost | Tasks that saved |
|---|---|---|
| `upper` | 30% | 46 of 48 |
| `central` | 43% | 46 of 48 |
| `central-no-carry` | 65% | 44 of 48 |
| `lower` | 78% | 44 of 48 |

The 3.1.0-rc.9 compaction simulation was withdrawn because it compacted only at task boundaries and counted only a 20K-token summary write.

At 3.1.0, the field study measured the compaction windows the account actually used from 2026-12-05, from each session's `compact_boundary` events. The two rows are different sessions doing different work, not a controlled comparison, and the cost per request includes each compaction call.

| Measure | 200K window | 400K window |
|---|---:|---:|
| Director sessions | 5 | 31 |
| Auto compactions per 100 human prompts | 904 | 59 |
| Mean context per request | 143K tokens | 245K tokens |
| Cache writes per request | 11.6K tokens | 3.3K tokens |
| Cost per request, relative to the 200K window | 1 | 0.59 |
| Cost per human prompt, relative to the 200K window | 1 | 0.39 |

The larger window carried more context into each request, but it compacted far less often, so it rewrote far less of the cache. On this account that made each request about 41% cheaper. The context notice now follows the configured window instead of a fixed 200K.

116 reviews have a recorded mode. Of those, 78 were full because the task was critical, and 21 because the diff was large. Compact reviews were almost never used. The ledger did not yet record review outcomes, so this period does not measure how often reviews found blocking issues.

The benchmark's long tasks start a fresh session below 50K tokens, and there delegation did not pay ([pilot](#pilot-310-rc8)). On this account, 41 of the 48 measured delegated tasks were handed off with more than 200K tokens of context. For those 41 alone, delegation cost 31 to 78% (45% central). Together, the two results suggest that delegation pays only when the director's context is large.

### Field trial (pre-registered)

This protocol is fixed before any result exists. `git config --global orquesta.trial true` assigns each new Claude session to routing on or off by a hash of its session id, and `python3 scripts/field_study.py --trial --since 2026-12-15` reports the comparison.

- The maintainer's sessions are assigned at random from 2026-12-15 for at least 14 days.
- Unit: director session. Metric: list-price USD per human prompt, director plus managed runs.
- Decision: savings are claimed only if the upper bound of the 95% interval of the on/off ratio is below 1 with at least 30 sessions per arm. The interval is a cluster bootstrap over sessions. Results are published as ratios and shares, without amounts.
- Before/after comparisons of compaction use mean context per request and the share of requests above 200K, because both arms compact at the same window.

The trial was stopped on 2026-12-16 with 7 sessions with routing on and 5 with it off, below the 30 per arm the decision rule requires. No result is claimed. Turning routing off in half of the sessions also removed delegation from them, and 3.1.0 restores the delegation rules, so a new trial would measure a different director.

## Claude Python experiment

Use Claude Code 2.1.339 for the model-matched compact and focused comparisons. Select the installed
binary with that version on your `PATH`. Pin the two exact model IDs during
measurement. In the plugin's regular routes, Claude resolves the family aliases
to its current versions.

```sh
claude --version
python3 -m unittest discover -s test -p 'test_*.py'
bash test/evals.test.sh
python3 scripts/benchmark.py --offline

python3 scripts/benchmark.py --launcher plugin/bin/orquesta \
  --variant compact --case python-page --runs 3 --budget 100 --retries 1 \
  --implement-model claude-sonnet-5-5 --review-model claude-opus-5-5 \
  --save-patches --results dist/claude-python-compact.json

python3 scripts/benchmark.py --launcher plugin/bin/orquesta \
  --variant focused --case python-page --runs 3 --budget 100 --retries 1 \
  --implement-model claude-sonnet-5-5 --review-model claude-opus-5-5 \
  --save-patches --results dist/claude-python-focused.json
```

The three arms start from the same Git base and rotate order. All implementation
and retry calls use Sonnet at medium effort. The full workflow and variant use
separate Opus sessions at high effort to review. The CLI runs the managed task
directly. An interactive director session would add its own usage.

The compact reviewer receives the requirements, patch, fingerprint, passing
check evidence and the guidance Claude Code does not load by itself, in one
tool-free request. A critical change, a binary file, symlink or submodule, or a
patch or guidance over 16 KB uses full review. A request for more context opens a full read-only review
inside the remaining budget. Focused adds file, symbol and test hints derived
from Git and Python syntax before editing. Since 3.0.0-rc.5 compact is the default for eligible Claude logic reviews. Ordinary Codex reviews and critical changes use full review. In a `--variant` experiment the `workflow` arm passes
`--variant full` to remain the control; without one it measures the default.

Freeze the chosen variant before running `--split holdout` without `--case`.
This exercises all 25 reserved cases in Python, TypeScript and Go; repeat
`--case` to run a subset, such as the Python ones. Use a new results file for each
campaign and commit the runner, launcher and fixtures ahead of each run.
`orquesta benchmark <file> --json` reports the direct and full-workflow
comparisons. These are managed pairs, so `--release-check` fails on them: release
evidence comes from an [end-to-end campaign](#end-to-end-trials).

The version 1 format accepts earlier pairs and adds `variant` to matched
comparisons. New attempts include requested and observed models, configured and
observed effort, elapsed time, native CLI turns and the number of distinct
Claude assistant requests in the saved session. Attempt usage records uncached
input, cache reads, cache writes and output. Missing measurements use `null`.
Tokens per accepted change include every attempt, including failed changes and
retries. The reported p50 and p95 use accepted runs through required project
checks and review. Independent grading time is recorded on each arm.

Each run records its revision, fixture tree, Git base, patch digest, checks and
review receipt. Use `--save-patches` on public fixtures to include the patch
for replay. The [experiment report](claude-python.md) includes the measurements
and a mutation test that replays a single boundary change.

## Private pilots

For a private pilot, select repositories authorized for the provider and use
equivalent tasks in two clean worktrees. Export the trial fields described
below and keep briefs, logs and code in the repository's approved environment.
Publish or share measurements only at the agreed level of detail.

## Holdout evidence

Set aside cases before calibrating. Use `--split holdout` for tasks that were
absent from calibration. Alternate arm order and record CLI versions and model
settings with the pilot. Use the same code revision and acceptance criteria in
each pair. The runner writes a `version: 1` document with `pairs`. Each pair
has a unique `trial`, `provider`, `case`, `kind`, `split`, `base`, `brief_hash`
and `budget_seconds`. Each arm contains `accepted`, `first_pass`,
`escaped_defects`, `tokens` and `seconds`. Use `null` for unmeasured tokens.
An arm may also carry `usd`, the API-equivalent cost of everything it spent. A
pair may carry `stratum` (`tiny`, `function`, `multi-file` or `trap`) and `mode`
(`managed`, the default, or `e2e`).

The report includes completion, defects, elapsed p50 and p95, total tokens and
USD per accepted change and paired 95% intervals. Intervals resample tasks as
groups so repeated trials of one task do not substitute for different workloads.
A group qualifies on held-out cases when the candidate has no more escaped
defects than direct, the 5th percentile of the acceptance rate difference is at
least -5 points, and the lower bound of the USD savings interval is positive.
This needs at least five distinct cases and `usd` on every run. Claude runs
record it from the cost of each attempt. Codex runs do not record cost yet, so
Codex groups cannot qualify or enable adaptive routing with `--certify` until
they do. Token and time intervals are informative.

The release check uses only `e2e` pairs, and groups never mix modes. It also
requires 24 distinct held-out cases, at least four in each stratum, and a median candidate-to-direct cost ratio of at most 1.10 in
every stratum. Run `orquesta benchmark <file> --release-check` to enforce the
provider-wide criteria before publishing.

## Historical smoke results

On macOS, Claude Code 2.1.339 and Codex CLI 0.174.0 each completed two pairs
with a 100-second budget. All eight changes passed the independent graders.

| Provider and case | Direct tokens | Orquesta tokens | Direct seconds | Orquesta seconds |
|---|---:|---:|---:|---:|
| Claude, documentation | 38,219 | 30,751 | 9.53 | 6.34 |
| Claude, Python | 40,839 | 66,352 | 20.78 | 20.74 |
| Codex, documentation | 127,696 | 60,665 | 17.17 | 12.05 |
| Codex, TypeScript | 201,114 | 107,466 | 43.13 | 26.47 |

The smoke sample shows quality parity. The Claude logic task consumed more
tokens with review. Each row represents one pair. The raw trials are available
for [Claude](results/claude-smoke.json) and [Codex](results/codex-smoke.json).

`orquesta benchmark <file> --certify` enables learning for groups that pass
the criteria within their own class. The router still requires at least five complete comparable samples
for each route before choosing from observations in a repository. Use
`orquesta route --explain` to inspect the active route. The included examples
are sufficient for reproducible smoke tests. Release evidence requires a
broader holdout.
