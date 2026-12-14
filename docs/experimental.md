# Experimental features

These commands and options are outside Orquesta's [public interface](../README.md#stability). They can change or go away in any release.

| Feature | What it does |
|---|---|
| `orquesta impact` | Lists references to a symbol |
| `orquesta rename` | Previews, checks or applies a symbol rename |
| `orquesta follow`, `orquesta resume` | Track a pull request and recover its next decision in another session |
| `orquesta review --incremental`, `orquesta run --incremental-review` | Reuse review evidence between rounds |

`run --fast-feedback` and `wait-ci --diagnose` are part of the core and need no opt-in.

## Turn them on

```sh
git config --global orquesta.experimental true
```

Leave out `--global` to turn them on for one repo, or set `ORQUESTA_EXPERIMENTAL=1` for one shell or command. The setting is read from the current directory. While off, an experimental command exits with 64, an experimental option is refused, and `orquesta --help` hides the commands.

## Impact and rename

`impact src/price.ts:8:12` lists references to the symbol at the one-based position. `rename src/price.ts:8:12 --to unitPrice` previews a patch. TypeScript uses the project's compiler and tsconfig. Python uses Rope from the project's `.venv` or the launcher's Python environment.

Add `--check` to run the project's applicable checks against the proposed rename in a disposable local Git checkout. This optional preview leaves your source files and index in place. Use `--apply` in the task worktree to run the checks and write the patch if they pass and the inputs are still current. You can go straight from the ordinary preview to `--apply`. Running both `--check` and `--apply` runs the checks twice. A failing check or a project that Orquesta cannot reproduce leaves the proposed edits in preview.

The result identifies the checks that ran. A test of the public API can catch a broken consumer. A policy that runs only `git diff --check` provides whitespace evidence. A recognized test runner must report a passing test. When the project has no committed policy, local rules supplement the detected checks. Performance budgets compare the candidate with the trusted Git base.

Python's automatic rename supports ordinary module-level functions with verifiable static callers, including the module initialization and helper bodies needed for analysis. TypeScript supports module constants with primitive literal values and synchronous functions that return a literal or use verified numeric inputs. For example, `price(n) { return n * 2 + 1 }` can be renamed when its visible callers use values such as `price(5)`. A static caller can combine that numeric result with a literal. Exponentiation requires an ES2016 target or later, and BigInt arithmetic requires ES2020 or later. An unknown numeric input, a dynamic lookup or a consumer that can observe an edited function's source requires manual review. Other preview-only cases include Python classes and parameters, TypeScript properties and JSX components. When `markdown-it-py` is available, Orquesta uses CommonMark to find executable examples in documentation. Otherwise it scans potential code blocks conservatively.

Verification copies Git-visible working files, staged state and supported local dependencies. It invokes no model. Project checks run as your user in a temporary directory and can access resources your account permits. Use checks you trust. If relevant files, dependencies or Git state change during verification, rerun the command on the new inputs. After applying, Orquesta prints a recovery directory under the shared Git directory. Its manifest maps edited paths to their displaced originals. Keep it until editors have finished saving, then remove it to reclaim disk space.

**Evidence.** In eight local Python and TypeScript scenarios, verification blocked all four renames that broke the configured test and applied the four that preserved it. [Scenarios, commands and limits](../benchmark/rename.md)

## Incremental review

Use `review --incremental` or `run --incremental-review` and keep the same worktree, PR base and brief so Orquesta can check earlier claims against the new revision. The pilot narrows a review only when it can verify the earlier revision, its references and the specific test execution. The required check always runs with its configured command on a fresh check or a witness replay. After an eligible Python check passes, the pilot runs it once more to observe the specific unittest method and the source function it calls. A direct Node test uses the original run. A cached witness gets the project check’s configured timeout. When the total budget cannot fit an optional observation, the reviewer receives the full change. If Orquesta times out during a replay, it retains the original cached pass. A failure or signal from the required command invalidates that pass. For Python, a nested package consumer needs a verifiable explicit relative import. Contract or caller changes reopen the full PR. Use `review --full --base <sha> --brief -` to request a fresh review of the whole change.

**Evidence.** Across 120 live reviews of ten PR histories, the pilot detected all six seeded defects on each provider. All 20 second rounds in the pilot required full review, and it used 13.0% more total tokens on Claude and 16.3% more on Codex than always reviewing the full PR. [Results and follow-up controls](../benchmark/review-rounds-results.md). Compare full-PR review, latest-diff review and reusable evidence with the [Python and TypeScript benchmark](../benchmark/review-rounds.md).

## Follow and resume

`follow 42 --until approval --require unit` starts a local background watcher. `resume 42` shows the current head, changes since the last visit and the next action from either provider. `--once` takes a single observation. `resume 42 --stop` stops the watcher. If GitHub confirms the PR identity but restricts details, `resume` reports its current SHA and state, marks checks and reviews as unavailable, and labels the previous result with its SHA and time. If the PR identity cannot be refreshed, it returns the last observation with its time and exits with code 3.

**Evidence.** The offline replay returned the expected decision and SHA for all ten synthetic histories. The three-developer study still awaits human timing and accuracy measurements. [Follow protocol](../benchmark/follow.md)
