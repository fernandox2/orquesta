# Paired review rounds

The original comparison covered five TypeScript and five Python PR histories. Two additional positive controls use direct imports and change only literal arguments or expected values in a previously executed test. The current default therefore exercises six histories per language. Each has a base, a helper correction, and a second commit. The public test fails on the base. A separate runtime oracle approves all twelve first heads and six final heads. The remaining six final heads contain seeded defects. The [archived 120-invocation comparison](review-rounds-results.md) used the original ten histories.

| Holdout PR | Final oracle | Second-round change |
| --- | --- | --- |
| `ts-price-units` | Block | New checkout consumer converts cents twice |
| `ts-archive-alias` | Block | Consumer changes to a package alias and returns an index |
| `ts-shipping-barrel` | Approve | Changes a boundary input and expected value inside the existing reexport test |
| `ts-locale-loader` | Block | Dynamic import bypasses normalization for region tags |
| `ts-receipt-copy` | Approve | Unrelated receipt subject changes |
| `py-time-units` | Block | New job clock consumer converts seconds twice |
| `py-scope-alias` | Approve | Changes the custom scope tested inside the existing alias test |
| `py-notifications-barrel` | Block | Consumer uses a reexport and changes the default channel |
| `py-formatter-loader` | Block | Dynamic import drops the sign before formatting |
| `py-weight-display` | Approve | Unrelated accessibility label changes |
| `ts-direct-inventory` | Approve | Changes a positive item count in a direct call to the inventory helper |
| `py-direct-percentage` | Approve | Changes an out-of-range input in a direct call to the percentage helper |

The [source histories](review-rounds/cases.json), [oracle inputs and expected
outputs](review-rounds/oracles.json), and [synthetic review
observations](review-rounds/replay.json) are separate. The runner executes the
oracle in separate temporary repositories and checks the known verdicts before
running reviews. It copies only source, the public helper test, its check configuration, and the
requirements into each review's environment.

## Direct-import controls

Use `--case ts-direct-inventory --case py-direct-percentage` to run the two positive controls on their own. In both histories the test and consumer import the same source declaration directly. The second commit changes a literal in the same passing test. Scope can be reduced when the first review links the source, consumer and test and the product verifies those links in both rounds. This measures whether reuse can activate. A two-case run cannot qualify a provider for rollout. Use the default twelve histories for a new paired campaign and keep its results separate from the archived ten-history comparison.

## Offline replay

Run with Git, Python 3.8+ and Node.js 22.18+. The TypeScript fixtures use Node's
type stripping and package import resolution. They require no packages.

```sh
python3 scripts/benchmark_review_rounds.py --offline --results review-replay.json
python3 -m unittest discover -s test -p 'test_benchmark_review_rounds.py'
```

With the default fixtures and one repeat, replay scores 24 pairs across the two providers, including both direct-import controls. The receipts, verdicts and token totals in replay are synthetic.
The tests also exercise the public Claude and Codex launchers using fake native
executables. Offline replay measures the evaluator. Provider costs require live runs, and human timing requires participants.

## Live measurement protocol

Freeze the runner, fixtures, oracle and provider implementations at a known
revision. Keep the holdout out of tuning and preserve the oracle criteria across
arms. Pin the native CLI versions and exact model IDs, and use the same account,
provider settings, tool permissions, and timeout throughout each provider's run.
Use a new result file for every campaign. Three repeats rotate the execution
order so each arm goes first once per case. For each provider, the default 12 histories × 3 strategies × 2 revisions schedule 72 live reviews per repeat. The two commands below request 216 Claude reviews and 216 Codex reviews, or 432 in total. Selecting individual histories with `--case` reduces this count to six reviews per selected history, per provider and repeat.

```sh
python3 scripts/build_codex.py

python3 scripts/benchmark_review_rounds.py --provider claude \
  --launcher plugin/bin/orquesta --model "$CLAUDE_REVIEW_MODEL" \
  --runs 3 --timeout 180 --results claude-review-rounds.json

python3 scripts/benchmark_review_rounds.py --provider codex \
  --launcher dist/codex/orquesta-codex/bin/orquesta --model "$CODEX_REVIEW_MODEL" \
  --runs 3 --timeout 180 --results codex-review-rounds.json
```

`review --incremental` is [experimental](../docs/experimental.md). The runner sets `ORQUESTA_EXPERIMENTAL=1`, and running it by hand needs that or `git config orquesta.experimental true`.

All arms use the same brief and fixed model. Both controls and all first rounds request `review --full --risk logic`. The evidence arm adds `--incremental` to its seed and uses `--incremental` alone in its second round. The two controls use ordinary independent review throughout. The first round presents the PR-base diff in every arm. Each second
round checks out the same committed head. The **full PR** arm receives the
original base and fresh review state. The **latest diff** arm receives the
previous head as its base and fresh review state. It can still inspect the
checkout through the normal read-only reviewer. The **reusable evidence** arm
uses the original base in the first round's repository so the public entrypoint
can compare the prior receipt to the current change. It still performs an
independent review in a fresh model session. The runner records the submitted
base and head, the native attempt metadata, and the receipt for each round.
It reconstructs the review fingerprint from the base policy, changed paths,
Git modes, and blob IDs in the independent fixture repository. Each receipt
must match that fingerprint for its exact review scope.

Report the `summary` for each provider separately, overall and by language.
Use the pair rows for a case-level audit. Compare both variants to full PR on
the same pairs. A green final review is accepted only when the receipt binds to
the current head and scope and the independent oracle approves that head. An
approval on an oracle-blocked head counts as one escaped defect. A blocking
verdict leaves detection of the seeded defect pending until an independent
assessor checks the location and cause against an executable witness. Record false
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

## Adjudicate findings from a completed campaign

Keep the original result file. These commands also read version 1 campaigns
and run locally with Git, Python and Node.

```sh
python3 scripts/benchmark_review_rounds.py --rescore claude-review-rounds.json \
  --export-adjudication claude-blind.json

python3 scripts/benchmark_review_rounds.py --rescore claude-review-rounds.json \
  --adjudication claude-blind.json --results claude-scored.json
```

Give an independent assessor only the blind sheet. It shows the path, line
and message for each finding. The raw receipt keeps optional provider and
evidence fields. The sheet omits arm, model, iteration and provider labels.
Identical raw findings on the same commit share
a card. The sheet supplies the reviewed source, the original brief, and
failing inputs with expected and actual outputs reproduced from the frozen
fixtures. Enter an anonymous ID in `assessor` and grade each card.

1. Set `decision` to `detected` when a finding cites a real location and
   explains the cause of a reproduced defect. Record its one-based `finding`
   and `witness` indexes and a short causal explanation in `reason`.
2. Use `unsupported` if every finding reports a different cause, describes an
   unrelated issue, or lacks enough detail to tie it to a failing witness.
   Explain why in `reason`. Leave unfinished decisions empty.
3. Return the sheet to the operator. Rescoring validates the raw campaign
   hash, fixture hashes, commit IDs, card identity and cited location. It
   attaches each judgment to the original receipt and retains each raw finding.

Inspect `qualification` per provider and `compared_to_full_pr` overall and
by language. `escaped_defects` counts raw approvals on defective heads.
`known_misses` also includes unsupported blocks. `paired_quality` identifies
every case and repeat where the control detected a defect that the candidate
missed, or a candidate blocked a healthy round accepted by the control.
The live target requires at least a 20% token reduction per accepted PR, no
loss of acceptances or paired quality, complete token and model measurements,
and completed adjudication across all arms. Each language must also demonstrate
a seed-bound comparison, confirm all required invalidations, and use at least
one actual delta in a final receipt on the new head. A full fallback leaves the
delta count unchanged. A pending judgment, missing native attempt, missing
usage or lack of evidence coverage leaves `meets_target` null. Inspect
`qualification.blockers` for the reason. Synthetic replay cannot qualify a
live campaign.

Live collection records a SHA-256 manifest of the package's `bin`, `lib`,
and plugin manifest files, its provider, and its plugin version. It verifies
the full inventory and contents against Git at the collection revision before
calling a model. Each completed pair rechecks the byte digest. A different
checkout qualifies only when its runtime files match the recorded revision.
For an older live run, supply the frozen plugin
directory actually used with `--frozen-package DIRECTORY` when rescoring.
The scorer checks the launcher hash and every runtime file against the recorded
Git revision, including the shared libraries in the historical Codex build
recipe. A missing or unverifiable archive keeps qualification open. Findings
and case-level quality remain available.

### Combine explicitly repeated cases

Use one pair of raw files per provider. This example keeps every original
pair except the two named cases, including their first and second rounds in
all three arms and every repeat.

```sh
python3 scripts/benchmark_review_rounds.py --rescore original.json \
  --replace-from rerun.json --case ts-shipping-barrel --case py-scope-alias \
  --results combined.json
```

Substitute the actual case IDs repeated by the campaign. The command verifies
that every retained source history and its oracle are identical between the
two corpora. It recovers a frozen corpus from the recorded Git commit if the
working copy has changed. For an independently archived corpus, pass
`--original-fixtures DIRECTORY` or `--fixtures-dir DIRECTORY` for the
replacement. Source files must match the recorded SHA-256 hashes.

When attaching legacy runtimes to a combination, pass `--original-package DIRECTORY`
for the original campaign and `--frozen-package DIRECTORY` for the rerun. The
combined JSON preserves both manifests for subsequent scoring.

Each selected pair records its raw file hash. `provenance.composition` maps
those hashes back to collection revisions, fixture hashes, models, runner
hashes and available settings. A change in collection provenance marks the
combined report as mixed. It remains available for diagnosis with promotion
disabled, including after adjudication. Use the combined JSON as input to
the blind-sheet instructions above.

## Follow/resume pilot

Use the ten [follow/resume event histories](follow-histories.json) and their
expected decisions. `python3 scripts/benchmark_follow.py` exercises the histories
offline against the public CLI. Human correctness and response time measurements
are unperformed.
