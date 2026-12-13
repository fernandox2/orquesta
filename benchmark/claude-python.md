# Claude Code Python benchmark

The experiment measures accepted Python changes from managed Orquesta runs. It
starts at [3.0.0-rc.1](https://github.com/fernandox2/orquesta/tree/orquesta--v3.0.0-rc.1).
The control uses the full review procedure from the release candidate with the
same model policy and telemetry as the variant.

For the later five-task comparison of the default Claude configurations used in the 3.0.0 release decision, see the [release measurement](README.md#claude-300-release-measurement).

## Historical calibration

The release candidate's `python-page` smoke trial used 40,839 tokens directly
and 66,352 through Orquesta. The historical direct session ran on Opus. Sonnet
implemented and reviewed the Orquesta change. Both passed independent grading.
The implementation used 42,477 tokens. The review used 23,875, including 12,396
on its second model request after reading files that appeared in the patch.
Subtracting that request projects 53,956 tokens. The later campaigns contain
their own measured controls. [Historical data](results/claude-smoke.json)

## Matched campaigns

The runner launched each arm from the same Git commit with the same brief,
required checks, 100-second budget and allowance for one retry. Arm order rotated
across repetitions. Claude Code 2.1.339 used Sonnet 5.5 with medium effort for
edits and Opus 5.5 with high effort for both review routes. Tokens include
uncached input, cache reads, cache writes and output across every attempt.
The denominator is the count of changes that Orquesta accepted and the
independent grader confirmed. Times are launcher wall times for accepted changes.
The independent grading time is available separately.

| Calibration | Arm | Tokens / accepted | p50 (s) | p95 (s) | Accepted | Escaped defects |
|---|---|---:|---:|---:|---:|---:|
| Initial review | Direct | 41,526 | 12.78 | 13.79 | 3/3 | 0 |
| Initial review | Full | 74,692 | 22.09 | 24.17 | 3/3 | 0 |
| Initial review | Compact | 72,235 | 30.38 | 43.34 | 3/3 | 0 |
| Refined review | Direct | 41,570 | 13.22 | 13.23 | 3/3 | 0 |
| Refined review | Full | 74,836 | 23.41 | 23.84 | 3/3 | 0 |
| Refined review | Compact | 48,948 | 22.32 | 22.44 | 3/3 | 0 |
| Focused implementation | Direct | 41,542 | 12.98 | 13.44 | 3/3 | 0 |
| Focused implementation | Full | 70,283 | 22.91 | 23.28 | 3/3 | 0 |
| Focused implementation | Focused | 52,176 | 20.84 | 28.36 | 3/3 | 0 |

The first compact prompt fell back twice. A trace shows tool-call text in a
response from the tool-free pass. The refined stage uses a standalone review
prompt that tells the model how to request context. All three refined reviews
completed in one model request each. Opus review averaged 6,635 tokens, down
from 32,494 for full review in the same campaign. The Sonnet implementations
averaged 42,313 and 42,342 tokens, respectively. [Initial review data](results/claude-python-review-calibration.json)

Focused implementation averaged 37,651 tokens for Sonnet, 11.2% below its
matched full-workflow implementation average of 42,380. One review requested
additional context and used full review. Compact had the lowest total tokens
per accepted change in calibration and went forward to the reserved cases.
All calibration arms passed the independent grader on the first attempt.
[Refined review data](results/claude-python-compact-calibration.json) · [Focused implementation data](results/claude-python-focused-calibration.json)

The initial launcher and runner revision was `5c47d96`. Its saved Claude
transcripts supplied distinct request counts and observed effort. Their per-model
token sums matched the original JSON results for every attempt. The refined
launcher records these observations when the session ends.

## Reserved cases

Fifteen matched trials covered five Python tasks. Twelve variant runs used
compact review. Three used full review because the task added a source file.
All attempts recorded the pinned models and efforts. No arm needed a retry or
timed out.

The `python-quantity` brief was ambiguous about strings that parse to zero.
The original grader counted seven rejections for `"00"` across the three arms.
We replayed all 45 saved patches, verified their Git trees and receipts, and
regraded the nine quantity patches with that assertion omitted. Every quantity
patch then passed. The results retain both readings and the fixture now states
the positive-value requirement explicitly.

| Grading | Arm | Tokens / accepted | p50 (s) | p95 (s) | Accepted | Escaped defects |
|---|---|---:|---:|---:|---:|---:|
| Original | Direct | 48,873 | 13.83 | 16.69 | 13/15 | 2 |
| Original | Full | 92,323 | 22.60 | 27.58 | 12/15 | 3 |
| Original | Compact | 63,286 | 19.96 | 27.14 | 13/15 | 2 |
| Adjusted | Direct | 42,356 | 13.86 | 16.69 | 15/15 | 0 |
| Adjusted | Full | 73,858 | 22.91 | 31.50 | 15/15 | 0 |
| Adjusted | Compact | 54,848 | 20.09 | 28.18 | 15/15 | 0 |

Compact reduced tokens per accepted change by **25.7%** against full review
under adjusted grading. The paired 95% interval was **21.7% to 30.3%**,
resampling by case. The original grading yielded **31.5%** savings with a
95% interval of **23.7% to 49.7%**. The direct route used fewer tokens and
had a lower median duration. The existing release gate did not qualify the
variant. Since 3.0.0-rc.5 compact is the default by the maintainer's decision,
and every review records its mode and reason for measurement. Changes in
other languages, project guidance and new files have not been measured.
[Saved holdout trials](results/claude-python-holdout.json) · [Regrade and paired intervals](results/claude-python-holdout-regrade.json)

One additional trial used the clarified quantity brief at `571b5c6`.
All three arms passed its grader. Direct used 41,902 tokens, full used 79,627,
and compact used 49,081. Run the reserved-case command with `--case
python-quantity --runs 1` at that revision to reproduce the check.
[Clarified quantity trial](results/claude-python-quantity-clarified.json)

## Provider independence

The Codex package ran the pagination smoke task with Luna for exploration,
Sol for the edit and retry, and Astra for independent review. Its required
tests and the external grader passed. Astra blocked both runs on edge cases
outside that grader. In the second run it flagged the truth-value test on a
slice, which can discard a valid page or raise for array inputs. The package
also resolved a visual query to Terra. The Claude variants are available
through the Claude launcher. [Codex role diagnostic](results/codex-role-smoke.json)

## Research and pilot

Aider already builds a repository map under a token budget. Superpowers passes
requirements, a Git diff and reported tests to an independent reviewer.
Orquesta can add evidence of what a particular test catches and report the
cost of a change that passed independent grading. [Aider repository map](https://aider.chat/docs/repomap.html) · [Superpowers reviewer flow](https://github.com/obra/superpowers/blob/main/skills/subagent-driven-development/SKILL.md)

The mutation pilot reconstructs an accepted tree, uses Python tracing to find
the tests that visit a changed boundary, and changes one operator in a temporary
copy. It records which tests react and whether the independent grader rejects
the mutant. For a larger pilot, coverage.py contexts can collect per-test
coverage and mutmut can generate function-level mutations. [Coverage.py contexts](https://coverage.readthedocs.io/en/latest/contexts.html) · [mutmut](https://mutmut.readthedocs.io/en/latest/)

On the saved pagination patch, changing `value < 1` to `value <= 1` caused
`test_pages_start_at_one` to error and the independent grader to reject the
mutant. The probe took **0.177 seconds**. Opus accepted the original patch in
both independent replays. The review used **6,719 tokens** with the checks and
**7,018** with the added mutation evidence. The pair demonstrates that a
reviewer can receive a concrete test witness tied to the exact Git tree.
[Mutation pilot data](results/claude-python-mutation-pilot.json)

A second experiment could export the patch digest and verified checks in an
in-toto statement. The first acceptance test would verify it from a clean
clone and detect a modified patch. [in-toto Statement v1](https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md)

## Reproduce

Use the commands in the [benchmark guide](README.md#claude-python-experiment)
from a clean checkout at the revision saved in each results file. For the
initial run, use `5c47d96`. For refined review and focused implementation, use
`664f5c7`. That revision also contains the reserved fixtures as measured.
Use a separate output file for each campaign.

```sh
python3 scripts/benchmark.py --launcher plugin/bin/orquesta \
  --variant compact --split holdout --runs 3 --budget 100 --retries 1 \
  --implement-model claude-sonnet-5-5 --review-model claude-opus-5-5 \
  --save-patches --results dist/claude-python-holdout.json
```

Read or replay the published results from this branch.

```sh
plugin/bin/orquesta benchmark benchmark/results/claude-python-holdout.json --json
python3 scripts/replay_python_benchmark.py benchmark/results/claude-python-holdout.json \
  dist/claude-python-holdout-regrade.json --quantity-sensitivity

python3 scripts/mutation_pilot.py benchmark/results/claude-python-review-calibration.json \
  --trial 152d5900-5f0d-41ea-a9f9-343d0822ef28 --path pages.py --line 3 \
  --compare-reviews --output dist/claude-python-mutation-pilot.json
```
