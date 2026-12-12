# Independent review rounds in Python and TypeScript

One live run per provider covered five TypeScript and five Python PR histories at `706cc3a`. Every provider reviewed two revisions with each of three strategies, for 120 review invocations. Four final heads satisfied the runtime oracle and six contained seeded defects. The candidate kept the review independent and recorded reasons for expanding its scope.

The evidence strategy expanded all 20 second rounds to a full review. It consumed 13.0% more total tokens than full review on Claude and 16.3% more on Codex. The latest-diff strategy found all six seeded defects on each provider in this sample.

## Cost and quality

| Provider | Strategy | Accepted final heads of 4 | Defects identified of 6 | Escaped approvals | Review errors | Total tokens | Tokens per accepted final head |
|---|---|---:|---:|---:|---:|---:|---:|
| Claude | Full PR | 3 | 5 | 0 | 1 | 689,632 | 229,877 |
| Claude | Latest diff | 4 | 6 | 0 | 0 | 706,249 | 176,562 |
| Claude | Reusable evidence | 4 | 6 | 0 | 0 | 779,012 | 194,753 |
| Codex | Full PR | 4 | 6 | 0 | 0 | 1,028,143 | 257,036 |
| Codex | Latest diff | 4 | 6 | 0 | 0 | 1,006,243 | 251,561 |
| Codex | Reusable evidence | 4 | 6 | 0 | 0 | 1,195,706 | 298,926 |

Token counts include input, cache reads, cache writes and output from both rounds, including unsuccessful work. The denominator counts independently accepted final heads. A difference in acceptance changes that ratio, even when the candidate spends more tokens overall. The scored files include per-case misses, false blocks, invalidations and model identity.

| Provider | Language | Full PR tokens per acceptance | Latest diff | Reusable evidence | Scoped second rounds of 5 |
|---|---|---:|---:|---:|---:|
| Claude | TypeScript | 173,361 | 170,969 | 202,260 | 0 |
| Claude | Python | 342,910 | 182,156 | 187,246 | 0 |
| Codex | TypeScript | 257,677 | 255,548 | 311,690 | 0 |
| Codex | Python | 256,394 | 247,574 | 286,163 | 0 |

## What happened in the evidence arm

- **Claude** bound 10/10 second rounds to the prior receipt, confirmed 8/8 expected invalidations, and used a reduced review scope in 0/10 second rounds. The recorded reasons were `unknown-dependencies` (10).
- **Codex** bound 10/10 second rounds to the prior receipt, confirmed 8/8 expected invalidations, and used a reduced review scope in 0/10 second rounds. The recorded reasons were `missing-witness` (6), `unknown-dependencies` (3), `witness-context-unavailable` (1).

The 20% savings criterion for enabling incremental review remains unqualified. The measured candidate allowed the two test-only histories to narrow when the reviewer linked the implementation, caller and executed test. Later product revisions keep these alias and reexport cases at full scope and add two direct-import controls to the default corpus. Missing links required a full independent review. The plugin exposes evidence reuse as an explicit pilot.

## Reproduction and scope

The [result archive](results/review-rounds-2026-12-12.zip) contains the original CLI observations, blinded adjudications, rescored reports and subsequent native smoke checks. Its SHA-256 is `60666c93b69e224eb923c9f19582ee1215ce63786035a0d9b0a49ed4dfafbb84`. The reports record fixture and package hashes, Git revisions, CLI and model IDs. Follow the [measurement and adjudication protocol](review-rounds.md) to inspect or repeat a run.

We used Claude Code 2.1.346 with `claude-opus-5-5` and Codex CLI 0.177.3 with `gpt-6.3-astra` on macOS. An independent AI assessor for each provider checked candidate findings against the oracle using blinded cards. A reported detection required a real source location and a cause that explained an observed failure. Human participants did not grade this sample.

Calibration used a separate set of runs before the measured candidate was frozen. Among completed calibration pairs, 54 native review invocations were recorded. Calibration used additional quota and is excluded from the 120-run comparison. Interrupted partial pairs may also have consumed quota.

The measured candidate predates subsequent hardening of test execution evidence and concurrent edits. The two native smoke checks on `d650c2f` reran both review rounds for the TypeScript control on Claude and the Python control on Codex. In a [second native check](results/review-rounds-native-followup.json) at `55f92db`, Codex verified the Python control’s evidence and reduced the scope of its second review. Claude required full review on the TypeScript control. These four additional invocations establish that the pilot can reduce scope in practice. They provide no paired estimate of token savings. The [follow study](follow.md) covers developer decision time and still requires three participants.
