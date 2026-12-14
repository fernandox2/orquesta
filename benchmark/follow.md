# Following a pull request after a context switch

The offline replay measures whether the CLI recovers the right next action for the current head. A separate crossover study measures how long developers take to reach that decision. All ten histories in [the fixture](follow-histories.json) are synthetic. They contain two observations each, including new commits, failed or incomplete checks, reviews, a merge conflict, a merged PR, and loss of access.

At the 3.0.0-rc.7 tag, the offline replay passed all ten histories. Each decision matched the expected head SHA and freshness. Human timing and accuracy await the developer study.

## Reproduce the decision check

```sh
python3 scripts/benchmark_follow.py
```

The runner creates a temporary Git repository for each history, puts a fixture `gh` on its PATH, and invokes `orquesta follow <number> --once` followed by `orquesta resume --json` against the second observation. It checks the decision, full head SHA, freshness, head transition and, where applicable, the named blocking check. Exit code zero requires every history to pass. Use `--launcher dist/codex/orquesta-codex/bin/orquesta` for a built Codex package, or the corresponding `.cmd` launcher on Windows. The test uses no GitHub account or model service. Both commands are [experimental](../docs/experimental.md); the runner sets `ORQUESTA_EXPERIMENTAL=1`, and running them by hand needs that or `git config orquesta.experimental true`.

## Run the developer study

Recruit three developers who use GitHub PRs. Use anonymous IDs P1–P3. Freeze the fixture, launcher revision, and scoring rule before the first trial. Give everyone the same practice example outside the corpus and explain the response vocabulary below. Allow the same copy/paste tools in both arms.

```sh
python3 scripts/benchmark_follow.py --template /tmp/follow-observations.csv
python3 scripts/benchmark_follow.py --card H01 usual
python3 scripts/benchmark_follow.py --score /tmp/follow-observations.csv
```

The template assigns every participant all ten histories, five in each arm. It rotates starting cases and crosses arms within each history across people. Follow the assigned order. Show each developer only their current card. The usual arm supplies the two ordinary GitHub CLI observations; the resume arm shows the actual output of Orquesta for the same two observations. This comparison measures reading and deciding from supplied evidence. Testing a team's usual browser workflow or the time needed to collect those observations requires a separate field study.

Start the timer when the card is visible and stop when the developer submits the next action, full SHA and freshness. Exclude stimulus preparation and CLI startup in both arms. Ask for the last observed decision and SHA, plus `fresh=false`, if the second observation is unavailable. Use the same response choices in both arms: `waiting-checks`, `failed`, `unknown-checks`, `changes-requested`, `conflict`, `waiting-approval`, `waiting-merge`, `goal-met`, `merged`, `closed`, `blocked`, `draft`. Permit an explicit `unsure` answer for unknown decisions or SHAs. Record one row per trial in the generated CSV, using elapsed seconds and `true` or `false` for freshness. Avoid coaching and hold feedback until all ten trials are complete.

The scorer requires one final answer for each of the 30 assigned observations. All three fields must match for a correct decision. An incorrect answer, including `unsure`, leaves that trial unresolved. Three participants put two people in one arm and one person in the other for each history. For the comparison, each history contributes the same total weight to each arm. A sole response has weight two and a pair of responses has weight one each. Sort these 20 weighted observations in each arm by time to a correct decision, ranking unresolved trials after all completed decisions. Average the 10th and 11th times for the median. If either middle time is unresolved, a median and percentage reduction cannot be established.

The pilot target requires a **30% reduction in median time to a correct decision**, equal or better accuracy with resume, and **zero misattributed SHAs in the resume arm**. Check accuracy both as a raw count and giving each history equal weight. A misattribution includes giving a different SHA or presenting a cached SHA as freshly observed. An explicit `unsure` for the SHA is an incorrect answer without an attribution. Report both medians, correct decisions out of 15, history-balanced accuracy, attribution errors, and individual timings. Three participants support a pilot decision. A broader productivity claim needs replication. Human timings and accuracy are pending until participants complete the study.
