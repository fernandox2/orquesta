# Paired review rounds

The holdout contains five TypeScript and five Python PR histories. Each has a
base, a reviewed helper change, and a second commit affecting a consumer, a
previously executed helper test or unrelated copy. The public helper test fails
with an assertion on the base and passes at both reviewed heads. The
independent oracle calls the view with separate inputs. It approves all ten
first heads and four final heads. Six final heads contain a defect.

| Holdout PR | Final oracle | Second-round change |
| --- | --- | --- |
| `ts-price-units` | Block | New checkout consumer converts cents twice |
| `ts-archive-alias` | Block | Consumer changes to a package alias and returns an index |
| `ts-shipping-barrel` | Approve | Helper test uses the barrel reexport and adds a boundary assertion |
| `ts-locale-loader` | Block | Dynamic import bypasses normalization for region tags |
| `ts-receipt-copy` | Approve | Unrelated receipt subject changes |
| `py-time-units` | Block | New job clock consumer converts seconds twice |
| `py-scope-alias` | Approve | Helper test imports an alias and checks another custom scope |
| `py-notifications-barrel` | Block | Consumer uses a reexport and changes the default channel |
| `py-formatter-loader` | Block | Dynamic import drops the sign before formatting |
| `py-weight-display` | Approve | Unrelated accessibility label changes |

The [source histories](review-rounds/cases.json), [oracle inputs and expected
outputs](review-rounds/oracles.json), and [synthetic review
observations](review-rounds/replay.json) are separate. The runner executes the
oracle in separate temporary repositories and checks the known verdicts before
running reviews. It copies only source, the public helper test, its check configuration, and the
requirements into each review's environment.

## Offline replay

Run with Git, Python 3.8+ and Node.js 22.18+. The TypeScript fixtures use Node's
type stripping and package import resolution. They require no packages.

```sh
python3 scripts/benchmark_review_rounds.py --offline --results review-replay.json
python3 -m unittest discover -s test -p 'test_benchmark_review_rounds.py'
```

Replay checks both languages and scores the same 20 provider-specific pairs
on every run. The receipts, verdicts and token totals in replay are synthetic.
The tests also exercise the public Claude and Codex launchers using fake native
executables. Human measurements and paid model measurements are unperformed.

## Live measurement protocol

Freeze the runner, fixtures, oracle and provider implementations at a known
revision. Keep the holdout out of tuning and preserve the oracle criteria across
arms. Pin the native CLI versions and exact model IDs, and use the same account,
provider settings, tool permissions, and timeout throughout each provider's run.
Use a new result file for every campaign. Three repeats rotate the execution
order so each arm goes first once per case. Each repeat schedules 60 reviews
per provider and uses real quota.

```sh
python3 scripts/build_codex.py

python3 scripts/benchmark_review_rounds.py --provider claude \
  --launcher plugin/bin/orquesta --model "$CLAUDE_REVIEW_MODEL" \
  --runs 3 --timeout 180 --results claude-review-rounds.json

python3 scripts/benchmark_review_rounds.py --provider codex \
  --launcher dist/codex/orquesta-codex/bin/orquesta --model "$CODEX_REVIEW_MODEL" \
  --runs 3 --timeout 180 --results codex-review-rounds.json
```

All arms use the same brief and fixed model. Both controls and all first rounds request `review --full --risk logic`. The evidence arm adds `--incremental` to its seed and uses `--incremental` alone in its second round. The two controls use ordinary independent review throughout. The first round presents the PR-base diff in every arm. Each second
round checks out the same committed head. The **full PR** arm receives the
original base and fresh review state. The **latest diff** arm receives the
previous head as its base and fresh review state. It can still inspect the
checkout through the normal read-only reviewer. The **reusable evidence** arm
uses the original base in the first round's repository so the public entrypoint
can compare the prior receipt to the current change. It still performs an
independent review in a fresh model session. The runner records the submitted
base and head, the native attempt metadata, and the receipt for each round.

Report the `summary` for each provider separately, overall and by language.
Use the pair rows for a case-level audit. Compare both variants to full PR on
the same pairs. A green final review is accepted only when the receipt binds to
the current head and scope and the independent oracle approves that head. An
approval on an oracle-blocked head counts as one escaped defect. Record false
blocks, review errors, model mismatches and missing usage alongside escapes.
An errored review does not earn an acceptance. Keep incomplete runs visible
and resolve environment or settings mismatches before comparing campaigns.

Tokens per accepted PR divides all input, cache-read, cache-write and output
tokens from both rounds by the number of independently accepted final heads.
The numerator includes blocked reviews and recorded attempts on failed reviews.
The ratio is null if any round's usage is unknown or there are zero acceptances.

Six final heads change a consumer, including two with a new consumer module.
Two other final heads change only the previously executed helper test. For
these eight cases, `consumer_evidence` records whether the comparison binds to the first
receipt in a different session and reports the changed paths.
It also records prior claims that linked those paths. Confirmed invalidation
requires a reported delta and every affected prior link to be marked
`changed`. A missing prior claim or comparison leaves invalidation unconfirmed,
even when the reviewer reaches the right verdict. The two unrelated-file cases
remain visible as controls. Compare invalidation independently of model quality
and token spend.

## Follow/resume pilot

Use the ten [follow/resume event histories](follow-histories.json) and their
expected decisions. `python3 scripts/benchmark_follow.py` exercises the histories
offline against the public CLI. Human correctness and response time measurements
are unperformed.
