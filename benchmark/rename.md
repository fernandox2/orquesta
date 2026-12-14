# Checking a rename before it reaches the worktree

Eight local fixtures exercised the public `orquesta rename` command. The proposed name was `quantity`, replacing `total`. Each fixture's configured test passed on the original source. A static preview produced a patch in all eight. On the earlier implementation at `eb251cf`, applying the patch succeeded in all eight worktrees and broke the configured test in four. With verification before applying, the CLI withheld those four patches, applied the other four and left all eight worktrees passing the original check.

| Project and configured test | Input that accepts only the original | Input that also accepts the candidate | Observed decision |
|---|---|---|---|
| Python, source-size budget under `unittest` | Byte limit equals original source size | Limit allows 100 extra bytes | Block / apply |
| TypeScript, source-size budget under `node --test` | Limit equals original ASCII source length | Limit allows 100 extra characters | Block / apply |
| Python, published API checked by a module installed in the project's `.venv` | Allowlist contains the digest of `total` | Allowlist also contains the digest of `quantity` | Block / apply |
| TypeScript, published API checked with Node's crypto and filesystem modules, using local TypeScript and Node types | Allowlist contains the digest of `total` | Allowlist also contains the digest of `quantity` | Block / apply |

The size checks deliberately make a change to an identifier observable outside the language's reference graph. The API fixtures model a consumer whose approved public names live outside source code. The allowlist is an untracked file. The size fixtures also staged one version of a separate file and left another in the working tree. Both versions and the limit file survived the experiment. These were controlled cases. They establish when the CLI blocks a demonstrated failure. Developer time, frequency of these failures in production and token savings were outside the measurement.

## Using the result

`rename` is [experimental](../docs/experimental.md). Turn it on with `git config --global orquesta.experimental true` or `ORQUESTA_EXPERIMENTAL=1`.

```sh
orquesta rename model.py:1:5 --to quantity
orquesta rename model.py:1:5 --to quantity --check --json
orquesta rename model.py:1:5 --to quantity --apply --json
```

The first command shows the proposed patch. The optional `--check` runs the applicable project checks in a temporary checkout and leaves the live files in place. A confirmed failure returns a nonzero exit code. Inspect `verification.status` and the diagnostic in `verification.detail`. On success, `verification.checks` lists the check IDs that passed, with the original Git revision in `verification.head`. `--apply` performs its own verification before writing, even if you previously used `--check`.

The checkout includes the Git revision, staged state, Git-visible working files and supported local dependencies. The verifier selects checks for the affected paths from the trusted base policy, project detection or both project detection and additional local rules. Each edited source needs coverage. A configured performance budget runs against the trusted Git base and the proposed checkout in separate directories. Missing coverage or a failing threshold keeps the change in preview. A check that only runs `git diff --check` establishes whitespace validity. The result of a contract test applies to the behavior its assertions cover. External clients, production data and ignored files outside the supported dependency locations need their own evidence.

Project paths in supported check arguments are resolved in the private checkout. A recognized test runner must report a passing test, including when some tests are skipped. The verifier runs locally and uses installed dependencies. It constructs a private environment for supported Python packages and copies project `node_modules` directories, including installations nested beside test files. Optional packages available only through a parent directory outside the project are outside this verified environment. An editable Python package, an external dependency link that cannot be reproduced, an uncovered path or an incomplete static analysis can leave the patch in preview. Copying dependencies and running full checks consume local disk space and time. A change to inputs or dependencies before publication invalidates the result. Applying also checks the live destinations and retains displaced files for recovery. Separate checkouts protect routine project writes. Project checks still run with your OS permissions and can open absolute paths or network connections. Choose checks you trust. The verifier itself makes no model call.

## Reproduce locally

Use Git, Node with native `.mts` test execution, Python with Rope installed and a local TypeScript package. From the Orquesta checkout, point `ORQUESTA_TEST_TYPESCRIPT` at the package directory containing TypeScript's `package.json`. Run Python from the environment where Rope is installed. The original experiment used Node 26.5.0, TypeScript 6.0.3, Rope 1.12.0 and Node types 20.11.0. The Python size test used Python 3.14.2 and the installed Python API contract ran under 3.8.20.

The checked-in API tests exercise both allowlists in each language, through both `--check` and `--apply`. They verify the live target, Git index, unrelated working file and successful check IDs. The check writes a marker in its working directory. The test confirms that this file never reaches the developer's worktree. The regression fixtures supply their own small TypeScript typings and Python contract body. The independently measured Python fixture loaded the contract body from installed site-packages.

If TypeScript is installed in this checkout, the first command locates its package. If it is installed elsewhere, export its absolute directory instead.

```sh
export ORQUESTA_TEST_TYPESCRIPT="$(node -p 'require("node:path").dirname(require.resolve("typescript/package.json"))')"
python3 -c 'import rope'
node --version
test -f "$ORQUESTA_TEST_TYPESCRIPT/package.json"
python3 -m unittest discover -s test -p 'test_rename_verify.py' -v
```

Confirm that the Python and TypeScript contract tests both ran. Missing dependencies cause their test cases to be skipped. The following four size cases use fresh linked worktrees and the public CLI. Save the Python block to a temporary file and execute it with the same Python interpreter from the Orquesta checkout on macOS or Linux. It prints four rows. With the verified launcher each zero-headroom case reports `applied False`, and each final test exits zero. The CLI path defaults to this checkout's launcher. To repeat the earlier behavior, set `RENAME_BASELINE` to the absolute path of the launcher from a checkout of `eb251cf`. The program then exercises the modes that existed at that revision.

```python
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

compiler = Path(os.environ["ORQUESTA_TEST_TYPESCRIPT"]).resolve(strict=True)
old_cli = os.environ.get("RENAME_BASELINE")
launcher = Path(old_cli or "plugin/bin/orquesta").resolve(strict=True)
env = dict(os.environ, ORQUESTA_PYTHON=sys.executable, PYTHONDONTWRITEBYTECODE="1", ORQUESTA_EXPERIMENTAL="1")

def run(root, *args, check=True):
    return subprocess.run(args, cwd=root, env=env, capture_output=True, text=True, check=check)

python_test = """import pathlib, unittest
class Contract(unittest.TestCase):
    def test_limit(self):
        sizes = [p.stat().st_size for p in pathlib.Path(".").glob("*.py") if not p.name.startswith("test_")]
        self.assertLessEqual(sum(sizes), int(pathlib.Path("contract-limit.txt").read_text()))
"""
node_test = """declare const process: { getBuiltinModule(id: string): { readFileSync(p: string, e: string): string } };
const fs = process.getBuiltinModule("fs");
if (fs.readFileSync("model.ts", "utf8").length > Number(fs.readFileSync("contract-limit.txt", "utf8")))
    throw Error("contract limit");
"""
cases = [
    ("model.py", "1:5", "def total():\n    return 7\n", "test_contract.py", python_test,
     ["python3", "-m", "unittest", "discover"]),
    ("model.ts", "1:7", "const total = 7;\nvoid total;\nexport {};\n", "contract.test.mts", node_test,
     ["node", "--test", "contract.test.mts"]),
]

with tempfile.TemporaryDirectory() as tmp:
    for filename, position, source, testfile, testbody, command in cases:
        base = Path(tmp) / filename
        base.mkdir()
        run(base, "git", "init", "-q", "-b", "main")
        run(base, "git", "config", "user.name", "Fixture")
        run(base, "git", "config", "user.email", "fixture@example.invalid")
        (base / ".gitignore").write_text("node_modules/\n.venv/\n__pycache__/\n")
        (base / filename).write_text(source)
        (base / testfile).write_text(testbody)
        (base / "notes.txt").write_text("clean\n")
        if filename.endswith(".ts"):
            (base / "tsconfig.json").write_text(json.dumps({"compilerOptions": {
                "target": "ES2022", "module": "nodenext", "strict": True, "noEmit": True}}))
        (base / ".orquesta.json").write_text(json.dumps({"version": 1, "checks": [
            {"id": "contract", "paths": ["**"], "command": command}]}))
        run(base, "git", "add", "-A")
        run(base, "git", "commit", "-qm", "Trusted checks")
        for extra in (0, 100):
            work = Path(tmp) / (filename + "-" + str(extra))
            run(base, "git", "worktree", "add", "--quiet", "--detach", str(work), "HEAD")
            if filename.endswith(".ts"):
                shutil.copytree(compiler, work / "node_modules/typescript")
            (work / "notes.txt").write_text("staged\n")
            run(work, "git", "add", "notes.txt")
            (work / "notes.txt").write_text("working\n")
            limit = str(len(source.encode()) + extra) + "\n"
            (work / "contract-limit.txt").write_text(limit)
            run(work, *command)
            args = [str(launcher), "rename", filename + ":" + position, "--to", "quantity", "--json"]
            preview = json.loads(run(work, *args).stdout)
            assert "quantity" in preview["patch"] and not preview["incomplete"]
            should_pass = extra == 100
            if not old_cli:
                checked = run(work, *args, "--check", check=False)
                assert (checked.returncode == 0) == should_pass, checked.stderr
                assert (work / filename).read_text() == source
            applied = run(work, *args, "--apply", check=False)
            wrote = bool(old_cli) or should_pass
            assert (applied.returncode == 0) == wrote, applied.stderr
            assert (work / filename).read_text() == (source.replace("total", "quantity") if wrote else source)
            after = run(work, *command, check=False)
            assert (after.returncode == 0) == (should_pass or not old_cli), after.stderr
            assert run(work, "git", "show", ":notes.txt").stdout == "staged\n"
            assert (work / "notes.txt").read_text() == "working\n"
            assert (work / "contract-limit.txt").read_text() == limit
            print(filename, "headroom", extra, "applied", wrote, "final test exit", after.returncode)
```
