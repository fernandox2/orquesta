"""Probe one changed Python boundary and replay its review with the test evidence."""

import argparse
import ast
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from benchmark import CASES, HOLDOUT, ROOT, capture_change, export_attempts, git, init_project, judge

import orquesta_ledger as ledger
import orquesta_policy as policy
import orquesta_provider as provider
import orquesta_workflow as workflow
from orquesta_route import capacity

BOUNDARIES = {ast.Lt: (b"<", b"<="), ast.LtE: (b"<=", b"<"), ast.Gt: (b">", b">="), ast.GtE: (b">=", b">")}


def test_cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_cases(test)
        else:
            yield test


def trace_tests(path, line, only):
    root = Path.cwd()
    sys.path.insert(0, str(root))
    filename = str(root / path)
    cases = unittest.defaultTestLoader.discover(".") if not only else unittest.defaultTestLoader.loadTestsFromNames(only)
    results = []
    for test in test_cases(cases):
        hit = False

        def trace(frame, event, arg):
            nonlocal hit
            if frame.f_code.co_filename == filename:
                hit = hit or (event == "line" and frame.f_lineno == line)
                return trace
            return None

        start = time.monotonic()
        result = unittest.TestResult()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            sys.settrace(trace)
            try:
                unittest.TestSuite([test]).run(result)
            finally:
                sys.settrace(None)
        results.append({
            "test": test.id(), "visited": hit, "assertion_failed": bool(result.failures),
            "ran": result.testsRun == 1, "skipped": bool(result.skipped),
            "errors": len(result.errors), "seconds": round(time.monotonic() - start, 4),
        })
    return results


def probe(root, path, line, only=()):
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "_probe", path, str(line), *only], cwd=root,
        capture_output=True, encoding="utf-8", timeout=30, check=True,
    )
    return json.loads(result.stdout)


def mutate(project, path, line, base):
    diff = git(os.environ, project, "--literal-pathspecs", "diff", "--cached", "--unified=0", base, "--", path)
    changed_lines = set()
    cursor = 0
    for text in diff.splitlines():
        match = re.match(r"^@@ .* \+(\d+)(?:,\d+)? @@", text)
        if match:
            cursor = int(match[1])
        elif cursor and text.startswith("+"):
            changed_lines.add(cursor)
            cursor += 1
        elif cursor and text.startswith(" "):
            cursor += 1
    if line not in changed_lines:
        raise ValueError("Choose a comparison on a changed line of the patch")
    file = project / path
    original = file.read_bytes()
    nodes = [
        node for node in ast.walk(ast.parse(original, filename=path))
        if (isinstance(node, ast.Compare) and node.lineno == node.end_lineno == line
            and len(node.ops) == 1 and type(node.ops[0]) in BOUNDARIES)
    ]
    if len(nodes) != 1:
        raise ValueError("Choose a line with one <, <=, > or >= comparison")
    node = nodes[0]
    before, after = BOUNDARIES[type(node.ops[0])]
    lines = original.splitlines(keepends=True)
    source = lines[line - 1]
    end_left, start_right = node.left.end_col_offset, node.comparators[0].col_offset
    operator = source[end_left:start_right]
    if operator.strip() != before:
        raise ValueError("Could not isolate the boundary operator")
    lines[line - 1] = source[:end_left] + operator.replace(before, after, 1) + source[start_right:]
    return original, b"".join(lines), before.decode(), after.decode()


def run_reviews(project, trial, current, data, report, mutation):
    if provider.NAME != "claude":
        raise ValueError("The mutation replay uses the Claude Code benchmark reviewer")
    result = {}
    account = provider.account()
    timeout = trial["budget_seconds"]
    with ledger.reserve(account, capacity(provider.quota()), 1, 2 * timeout + 60, project):
        for name, extra in (("checks", []), ("mutation", [
            {"id": "mutation-probe", "status": "pass", "mutation": mutation},
        ])):
            task = ledger.start_task(provider.NAME, workflow.identity(project), project, "logic", variant="review")
            start = time.monotonic()
            receipt = None

            def time_left():
                remaining = timeout - (time.monotonic() - start)
                if remaining <= 0:
                    raise policy.WorkflowError("Review budget exhausted")
                return remaining

            try:
                receipt = workflow.review_change(
                    project, task, data, current, "logic", trial["settings"]["review"],
                    trial["brief"], time_left, report={**report, "checks": report["checks"] + extra},
                )
            finally:
                ledger.finish_task(task, provider.NAME, "answered" if receipt else "failed")
            row = next(row for row in ledger.task_rows(provider.NAME) if row["id"] == task)
            result[name] = {
                "receipt": receipt, "seconds": round(time.monotonic() - start, 3),
                "attempts": export_attempts(row["attempts"]), "tokens": ledger.total_tokens(row),
            }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--trial", required=True)
    parser.add_argument("--arm", choices=("baseline", "workflow", "variant"), default="variant")
    parser.add_argument("--path", required=True)
    parser.add_argument("--line", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare-reviews", action="store_true")
    args = parser.parse_args()
    if args.results.resolve() == args.output.resolve():
        parser.error("write the mutation report to a separate file")
    trial = next(pair for pair in json.loads(args.results.read_text(encoding="utf-8"))["pairs"]
                 if pair["trial"] == args.trial)
    arm = trial[args.arm]
    evidence = arm["change"]
    if not arm["accepted"] or "patch" not in evidence:
        parser.error("select an independently accepted arm collected with --save-patches")
    case = (HOLDOUT if (HOLDOUT / trial["case"]).is_dir() else CASES) / trial["case"]
    brief = json.loads((case / "task.json").read_text(encoding="utf-8"))["brief"]
    patch = evidence["patch"].encode("utf-8", "surrogateescape")
    if hashlib.sha256(patch).hexdigest() != evidence["patch_sha256"]:
        parser.error("the patch does not match its recorded digest")
    if hashlib.sha256(brief.encode("utf-8")).hexdigest() != trial["brief_hash"]:
        parser.error("the brief does not match the trial")
    with tempfile.TemporaryDirectory(prefix="orquesta-mutation-") as folder:
        root = Path(folder).resolve()
        project = root / "project"
        env = {
            **os.environ, "ORQUESTA_DATA": str(root / "measurements"),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        }
        base = init_project(case, project, env)
        if base != trial["base"]:
            parser.error("the fixture does not reproduce the benchmark base")
        subprocess.run(["git", "apply", "--index", "-"], cwd=project, env=env, input=patch, check=True)
        change, _ = capture_change(project, env, base, False)
        if change != {key: evidence[key] for key in change}:
            parser.error("could not reproduce the benchmark tree")
        file = project / args.path
        if not file.is_file() or file.is_symlink() or project.resolve() not in file.resolve().parents:
            parser.error("select a regular source file in the checkout")

        start = time.monotonic()
        original, mutant, before, after = mutate(project, args.path, args.line, base)
        tested = probe(project, args.path, args.line)
        hit = [row["test"] for row in tested if row["visited"] and row["ran"] and not row["skipped"]
               and not row["assertion_failed"] and not row["errors"]]
        try:
            file.write_bytes(mutant)
            mutated = probe(project, args.path, args.line, hit) if hit else []
            grade = judge(case, project, env, trial["budget_seconds"])
        finally:
            file.write_bytes(original)
        complete = mutated and all(row["ran"] and row["visited"] and not row["errors"] and not row["skipped"]
                                   for row in mutated)
        outcome = ("detected" if any(row["visited"] and (row["assertion_failed"] or row["errors"]) for row in mutated) else
                   "survived" if complete else "inconclusive")
        mutation = {
            "path": args.path, "line": args.line, "original": before, "mutant": after,
            "outcome": outcome, "tests": mutated, "hidden_grader_on_mutant": grade,
            "seconds": round(time.monotonic() - start, 3),
        }
        output = {
            "trial": args.trial, "case": trial["case"], "arm": args.arm, "base": base,
            **change, "mutation": mutation, "reviews": {},
        }
        policy.write_json(args.output, output)
        if args.compare_reviews:
            os.environ["ORQUESTA_DATA"] = env["ORQUESTA_DATA"]
            data = policy.read_policy(project, base, allow_local=False)
            current = policy.snapshot(project, base, data)
            report = policy.check_change(project, current, data, "logic")
            if any(check["status"] != "pass" for check in report["checks"] if check["id"] != "independent-review"):
                parser.error("the reconstructed patch must pass the required checks")
            output["reviews"] = run_reviews(project, {**trial, "brief": brief}, current, data, report, mutation)
            policy.write_json(args.output, output)


if __name__ == "__main__":
    if sys.argv[1:2] == ["_probe"]:
        print(json.dumps(trace_tests(sys.argv[2], int(sys.argv[3]), sys.argv[4:])))
    else:
        main()
