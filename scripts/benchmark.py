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
HOLDOUT = ROOT / "benchmark" / "holdout"
sys.path.insert(0, str(ROOT / "plugin" / "lib"))

from orquesta_ledger import UNKNOWN, total_tokens
from orquesta_policy import write_json
from orquesta_usage import process_output


def git(env, root, *args):
    return subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True,
                          encoding="utf-8").stdout.rstrip("\r\n")


def init_project(case, destination, env):
    shutil.copytree(case / "project", destination)
    git(env, destination, "init", "--quiet")
    git(env, destination, "add", "--all")
    git(env, destination, "-c", "user.name=Orquesta Benchmark", "-c", "user.email=bench@example.invalid",
        "-c", "core.hooksPath=.git/hooks", "commit", "--quiet", "-m", "Benchmark base")
    return git(env, destination, "rev-parse", "HEAD")


def judge(case, project, env, timeout):
    # The grader is copied into a fresh checkout after the arm finishes.
    with tempfile.TemporaryDirectory(prefix="orquesta-grader-") as folder:
        graded = Path(folder) / "project"
        shutil.copytree(project, graded, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        shutil.copytree(case / "grader", graded, dirs_exist_ok=True)
        command = json.loads((case / "task.json").read_text(encoding="utf-8"))["grade"]
        if command[0] in ("python3", "python"):
            command[0] = sys.executable
        elif os.name == "nt":
            command[0] = shutil.which(command[0]) or command[0]
        start = time.monotonic()
        code = None
        try:
            code = subprocess.run(command, cwd=graded, env=env, timeout=timeout, check=False,
                                  stdin=subprocess.DEVNULL, capture_output=True).returncode
            status = "pass" if code == 0 else "fail"
        except subprocess.TimeoutExpired:
            status = "timeout"
        except OSError:
            status = "error"
        return {"status": status, "exit_code": code, "seconds": round(time.monotonic() - start, 3)}


def attempts_for(launcher, project, env, task_id):
    metrics = subprocess.run([str(launcher), "metrics", "report", "--json"], cwd=project, env=env,
                             capture_output=True, encoding="utf-8", errors="replace", check=False, timeout=30)
    if metrics.returncode:
        return None, {}
    out = json.loads(metrics.stdout)
    tasks = out["tasks"]
    # Each arm has its own ledger even if the launcher exits without returning a task ID.
    row = tasks[0] if task_id is None and len(tasks) == 1 else next(
        (item for item in tasks if item["id"] == task_id), {},
    )
    return out["provider"], row


def export_attempts(attempts):
    return [{
        "stage": attempt["role"], "status": attempt["status"], "seconds": attempt["duration"],
        "session": attempt.get("session"), "requested_model": attempt.get("requested_model"),
        "model": attempt.get("observed_model"), "effort": attempt.get("effort"),
        "observed_effort": attempt.get("observed_effort"), "rounds": attempt.get("rounds"),
        "native_turns": attempt.get("native_turns"),
        "usage": {key: attempt["usage"].get(key) for key in UNKNOWN},
    } for attempt in attempts]


def capture_change(project, env, base, save_patch):
    git(env, project, "add", "--all")
    patch = subprocess.run(
        ["git", "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv",
         "--no-color", "--no-renames", base, "--"],
        cwd=project, env=env, capture_output=True, check=True,
    ).stdout
    evidence = {"tree": git(env, project, "write-tree"), "patch_sha256": hashlib.sha256(patch).hexdigest()}
    if save_patch:
        evidence["patch"] = patch.decode("utf-8", "surrogateescape")
    return evidence, bool(patch)


def fixed_settings(attempts, settings):
    if not attempts:
        return False
    for attempt in attempts:
        role = "review" if attempt["stage"].startswith("review") else "implement"
        expected = settings[role]
        if (attempt["requested_model"] != expected["model"] or attempt["model"] != expected["model"]
                or attempt["effort"] != expected["effort"]
                or attempt["observed_effort"] not in (None, expected["effort"])):
            return False
    return True


def run_arm(args, project, env, base, case, task, name, settings):
    launcher = args.launcher
    argv = [str(launcher), "run", "--kind", task["kind"], "--base", base,
            "--brief", "-", "--budget", str(args.budget), "--timeout", str(args.budget),
            "--retries", str(args.retries), "--json"]
    if name == "baseline":
        argv.append("--baseline")
        if settings:
            argv.extend(["--model", settings["implement"]["model"]])
    if name == "variant":
        argv.extend(["--variant", args.variant])
    if name == "workflow" and args.variant:
        argv.extend(["--variant", "full"])
    start = time.monotonic()
    exit_code, stdout, stderr = process_output(argv, project, task["brief"], args.budget + 15, env)
    seconds = round(time.monotonic() - start, 3)
    try:
        run = json.loads(stdout)
    except ValueError:
        run = {}
    if stderr.strip():
        print(stderr.rstrip(), file=sys.stderr)
    error = run.get("error")
    if error or not run:
        print(f"{case.name} {name}: {error or 'no task result'} (exit {exit_code})", file=sys.stderr)
    provider, row = attempts_for(launcher, project, env, run.get("task"))
    attempts = export_attempts(row.get("attempts", []))
    evidence, changed = capture_change(project, env, base, args.save_patches)
    passes = run.get("status") == "accepted" and exit_code == 0 and seconds <= args.budget
    grade = judge(case, project, env, args.budget) if changed else {"status": "skipped"}
    if isinstance(run.get("verification"), dict):
        evidence["verification"] = run["verification"]
    return provider, {
        "accepted": bool(passes and grade["status"] == "pass"),
        "first_pass": bool(row.get("first_pass")), "escaped_defects": int(passes and grade["status"] == "fail"),
        "tokens": total_tokens(row) if attempts else (0 if row else None),
        "seconds": seconds, "attempts": attempts, "retries": sum(item["stage"] == "retry" for item in attempts),
        "status": run.get("status") or ("timeout" if exit_code == 124 else "failed"), "exit_code": exit_code,
        "within_budget": seconds <= args.budget, "grader": grade, "change": evidence,
        **({"settings_match": fixed_settings(attempts, settings)} if settings else {}),
    }


def run_case(args, case, iteration, collection):
    task = json.loads((case / "task.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="orquesta-pair-") as folder:
        root = Path(folder)
        env = {
            **os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        }
        arms = ("baseline", "workflow", "variant") if args.variant else ("baseline", "workflow")
        offset = iteration % len(arms)
        arms = arms[offset:] + arms[:offset]
        results = {}
        expected_base = None
        provider_name = collection.get("provider")
        settings = collection.get("settings")
        for name in arms:
            project = root / name
            base = init_project(case, project, env)
            if expected_base is not None and base != expected_base:
                raise RuntimeError("Every arm must start at the same revision")
            expected_base = base
            if args.offline:
                original = judge(case, project, env, args.budget)
                if original["status"] != "fail":
                    raise RuntimeError(f"{case.name}: expected the grader to reject the base, got {original['status']}")
                continue
            if settings:
                models = " ".join(settings[role]["model"] for role in ("implement", "review"))
                git(env, project, "config", "orquesta.claudeModels", models)
            arm_env = {**env, "ORQUESTA_DATA": str(root / f"measurements-{name}"), "ORQUESTA_BENCHMARK": "1"}
            provider, measurement = run_arm(args, project, arm_env, base, case, task, name, settings)
            if provider is not None and provider_name not in (None, provider):
                raise RuntimeError("Every arm must use the same provider")
            provider_name = provider or provider_name
            results[name] = measurement
            print(f"{case.name} {name} · {measurement['status']} · {measurement['tokens']} tokens "
                  f"· {measurement['seconds']:.2f}s · grader {measurement['grader']['status']}", flush=True)
        if args.offline:
            print(f"{case.name}: reproducible base {expected_base} rejected by the grader")
            return None
        trial = {
            "trial": str(uuid.uuid4()), "provider": provider_name, "case": case.name,
            "split": args.split, "kind": task["kind"], "budget_seconds": args.budget, "base": expected_base,
            "brief_hash": hashlib.sha256(task["brief"].encode()).hexdigest(), "order": list(arms),
            "max_retries": args.retries, **collection, **results,
        }
        if args.variant:
            trial["experiment"] = args.variant
            trial["fixture_tree"] = git(env, ROOT, "rev-parse", f"HEAD:{case.relative_to(ROOT).as_posix()}")
        return trial


def main():
    parser = argparse.ArgumentParser(description="Run matched Orquesta benchmark cases.")
    cases = {path.name: path for path in sorted(CASES.iterdir()) if path.is_dir()}
    reserved = {path.name: path for path in sorted(HOLDOUT.glob("*")) if path.is_dir()}
    fixtures = {**cases, **reserved}
    parser.add_argument("--launcher", type=lambda p: Path(p).resolve())
    parser.add_argument("--case", choices=sorted(fixtures), action="append")
    parser.add_argument("--results", type=Path)
    parser.add_argument("--split", choices=("calibration", "holdout"), default="calibration")
    parser.add_argument("--budget", type=int, default=180)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--retries", type=int, choices=range(4), default=0)
    parser.add_argument("--variant", choices=("compact", "focused"), help="add a Claude-only experimental arm")
    parser.add_argument("--implement-model", help="exact Claude model ID for both implementations and the direct arm")
    parser.add_argument("--review-model", help="exact Claude model ID for the two independent reviews")
    parser.add_argument("--save-patches", action="store_true", help="include benchmark patches in the results")
    parser.add_argument("--offline", action="store_true", help="validate fixture setup without any model calls")
    args = parser.parse_args()
    if not args.offline and (args.launcher is None or args.results is None):
        parser.error("--launcher and --results are required for model trials")
    if not 1 <= args.budget <= 3600 or args.runs <= 0:
        parser.error("expected a budget from 1 to 3600 seconds and at least one run")
    selected = args.case or list(fixtures if args.offline else reserved if args.split == "holdout" else cases)
    if not args.offline and args.split == "calibration" and any(name in reserved for name in selected):
        parser.error("reserved cases require --split holdout")
    collection = {}
    if args.variant and not args.offline:
        if args.launcher.parent != ROOT / "plugin" / "bin":
            parser.error("Claude variants require the launcher from this checkout")
        if (args.split == "holdout" and any(name not in reserved for name in selected)
                or any(not name.startswith("python-") for name in selected)):
            parser.error("select Python cases in the requested split")
        if not (args.implement_model and args.implement_model.startswith("claude-sonnet-")
                and args.review_model and args.review_model.startswith("claude-opus-")):
            parser.error("variants require exact Sonnet and Opus IDs via --implement-model and --review-model")
        changed = git(os.environ, ROOT, "status", "--porcelain",
                      "--", "plugin", "scripts/benchmark.py", "benchmark/cases", "benchmark/holdout")
        if changed:
            parser.error("commit the launcher, runner and fixtures before collecting variant results")
        cli = subprocess.run(["claude", "--version"], check=True, capture_output=True, encoding="utf-8")
        collection = {
            "provider": "claude", "revision": git(os.environ, ROOT, "rev-parse", "HEAD"), "cli_version": cli.stdout.strip(),
            "settings": {"implement": {"model": args.implement_model, "effort": "medium"},
                         "review": {"model": args.review_model, "effort": "high"}},
        }
    elif args.implement_model or args.review_model:
        parser.error("per-role model IDs require a variant")
    data = {"version": 1, "pairs": []}
    if args.results and args.results.exists():
        data = json.loads(args.results.read_text(encoding="utf-8"))
        if data.get("version") != 1 or not isinstance(data.get("pairs"), list):
            parser.error("existing results use an unknown format")
    for index in range(args.runs):
        for case_index, name in enumerate(selected):
            trial = run_case(args, fixtures[name], index + case_index, collection)
            if trial:
                data["pairs"].append(trial)
                write_json(args.results, data)
                print(f"{name} · {trial['provider']} · {trial['trial']}", flush=True)


if __name__ == "__main__":
    main()
