"""Measure one broken implementation, one correction and independent review through the public CLI."""
import argparse
import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from test_workflow import WorkflowTests, write_file


def python_fixture(case, wide):
    write_file(case.root / "code.py", "ANSWER = 6 * 7\n")
    write_file(case.root / "tests/test_code.py",
               "import unittest, code\nclass Answer(unittest.TestCase):\n"
               "    def test_answer(self): self.assertEqual(code.ANSWER, 42)\n")
    if wide:
        write_file(case.root / "tests/test_independent.py",
                   f"import sys\nsys.path.insert(0, {str(ROOT / 'test')!r})\nfrom test_wait_ci import WaitCiTests\n")
    return ["python", "-m", "unittest", "discover", "-s", "tests"], "unittest"


def typescript_fixture(case, args, wide):
    root = case.root
    if args.project:
        archive = subprocess.check_output(["git", "archive", "--format=zip", args.ref], cwd=args.project)
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            zipped.extractall(root)
        source, test = Path(args.source), Path(args.test_file)
        needle, broken, fixed = args.expression, args.broken, args.fixed
        dependencies = args.project / "node_modules"
        if not wide:
            for candidate in root.rglob("*"):
                if (candidate.is_file() and candidate.suffix in (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
                        and (".test." in candidate.name or ".spec." in candidate.name) and candidate != root / test):
                    candidate.unlink()
    else:
        dependencies = args.vitest_modules
        fixture = ROOT / "benchmark/cases/typescript-group/project"
        source, test = Path("counts.ts"), Path("counts.test.mts")
        shutil.copyfile(fixture / source, root / source)
        write_file(root / test, (fixture / test).read_text(encoding="utf-8").replace('"node:test"', '"vitest"'))
        write_file(root / "package.json", json.dumps({"type": "module", "scripts": {"test": "vitest run"}}))
        needle, broken, fixed = "(counts[value] || 0) + 1", "(counts[value] || 0) + 2", "1 + (counts[value] || 0)"
    if not (root / test).is_file():
        raise ValueError("Test file is missing from the supplied revision")
    original = (root / source).read_text(encoding="utf-8")
    if original.count(needle) != 1 or broken == fixed or fixed == needle:
        raise ValueError("Provide one matching expression and distinct broken and fixed replacements")
    for name, value in (("BROKEN", broken), ("FIXED", fixed)):
        patch = Path(case.tmp) / name
        patch.write_text(original.replace(needle, value), encoding="utf-8")
        case.env["ORQUESTA_TEST_" + name] = str(patch)
    case.env["ORQUESTA_TEST_EDIT"] = source.as_posix()
    installed = root / "node_modules"
    installed.mkdir()
    for package in dependencies.iterdir():
        if not package.name.startswith("."):
            (installed / package.name).symlink_to(package.resolve(), target_is_directory=True)
    executable = (installed / "vitest/vitest.mjs").resolve(strict=True)
    # The project keeps its configuration and dependencies. Its test caches belong to this temporary checkout.
    (installed / ".bin").mkdir()
    (installed / ".bin/vitest").symlink_to(executable)
    with (root / ".gitignore").open("a", encoding="utf-8") as ignored:
        ignored.write("\nnode_modules/\n__pycache__/\n")
    return ["npm", "test"], "vitest"


def trial(args, language, wide, fast):
    case = WorkflowTests()
    try:
        case.setUp()
        command, runner = python_fixture(case, wide) if language == "python" else typescript_fixture(case, args, wide)
        case.policy["checks"] = [{"id": "suite", "paths": ["**"], "command": command, "fast_feedback": runner}]
        case.policy["review_threshold"] = {"files": 0, "lines": 0}
        case.commit_policy()
        flags = ["--fast-feedback"] if fast else []
        cli = Path(case.plugin_root) / "bin" / ("orquesta.cmd" if os.name == "nt" else "orquesta")
        start = time.perf_counter()
        process = subprocess.run([str(cli), "run", "--retries", "1", "--json", "--brief", "-", *flags],
                                 cwd=case.root, capture_output=True, text=True, timeout=args.timeout,
                                 input="Refactor the expression while preserving its boundary.",
                                 env={**case.env, "ORQUESTA_TEST_FAIL_FIRST": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        elapsed = time.perf_counter() - start
        if process.returncode:
            raise ValueError("The CLI did not accept the corrected trial: " + process.stderr[-1500:])
        result = json.loads(process.stdout)
        data = result["verification"]
        if result["status"] != "accepted" or data["status"] != "pass":
            raise ValueError("The corrected trial must pass")
        roles = [a["role"] for a in case.payload("metrics", "report", "--json")["tasks"][-1]["attempts"]]
        if len(roles) != 3 or roles[:2] != ["implement", "retry"] or roles[2] not in ("review", "review-compact"):
            raise ValueError("Expected one implementation, one retry and one review")
        if fast and [r["status"] for r in data["fast_feedback"]] != ["fail", "pass"]:
            raise ValueError("The selected test must detect the defect and pass after correction")
        return round(elapsed, 3)
    finally:
        case.doCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=("python", "typescript"), default="python")
    parser.add_argument("--runs", type=int, default=3, help="repetitions per arm and suite layout")
    parser.add_argument("--timeout", type=int, default=600, help="maximum seconds per measured CLI run")
    ts = parser.add_mutually_exclusive_group()
    ts.add_argument("--vitest-modules", type=Path, help="installed node_modules for the public TypeScript fixture")
    ts.add_argument("--project", type=Path, help="standalone Git checkout with dependencies installed and a plain Vitest test script")
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--source", help="source file relative to the project root")
    parser.add_argument("--test-file", help="one related .test or .spec file relative to the project root")
    parser.add_argument("--expression")
    parser.add_argument("--broken")
    parser.add_argument("--fixed")
    args = parser.parse_args()
    if args.runs < 1 or args.timeout < 1 or (args.language == "typescript" and not (args.vitest_modules or args.project)):
        parser.error("Choose at least one repetition and supply Vitest dependencies for TypeScript")
    if args.project:
        if not all((args.source, args.test_file, args.expression, args.broken, args.fixed)):
            parser.error("--project needs --source, --test-file, --expression, --broken and --fixed")
        if any(Path(p).is_absolute() or ".." in Path(p).parts for p in (args.source, args.test_file)):
            parser.error("Provide paths inside the project")
    for wide in ((False,) if args.vitest_modules else (True, False)):
        times = {"full": [], "focused": []}
        for i in range(args.runs):
            for fast in ((False, True) if i % 2 == 0 else (True, False)):
                times["focused" if fast else "full"].append(trial(args, args.language, wide, fast))
        print(json.dumps({"language": args.language, "suite": "all" if wide else "related only", "seconds": times,
                          "medians": {arm: statistics.median(rows) for arm, rows in times.items()}}), flush=True)


if __name__ == "__main__":
    main()
