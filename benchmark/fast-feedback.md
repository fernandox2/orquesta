# Focused tests in a managed retry

All 24 measured runs completed through the public CLI. Each ran `orquesta run --retries 1` with the same brief, a failing first implementation and a corrected retry. One arm added `--fast-feedback`. Each run used a fresh checkout. Both arms verified the corrected change with the same required project check and obtained one independent review from the same simulated provider. The focused arm had to report a failing diagnostic on the first attempt and a passing diagnostic on the second. The runner rejects trials that deviate from this sequence.

## Observed time

The table reports median wall-clock seconds across three repetitions per arm, from CLI invocation to its accepted result. Arm order alternated. The ranges contain the minimum and maximum of the three measurements. Preparing the checkout and inspecting the final metrics are outside the timer.

| Suite on macOS | Full, median (range) | Focused, median (range) | Time change |
|---|---:|---:|---:|
| TypeScript, 78 tests across 9 files | 8.423 (8.357–8.424) | 5.859 (5.835–5.947) | −30.4% |
| Same TypeScript change, related file only, 11 tests | 2.422 (2.004–3.647) | 2.713 (2.662–3.352) | +12.0% |
| Python, 23 tests discovered including 1 Windows-only skip | 15.262 (14.975–15.606) | 7.959 (7.901–8.486) | −47.9% |
| Same Python change, related test only | 0.941 (0.940–0.952) | 1.018 (1.014–1.033) | +8.2% |

On December 12, 2026, both TypeScript arms used the application's `vitest run` script through `npm test`, with Node 26.5.0, npm 11.17.0 and Vitest 2.1.9. The boundary mutation broke three assertions in one file. The focused arm invoked that same npm script with file filters. A separate regression confirmed the lifecycle event, script, executable and initial directory inside the focused test. Scripts invoked through `pnpm test` and `yarn test` take the full-check path because their managers expose the appended arguments in the child environment.

The Python fixture used Python 3.14.2 and `python -m unittest discover -s tests`. It included one test of the edited module and the current `wait-ci` tests, which look up the check rollup for the observed commit. The narrow fixtures removed the unrelated tests. Running the extra diagnostic then cost a median 0.291 seconds in TypeScript and 0.077 seconds in Python. The trials ran sequentially on a shared macOS machine. Other local activity can affect elapsed times.

These measurements cover a local verification loop with a known failed first attempt. They do not measure model tokens or developer time. Actual savings depend on how often a focused test catches a defect, how much unrelated work a full run performs and how often the first implementation passes.

## Reproduce

Run the public Python fixture from this checkout. The runner prints the seconds for every trial and the medians.

```sh
python3 scripts/benchmark_fast_feedback.py --language python --runs 3
```

For a public TypeScript smoke test, supply an installed Vitest package and npm 7 or later on your PATH. The runner adapts the repository's public counting fixture and tests the two CLI modes on its single suite. Its timings describe that fixture. The 78-test application is private.

```sh
vitest_fixture=$(mktemp -d)
npm install --prefix "$vitest_fixture" --no-audit --no-fund vitest@2.1.9
python3 scripts/benchmark_fast_feedback.py --language typescript \
  --vitest-modules "$vitest_fixture/node_modules" --runs 3
ORQUESTA_TEST_VITEST_MODULES="$vitest_fixture/node_modules" \
  python3 -m unittest discover -s test -p test_feedback.py
```

The representative suite used the following invocation. Supply the local checkout, pinned revision, source and matching test as shell variables. The harness copies tracked files to a temporary repository and links the installed packages. For another project, provide that project's mutation and correction.

```sh
python3 scripts/benchmark_fast_feedback.py --language typescript \
  --project "$project" --ref "$revision" --source "$source_file" --test-file "$test_file" \
  --expression 'n <= max' --broken 'n < Math.floor(max)' --fixed 'n <= Math.floor(max)' --runs 3
```
