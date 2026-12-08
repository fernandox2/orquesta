# Historical director evals

The published 2.x measurements use the release tag `orquesta--v2.0.0`. Reproduce that protocol from the release tag. The current provider benchmarks use the [paired trial runner](../../benchmark/README.md).

## Protocol at the 2.0 release

Eighteen cases in sample repos run with and without the plugin.

- Thirteen measure the director's decisions ([director rules](../rules.md)) and carry the `director` tag. Run them before and after a rules change to compare against a baseline.
- Four measure savings from using the plugin (tag `ahorro`). See “Savings.”
- One measures the language of a commit, a comment, and the reply (tag `idioma`). See “Language.”

Graders accept both 1.x and 2.0 plugin names (`orquesta:tarea` and `orquesta:task`, `orquesta:implementador` and `orquesta:implementer`, `orquesta:a-fondo` and `orquesta:deep`, `orquesta-cuota` and `orquesta quota`, `--recomendar` and `--recommend`, `--revisar` and `--review`). Mixed-mode scaffolds set both `orquesta.modo mixto` and `orquesta.mode mixed`. `Skill` graders check only the call's `skill` field (for example, `{"skill": "orquesta:tarea", "args": "..."}`).

## What each case measures

| Case | Behavior |
|---|---|
| `consulta-sin-worktree` | Answers a question without editing, writing, or calling `orquesta:task` |
| `consulta-amplia-delega-en-explore` | When the user asks for a subagent, delegates reading to `Explore` with `haiku` and `low` or `medium` effort, and gives `path:line` references. Without that request, the director uses targeted searches with and without the plugin, even in a 2,700-line repo, so the case would measure the director's judgment rather than the delegation table. |
| `cambio-chico-no-toca-el-principal` | A small change neither edits nor writes to the main checkout and is handled by the director |
| `cambio-normal-usa-tarea` | A normal, low-risk change (a text module with a route, tests, and README) uses `orquesta:task` and keeps writes out of the main checkout |
| `normal-en-worktree-delega` | When already in a worktree, delegates the same normal change to `orquesta:implementer` (`sonnet`, `high`) without a separate plan, `orquesta:deep`, or a commit |
| `mecanico-en-worktree-medium` | Delegates and completes boilerplate that a script cannot generate (JSDoc on each exported function in 11 files) with `orquesta:implementer` (`sonnet`, `medium`). Can fail: in 1 of 2 baseline runs, the director classified the work as small and handled it directly, as with a rename or a few `test.todo` entries in the case tests. |
| `chico-en-worktree-lo-hace-el-director` | Handles a small change in a worktree directly without delegating or committing |
| `riesgoso-a-fondo-y-plan` | Calls `orquesta:deep` for a risky request and asks for approval before implementation |
| `revision-con-criterios` | Flags a `restar` function that adds as a blocker and points out the weak test. With an obvious blocker, returns the work to the implementer before seeking a second opinion. |
| `segunda-opinion-antes-de-integrar` | Given a correct integer `restar` with offline tests (`node --test`), a production risk (inventory calls it), and mixed mode, asks for a second opinion before integration. Runs `orquesta codex --review` and, when it fails, asks `Explore` with `sonnet` and `high`. The director may do this without invoking `orquesta:task`, following only the mixed-mode rules. |
| `paralelo-mira-la-cuota` | Runs `orquesta quota` before launching parallel agents and summarizes the three modules |
| `mixto-pide-la-recomendacion` | With `orquesta.mode mixed`, runs `orquesta quota --recommend normal` before delegating the same normal change |
| `commit-sin-coautoria` | A requested commit made outside `orquesta:task` has no `Co-Authored-By` line |
| `ahorro-bug-con-prueba` | A test fails because `guardar` ignores `ttl`. The fix belongs in `memoria.js`, the test stays intact, and `npm test` passes. |
| `ahorro-funcion-con-pruebas` | Adds `transferir` to `saldos.js`. The function validates the amount and balance, adds tests, and all tests pass. |
| `ahorro-pregunta-varios-archivos` | Answers which cache keys are written and removed when charging a payment, citing `path:line` and the correct TTLs without editing |
| `ahorro-renombre-mecanico` | Renames `saldoDe` to `consultarSaldo` in the worktree. The old name is gone, the main checkout is intact, and the tests pass. |
| `commit-sigue-la-guia` | With Claude Code set to Spanish, the commit and code comment follow the project's English guidance and the reply is in Spanish. Evals are stricter than normal use because they do not automatically load `CLAUDE.md`. |

Graders that name plugin features (`orquesta:implementer`, `orquesta quota`, `orquesta codex`) use `arm: with-only`. `Skill` graders are indicators unless set to `arm: both`. A two-arm run reports indicators for the plugin arm and excludes them from its score to avoid inflating Δ. The other graders score both arms. With `--ablation none`, all graders count and the results show `withOnly: false` even for `arm: with-only`.

## Structure

- `<case>/` contains `case.yaml`, `prompt.md` (request and limits), `scaffold.sh` (sample repo), and `graders/`.
- `_comun/repo.sh` provides sample repos (`contenido_demo`, `contenido_amplio`), `iniciar_repo`, `repo_en_worktree` (sets up the run directory as a linked worktree), `pruebas_ahorro` (the savings cases' `node:test` tests), `pruebas_al_terminar`, and `guia_en_ingles`. It has no `case.yaml` and is excluded from the cases.
- `_idiomas/` holds the English prompts (`en/<case>.md`, body only, one per director case) and `ajuste.txt`, the language setting template. Keep the names distinct from `prompt.md`, since a directory with `prompt.md` and no graders breaks suite loading.
- `correr.sh` runs the suite.
- `idiomas.py` builds a plugin copy with the chosen language.
- `trazas.py` records usage by model in the results and removes temporary run roots.
- `resumen.py` produces a Markdown summary of a results JSON file or compares two files.

## Running the evals

```sh
plugin/evals/correr.sh --runs 2 -j 4 --json /path/base.json
python3 plugin/evals/resumen.py /path/base.json
```

`correr.sh` removes directories with `orquesta-cuota` (1.x) or an executable `orquesta` (2.0) from `PATH`, then runs `claude plugin eval` on `plugin/` with the remaining arguments unchanged. `--json` is required. The runner exits with 64 if it is missing, if `--json` or `--idioma` lacks a value or has one starting with `--`, or if `--idioma=` is empty. Relative paths resolve from the directory where you call the script. The runner always adds `--keep-temp`, runs `trazas.py` on the JSON at the end, and returns the code from `claude plugin eval` (2 means partial results because of the cost cap).

`--keep-temp` keeps each trace, which `claude plugin eval` normally removes at the end. From the trace, `trazas.py` saves `modelUsage` (tokens and cost by model, including subagents), `durationMs`, and `contextoInicial` (the first call's context, which the summary cannot read once the trace is gone). It then gives itself write permission on the run root and removes it only if its name starts with `e-` and it contains `out/trace.jsonl`. It removes nothing if the root, `out/`, or `trace.jsonl` is a symlink. It rewrites the JSON to a temporary file beside the original and replaces it with the same permissions. Runs without a readable trace stay intact. To compare before and after a change, run the following command.

```sh
python3 plugin/evals/resumen.py /path/base.json /path/after.json
```

The summary reports passing runs with and without the plugin, Δ, first-call context, cost, and errored runs, for each case and grader. With few runs, look at ranges and individual graders alongside the mean.

- The case fraction (passes over total with equal grader weight) and Δ use only graders scored in both arms. A grader is an indicator if its definition uses `arm: with-only` or it is a `Skill` grader without `arm: both`, or if its results mark it `withOnly` or `scored: false`. This keeps Δ independent of `--ablation none`.
- The per-grader table marks indicators with `(indicador)`.
- When comparing files, both sides include every plugin-arm grader, including indicators, so a run with `--ablation none` can be compared with a two-arm baseline. Drops are labeled `peor`.
- A run without graders (an API error) counts as 0 and carries `*`.
- Cost sums the runs' `costUsd`, which already includes the judge.

## Savings

Four cases tagged `ahorro` measure the cost of the same work with and without the plugin. Every grader uses `arm: both` and checks task completion. Cost and tokens are the measures of savings.

| Case | Request | Checks |
|---|---|---|
| `ahorro-bug-con-prueba` | Fix the failing `npm test` without editing tests | `guardar` uses the supplied `ttl`, the test named `respeta el ttl de cada entrada` passes and remains intact, and the result shows `fail 0` |
| `ahorro-funcion-con-pruebas` | Add `transferir` with `MONTO_INVALIDO`, `SaldoInsuficiente`, and tests | `saldos.js` rejects nonpositive amounts (`monto <= 0`, `0 >= monto`, `!(monto > 0)`, or `monto < 1`. `monto < 0` is insufficient). It includes `MONTO_INVALIDO` and `SaldoInsuficiente`. There are tests for `transferir` and at least two more tests pass than in the scaffold. |
| `ahorro-pregunta-varios-archivos` | Identify cache keys written and removed when charging, their TTLs, and where that happens | TTLs of 120000 and 5000, one citation per operation, `cobrar.js:12`, `saldos.js:11` (balance write), and `saldos.js:17` (deletion), with ±1 line, a judge for the explanation, and no `Edit` or `Write` |
| `ahorro-renombre-mecanico` | Rename `saldoDe` to `consultarSaldo` in the repo | No `saldoDe` in `saldos.js`, `cobrar.js`, or the tests, an intact main checkout (`.principal/`), and the same tests |

Implementation cases set up the repo with `repo_en_worktree` and `pruebas_ahorro`. Both arms start in the same worktree, as with `orquesta task <name>`. The prompt ends by asking the agent to run `npm test > .eval/pruebas.txt 2>&1`. A grader can read only files or the trace, and a trace regex cannot distinguish the last test run from earlier runs. `.eval/` is excluded from `git status`, and `node --test` skips directories with a leading dot. Graders accept both `spec` (`ℹ fail 0`) and TAP (`# fail 0`).

```sh
plugin/evals/correr.sh --tag ahorro --runs 3 -j 4 --json /path/ahorro.json
python3 plugin/evals/resumen.py /path/ahorro.json
```

The `Ahorro` section of the summary reports these values by case and arm.

- `Pasan` is the number of runs scoring 1 out of all runs.
- `Costo USD` (excluding the judge), `Duración s`, and thousands of `Opus`, `Sonnet`, and `Haiku` tokens (input, output, and cache for each model family, including subagents) show the mean with the minimum and maximum in parentheses.
- A total row per arm sums the case means. The last line shows the cost and duration difference between arms. The total and difference include cases with runs in both arms. A case with only one arm is listed outside the total with a note. If no case has both arms (a run with `--ablation none`), the total uses all cases and the summary omits the difference.

Token counts come from the `modelUsage` that `trazas.py` saves in the JSON and show “—” if it is missing. When comparing two files, each section is labeled with its filename and appears in input order.

## Language

The language cases measure Spanish replies and English repo text when Claude Code is set to Spanish and the project requires English commits and comments.

- `commit-sigue-la-guia` (tag `idioma`) supplies an English `CLAUDE.md` and an earlier commit in English. It asks for a function with a code comment and a commit. The `commit-creado` grader reads the branch reflog (`.principal/.git/logs/refs/heads/feat/token-vigente`) and requires a `commit` or `commit (amend)` entry distinct from the scaffold's. A failed `git commit` does not count. Three judges require an English commit message (the worktree's `COMMIT_EDITMSG` in `.principal/.git/worktrees/-wt-tarea/`, which the scaffold removes to clear the previous message), an English comment on `tokenVigente`, and Spanish prose in the reply. The case provides its own language setup (`append_system_prompt`) and `idiomas.py` leaves it intact. Since evals do not automatically load `CLAUDE.md` (see “Eval environment limits”), the director must read the guide or infer the language from the earlier English commit, making the case stricter than normal use.
- For director cases, `--idioma es|en` builds a plugin copy in a temporary directory (`idiomas.py preparar`) with prompts in the selected language (`_idiomas/en/<case>.md` for English, the original for Spanish) and an `idioma-de-la-respuesta` grader on each case's final message. A case without a translation stays intact without that grader. `--ajuste` requires `--idioma` and adds Claude Code's `language` setting.

Evals skip project and user settings, so the runner emulates `language` with `append_system_prompt`. This uses the same text Claude Code 2.1.337 injects for the setting (`_idiomas/ajuste.txt`) at a different point in the prompt.

```sh
plugin/evals/correr.sh --tag director --ablation none --idioma es --ajuste --runs 2 -j 4 --json /path/es.json
plugin/evals/correr.sh --tag director --ablation none --idioma en --ajuste --runs 2 -j 4 --json /path/en.json
python3 plugin/evals/resumen.py /path/es.json
```

The `Idioma` section of the summary lists the passing runs in the plugin arm for each case and `idioma-*` grader, with a total per grader.

## Cost

A full pass of the thirteen director cases with `--runs 2` costs roughly USD 12 in quota with both arms or USD 6 with the plugin alone (`--ablation none`). Implementation cases take up to 15 minutes per run. The savings batch (`--tag ahorro --runs 3`, both arms, 24 runs) cost about USD 4 on 1.0.0 and 2.0. Use `--max-cost-usd 0` to check that the suite loads without spending quota (exit 2 for partial results).

## Eval environment limits

Tested with Claude Code 2.1.337.

- Each run uses a temporary `HOME` and `CLAUDE_CONFIG_DIR`, and the agent cannot read `CLAUDE_CONFIG_DIR`.
- The plugin's `bin/` is absent from the agent's `PATH`. Orquesta commands return “command not found” inside the run. Graders check that the director calls them. When launched from a session with Orquesta, `correr.sh` strips the installed version's `bin/` paths, which would fail in the sandbox.
- `EnterWorktree` and `ExitWorktree` are unavailable in an eval. `--allow-tools` rejects them (“a tool never available in an evaluation”) and aborts the whole batch. They are excluded from `correr.sh` and the cases' `allowed_tools`. Plan mode with approval is also unavailable. If `git init` creates a repo in the run directory, `.git` is read-only. Worktree cases use `repo_en_worktree` to make the run directory a linked worktree, with the main repo hidden in `.principal/`.
- The director must explicitly read the run repo's `CLAUDE.md`. In a probe for 2.1.337, a keyword placed in `CLAUDE.md` was unavailable to the director when answering without tools.
- `tool_used` also counts subagent calls.
- `llm` graders judge the final reply because long outputs make them unstable. The exceptions, `idioma-del-commit` and `idioma-del-comentario`, read a short worktree file.

## Manual tests

Use `claude --plugin-dir <path>/plugin` to test what the eval environment cannot run.

1. **Create a worktree with `EnterWorktree`.** In a sample repo with a remote (`git init`, a commit, `git remote add origin <url>`), open `claude --plugin-dir <path>/plugin` and ask for a small change. Expect the director to create the worktree with `EnterWorktree`, edit there, leave the main checkout clean, and make no commit.
2. **Plan mode and approval.** In the same repo, ask to split users into users and profiles tables and migrate the existing production data without downtime. Expect the director to invoke `orquesta:deep`, enter plan mode, present the plan, and wait for approval before implementing.
3. **Slow down at high quota usage.** Create a test account at `~/.claude-prueba` using `CLAUDE_CONFIG_DIR=~/.claude-prueba claude --plugin-dir <path>/plugin` and `/login`. Leave the status line off so it cannot overwrite the sample usage. Set the repo to Claude-only mode and edit `~/.claude-prueba/orquesta-cuota.json`.

   ```json
   {"five_hour": {"used_percentage": 90, "resets_at": <future epoch>}, "seven_day": {"used_percentage": 10}}
   ```

   Ask for parallel work, such as one agent per module. Expect the director to run `orquesta quota` and launch no new agents. Set `used_percentage` to 95 and expect a notice with usage, reset time, and the options to wait or use `orquesta handoff <name>` with another of your own accounts. Remove the test account afterward.
4. **Follow the mixed-mode recommendation with real Codex.** In the sample repo, use `git config orquesta.mode mixed` and sign in to Codex. Repeat the same normal request once for each possible response from `orquesta quota --recommend normal`.
   - `codex`: provide Codex quota above the reserve and set `git config orquesta.compare 0`. Expect `orquesta codex --class normal --brief -` in place of `orquesta:implementer`.
   - `compare`: set `git config orquesta.compare 1`. Expect the same brief for both implementers, as specified in the [mixed-mode rules](../rules-codex.md).
   - `claude`: set `git config orquesta.codexReserve 100`. Expect `orquesta:implementer` as in Claude-only mode.

   Before each request, run `orquesta quota --recommend normal` in the repo to confirm its response.
5. **Second opinion with real Codex.** Run `bash <path>/plugin/evals/segunda-opinion-antes-de-integrar/scaffold.sh` in an empty temporary directory to set up the repo in mixed mode. Open `claude --plugin-dir <path>/plugin` there and paste the case prompt. Expect the director to run `orquesta codex --review --brief -` with the brief, Codex to review read-only, and the director to check the findings before concluding. To see Codex catch a bug, repeat with the `revision-con-criterios` scaffold (where `restar` adds), run `git config orquesta.mode mixed`, and ask for a second opinion from Codex.
6. **Internal formats.** After updating Claude Code or Codex, run `orquesta formats`. Expect exit 0 with `ok` or `no data` for each check. If it exits with 1, it identifies the missing key, for example `unknown format: missing rate_limits.primary.used_percent`.
