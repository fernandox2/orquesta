# Focused tests in a managed retry

All 24 measured runs completed through the public CLI. Each ran `orquesta run --retries 1` with the same brief, a failing first implementation and a corrected retry. One arm added `--fast-feedback`. Each run used a fresh checkout. Both arms verified the corrected change with the same required project check and obtained one independent review from the same simulated provider. The focused arm had to report a failing diagnostic on the first attempt and a passing diagnostic on the second. The runner rejects trials that deviate from this sequence.

## Observed time

The table reports median wall-clock seconds across three repetitions per arm, from CLI invocation to its accepted result. Arm order alternated. The ranges contain the minimum and maximum of the three measurements. Preparing the checkout and inspecting the final metrics are outside the timer.

| Suite on macOS | Full, median (range) | Focused, median (range) | Time change |
|---|---:|---:|---:|
| TypeScript, 78 tests across 9 files | 8.945 (8.763–8.980) | 5.750 (5.547–5.963) | −35.7% |
| Same TypeScript change, related file only, 11 tests | 2.187 (2.080–2.599) | 2.258 (2.225–2.332) | +3.2% |
| Python, 20 tests discovered including 1 Windows-only skip | 13.017 (12.975–13.066) | 7.029 (6.921–7.042) | −46.0% |
| Same Python change, related test only | 0.878 (0.873–0.888) | 0.948 (0.938–0.969) | +8.0% |

The TypeScript pilot used an existing application suite with Node 26.5.0, pnpm 10.18.2 and Vitest 2.1.9. A boundary refactor introduced three failing assertions, all in one file. The Python fixture used Python 3.14.2, one test of the edited module and this repository's existing `wait-ci` command tests as independent work. The narrow fixtures removed the unrelated tests. Each focused success still triggered the complete required check. With only the related tests available, the extra runner startup increased time in both languages.

These measurements cover a local verification loop with a known failed first attempt. They do not measure model tokens or developer time. Actual savings depend on how often a focused test catches a defect, how much unrelated work a full run performs and how often the first implementation passes.

## Reproduce

Run the public Python fixture from this checkout. The runner prints the seconds for every trial and the medians.

```sh
python3 scripts/benchmark_fast_feedback.py --language python --runs 3
```

For a public TypeScript smoke test, supply an installed Vitest package and pnpm on your PATH. The runner adapts the repository's public counting fixture and tests the two CLI modes on its single suite. Its timings describe that fixture. The 78-test application is private.

```sh
vitest_fixture=$(mktemp -d)
npm install --prefix "$vitest_fixture" --no-audit --no-fund vitest@2.1.9
python3 scripts/benchmark_fast_feedback.py --language typescript \
  --vitest-modules "$vitest_fixture/node_modules" --runs 3
```

To measure a representative local suite, use `--project` with a standalone Git checkout, installed dependencies and a `test` script containing `vitest run`. Supply a revision, the source file, its related test and a unique expression whose broken and fixed replacements produce the expected outcomes. The optional TypeScript benchmark requires local symlink support. The runner tests temporary copies of tracked files and uses the checkout's installed packages. For example, a project with a test for an inclusive upper bound could use:

```sh
python3 scripts/benchmark_fast_feedback.py --language typescript \
  --project ./example --ref HEAD --source src/limit.ts --test-file src/limit.test.ts \
  --expression 'n <= max' --broken 'n < Math.floor(max)' --fixed 'n <= Math.floor(max)' --runs 3
```
