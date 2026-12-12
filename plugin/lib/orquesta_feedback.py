"""Optional local diagnostics. Only the repository's required checks can accept a change."""
import fnmatch
import json
import os
import re
import tempfile
from pathlib import Path

import orquesta_policy as policy

JS_EXTENSIONS = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}


def python_command(entry, folder, changes, files):
    runner = entry["fast_feedback"]
    command = entry["command"]
    if Path(command[0]).stem == "pytest" and runner == "pytest":
        prefix = command[:1]
    elif len(command) >= 3 and command[1:3] == ["-m", runner]:
        prefix = command[:3]
    else:
        return None
    args = command[len(prefix):]
    start, pattern = folder, "test*.py"
    if runner == "unittest":
        if args[:1] != ["discover"]:
            return None
        args = args[1:]
        while len(args) >= 2 and args[0] in ("-s", "-p"):
            if args[0] == "-s":
                start = folder / args[1]
            else:
                pattern = args[1]
            args = args[2:]
        if args or ".." in start.parts or (start != folder and folder not in start.parents):
            return None
    elif any(arg not in ("-q", "-v", "-x", "--disable-warnings") for arg in args):
        return None

    names = {p.name for p in changes if p.name.startswith("test_") or p.name.endswith("_test.py")}
    for path in changes:
        names.update(("test_" + path.name, path.stem + "_test.py"))
    matches = sorted(p for p in files if p.name in names and start in p.parents and p.is_file())
    if runner == "unittest":
        matches = [p for p in matches if fnmatch.fnmatchcase(p.name, pattern)]
        basenames = {p.name for p in matches}
        if len(basenames) == 1:
            return prefix + ["discover", "-s", str(start.relative_to(folder)), "-p", basenames.pop()]
    elif matches:
        # --ignore is additive. Explicit paths bypass testpaths and -k replaces the project's expression.
        others = sorted(p for p in files if folder in p.parents and p.name not in names
                        and (p.match("test_*.py") or p.match("*_test.py")))
        exclusions = ["--ignore=" + path.relative_to(folder).as_posix() for path in others]
        # Large suites fall back to their normal check within portable command-line limits.
        if exclusions and sum(len(os.fsencode(arg)) + 1 for arg in exclusions) <= 16000:
            return command + exclusions
    return None


def vitest_command(entry, folder, changes, files, report_path, deadline=None):
    command = entry["command"]
    # Only reproduce a plain Vitest check. Shell wrappers can set project, environment or coverage options.
    if command not in (["vitest", "run"], ["pnpm", "exec", "vitest", "run"], ["./node_modules/.bin/vitest", "run"]):
        # pnpm and Yarn scripts expose the appended arguments through lifecycle environment variables.
        if len(command) == 3 and command[:2] == ["npm", "run"]:
            script = command[2]
        elif command == ["npm", "test"]:
            script = "test"
        else:
            return None
        try:
            scripts = json.loads((folder / "package.json").read_bytes())["scripts"]
            if scripts.get(script) != "vitest run" or scripts.get("pre" + script) or scripts.get("post" + script):
                return None
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None
    changed = {path.stem for path in changes}
    tests = sorted("./" + path.relative_to(folder).as_posix() for path in files
                   if folder in path.parents and path.suffix in JS_EXTENSIONS and path.stem.endswith((".test", ".spec"))
                   and (path.stem in changed or path.stem.rsplit(".", 1)[0] in changed) and path.is_file())
    if not tests or sum(len(os.fsencode(arg)) + 1 for arg in tests) > 16000:
        return None
    # File filters narrow Vitest's configured collection. Invoke the original script so its
    # package manager supplies lifecycle variables, binary resolution and the project context.
    separator = []
    if command[0] == "npm":
        # npm 6 exposes the complete original argument list to tests in npm_config_argv.
        code, version, _ = policy.run_check(folder, {"command": ["npm", "--version"], "timeout": 5}, deadline)
        major = re.fullmatch(r"(\d+)\.\d+\.\d+", version.strip())
        if code != 0 or not major or int(major[1]) < 7:
            return None
        separator = ["--"]
    return command + separator + ["--reporter=json", "--outputFile", str(report_path)] + tests


def failed_tests(runner, code, output, report_path):
    if code != 1:
        return ""
    if runner == "pytest":
        return output if " failed" in output or "FAILED " in output else ""
    if runner == "unittest":
        return output if ("FAIL: " in output or "ERROR: " in output) and "._FailedTest." not in output else ""
    try:
        report = json.loads(report_path.read_bytes())
        failures = [test for suite in report["testResults"] for test in suite["assertionResults"]
                    if test["status"] == "failed"]
        return "\n".join("\n".join([test["fullName"], *test.get("failureMessages", [])]) for test in failures)
    except (OSError, ValueError, TypeError, KeyError):
        return ""


def saw_passing_tests(runner, output, report_path):
    if runner == "pytest":
        return bool(re.search(r"\b[1-9]\d* passed\b", output))
    if runner == "unittest":
        ran = re.search(r"(?m)^Ran (\d+) tests? in ", output)
        summary = re.search(r"(?m)^OK(?: \(([^)]+)\))?\s*$", output)
        if not ran or not summary:
            return False
        excluded = sum(int(value) for value in re.findall(r"(?:skipped|expected failures)=(\d+)", summary[1] or ""))
        return int(ran[1]) > excluded
    try:
        return int(json.loads(report_path.read_bytes())["numPassedTests"]) > 0
    except (OSError, ValueError, TypeError, KeyError):
        return False


def run(root, current, data, risk, deadline):
    diagnostics = []
    candidates = policy.selected(data.get("checks", []), current["paths"], risk)
    files = None
    with tempfile.TemporaryDirectory(prefix="orquesta-feedback-") as tmp:
        for entry in candidates:
            runner = entry.get("fast_feedback")
            if not runner:
                continue
            folder = (root / entry.get("cwd", ".")).resolve()
            if folder != root and root not in folder.parents:
                continue
            paths = [root / path for path in current["paths"] if policy.in_scope(path, entry["paths"])]
            if not paths or any(folder not in path.parents or not path.is_file() for path in paths):
                continue
            report_file = Path(tmp) / (entry["id"] + ".json")
            if files is None:
                files = [root / path for path in policy.split_paths(
                    policy.git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z"))]
            if runner == "vitest":
                if any(path.suffix not in JS_EXTENSIONS for path in paths):
                    continue
                command = vitest_command(entry, folder, paths, files, report_file, deadline)
            else:
                if any(path.suffix != ".py" for path in paths):
                    continue
                command = python_command(entry, folder, paths, files)
            if not command:
                continue
            code, output, seconds = policy.run_check(root, {**entry, "command": command}, deadline, include_stderr=True)
            failure = failed_tests(runner, code, output, report_file)
            passed = code == 0 and saw_passing_tests(runner, output, report_file)
            diagnostics.append({"id": entry["id"], "runner": runner, "seconds": seconds,
                                "status": "fail" if failure else ("pass" if passed else "inconclusive")})
            if failure:
                return diagnostics, failure[-policy.FAILURE_TAIL:]
    return diagnostics, ""
