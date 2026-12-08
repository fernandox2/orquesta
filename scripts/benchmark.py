import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "benchmark" / "cases"
sys.path.insert(0, str(ROOT / "plugin" / "lib"))

from orquesta_policy import write_json


def git(env, root, *args):
    return subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True,
                          encoding="utf-8").stdout.strip()


def init_project(case, destination, env):
    shutil.copytree(case / "project", destination)
    git(env, destination, "init", "--quiet")
    git(env, destination, "add", "--all")
    git(env, destination, "-c", "user.name=Orquesta Benchmark", "-c", "user.email=bench@example.invalid",
        "-c", "core.hooksPath=.git/hooks", "commit", "--quiet", "-m", "Benchmark base")
    return git(env, destination, "rev-parse", "HEAD")


def judge(case, project, env, timeout):
    # Grade a fresh copy and supply the hidden tests after the implementation.
    with tempfile.TemporaryDirectory(prefix="orquesta-grader-") as folder:
        graded = Path(folder) / "project"
        shutil.copytree(project, graded, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        shutil.copytree(case / "grader", graded, dirs_exist_ok=True)
        command = json.loads((case / "task.json").read_text(encoding="utf-8"))["grade"]
        if command[0] in ("python3", "python"):
            command[0] = sys.executable
        elif os.name == "nt":
            command[0] = shutil.which(command[0]) or command[0]
        return subprocess.run(command, cwd=graded, env=env, timeout=timeout, check=False,
                              stdin=subprocess.DEVNULL, capture_output=True).returncode == 0


def run_arm(launcher, project, env, base, case, task, budget, name):
    argv = [str(launcher), "run", "--kind", task["kind"], "--base", base,
            "--brief", "-", "--budget", str(budget), "--timeout", str(budget), "--json"]
    if name == "baseline":
        argv.append("--baseline")
    start = time.monotonic()
    result = subprocess.run(argv, input=task["brief"], cwd=project, env=env, capture_output=True,
                            encoding="utf-8", errors="replace", check=False)
    seconds = round(time.monotonic() - start, 3)
    if result.stderr.strip():
        print(result.stderr.rstrip(), file=sys.stderr)
    try:
        run = json.loads(result.stdout)
    except ValueError as error:
        raise RuntimeError(f"{name} produced no task result (exit {result.returncode})") from error
    if run.get("error"):
        print(f"{name}: {run['error']}", file=sys.stderr)
    metrics = subprocess.run([str(launcher), "metrics", "report", "--json"], cwd=project, env=env,
                             capture_output=True, encoding="utf-8", check=True)
    out = json.loads(metrics.stdout)
    row = next(row for row in out["tasks"] if row["id"] == run["task"])
    usages = [attempt["usage"] for attempt in row["attempts"]]
    fully_measured = usages and all(all(type(usage.get(key)) is int for key in (
        "input", "cached", "cache_write", "output",
    )) for usage in usages)
    totals = sum(sum(usage[key] for key in ("input", "cached", "cache_write", "output"))
                 for usage in usages) if fully_measured else None
    passes = run["status"] == "accepted" and seconds <= budget
    independently_passed = judge(case, project, env, budget) if passes else False
    return out["provider"], {
        "accepted": bool(passes and independently_passed), "first_pass": bool(row["first_pass"]),
        "escaped_defects": int(passes and not independently_passed), "tokens": totals,
        "seconds": seconds,
    }


def run_case(args, case, iteration):
    task = json.loads((case / "task.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="orquesta-pair-") as folder:
        root = Path(folder)
        env = {
            **os.environ, "ORQUESTA_DATA": str(root / "measurements"), "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        }
        arms = ("baseline", "workflow") if iteration % 2 == 0 else ("workflow", "baseline")
        results = {}
        expected_base = None
        provider_name = None
        for name in arms:
            project = root / name
            base = init_project(case, project, env)
            if expected_base is not None and base != expected_base:
                raise RuntimeError("Both arms must start at the same revision")
            expected_base = base
            if args.offline:
                if judge(case, project, env, args.budget):
                    raise RuntimeError(f"{case.name} grader accepted the original code")
                continue
            provider, measurement = run_arm(args.launcher, project, env, base, case, task, args.budget, name)
            if provider_name is not None and provider != provider_name:
                raise RuntimeError("Both arms must use the same provider")
            provider_name = provider
            results[name] = measurement
        if args.offline:
            print(f"{case.name}: reproducible base {expected_base} rejected by the grader")
            return None
        return {
            "trial": str(uuid.uuid4()), "provider": provider_name, "case": case.name,
            "split": args.split, "kind": task["kind"], "budget_seconds": args.budget, "base": expected_base,
            "brief_hash": hashlib.sha256(task["brief"].encode()).hexdigest(), **results,
        }


def main():
    parser = argparse.ArgumentParser(description="Run paired Orquesta benchmark cases.")
    parser.add_argument("--launcher", type=lambda p: Path(p).resolve())
    parser.add_argument("--case", choices=sorted(path.name for path in CASES.iterdir() if path.is_dir()), action="append")
    parser.add_argument("--results", type=Path)
    parser.add_argument("--split", choices=("calibration", "holdout"), default="calibration")
    parser.add_argument("--budget", type=int, default=180)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--offline", action="store_true", help="validate fixture setup without any model calls")
    args = parser.parse_args()
    if not args.offline and (args.launcher is None or args.results is None):
        parser.error("--launcher and --results are required for model trials")
    if not 1 <= args.budget <= 3600 or args.runs <= 0:
        parser.error("expected a budget from 1 to 3600 seconds and at least one run")
    selected = args.case or sorted(path.name for path in CASES.iterdir() if path.is_dir())
    pairs = []
    if args.results and args.results.exists():
        existing = json.loads(args.results.read_text(encoding="utf-8"))
        if existing.get("version") != 1 or not isinstance(existing.get("pairs"), list):
            parser.error("existing results use an unknown format")
        pairs = existing["pairs"]
    for index in range(args.runs):
        for name in selected:
            trial = run_case(args, CASES / name, index)
            if trial:
                pairs.append(trial)
                write_json(args.results, {"version": 1, "pairs": pairs})
                print(f"{name} · {trial['provider']} · {trial['trial']}")


if __name__ == "__main__":
    main()
