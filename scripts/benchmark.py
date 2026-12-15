import argparse
import contextlib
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
LONG = ROOT / "benchmark" / "long"
sys.path.insert(0, str(ROOT / "plugin" / "lib"))

from orquesta_ledger import UNKNOWN, accounted, total_tokens
from orquesta_platform import IS_WINDOWS
from orquesta_policy import number, run_check, write_json
from orquesta_usage import events, json_object, process_output, token

MODEL_TOKENS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
CONTEXT_TOKENS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def git(env, root, *args):
    return subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True,
                          encoding="utf-8").stdout.rstrip("\r\n")


def case_dirs(folder):
    return {path.name: path for path in sorted(folder.glob("*")) if path.is_dir() and not path.name.startswith("_")}


def project_dir(case):
    shared = json.loads((case / "task.json").read_text(encoding="utf-8")).get("project")
    return case.parent / "_projects" / shared if shared else case / "project"


def init_project(case, destination, env):
    shutil.copytree(project_dir(case), destination)
    git(env, destination, "init", "--quiet")
    git(env, destination, "add", "--all")
    git(env, destination, "-c", "user.name=Orquesta Benchmark", "-c", "user.email=bench@example.invalid",
        "-c", "core.hooksPath=.git/hooks", "commit", "--quiet", "-m", "Benchmark base")
    return git(env, destination, "rev-parse", "HEAD")


def add_origin(project, env):
    origin = project.parent / "origin.git"
    git(env, project.parent, "init", "--quiet", "--bare", str(origin))
    git(env, project, "remote", "add", "origin", str(origin))
    git(env, project, "push", "--quiet", "--set-upstream", "origin", "HEAD")
    git(env, project, "remote", "set-head", "origin", "--auto")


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


def validate_solution(case, env, timeout):
    with tempfile.TemporaryDirectory(prefix="orquesta-solution-") as folder:
        solved = Path(folder).resolve() / "project"
        shutil.copytree(project_dir(case), solved)
        shutil.copytree(case / "solution", solved, dirs_exist_ok=True)
        status = judge(case, solved, env, timeout)["status"]
        if status != "pass":
            raise RuntimeError(f"{case.name}: expected the grader to accept the solution, got {status}")
        for check in json.loads((solved / ".orquesta.json").read_text(encoding="utf-8"))["checks"]:
            code, output, _ = run_check(solved, check, time.monotonic() + timeout)
            if code != 0:
                raise RuntimeError(f"{case.name}: check {check['id']} fails on the solution: {output}")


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
    spent = [attempt.get("api_usd") for attempt in row.get("attempts", [])]
    evidence, changed = capture_change(project, env, base, args.save_patches)
    passes = run.get("status") == "accepted" and exit_code == 0 and seconds <= args.budget
    grade = judge(case, project, env, args.budget) if changed else {"status": "skipped"}
    if isinstance(run.get("verification"), dict):
        evidence["verification"] = run["verification"]
    return provider, {
        "accepted": bool(passes and grade["status"] == "pass"),
        "first_pass": bool(row.get("first_pass")), "escaped_defects": int(passes and grade["status"] == "fail"),
        "tokens": total_tokens(row) if attempts else (0 if row else None),
        "usd": None if not row or None in spent else round(sum(spent), 6),
        "seconds": seconds, "attempts": attempts, "retries": sum(item["stage"] == "retry" for item in attempts),
        "status": run.get("status") or ("timeout" if exit_code == 124 else "failed"), "exit_code": exit_code,
        "within_budget": seconds <= args.budget, "grader": grade, "change": evidence,
        **({"settings_match": fixed_settings(attempts, settings)} if settings else {}),
    }


E2E_PASSTHROUGH = (
    "CLAUDE_CODE_OAUTH_TOKEN", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ", "USER", "LOGNAME", "SHELL",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
    "GIT_TERMINAL_PROMPT", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE",
)


def e2e_env(env, config_dir, data_dir, home, tmp, plugin=None):
    kept = {key: env[key] for key in E2E_PASSTHROUGH if key in env}
    path = [
        folder for folder in env.get("PATH", os.defpath).split(os.pathsep)
        if not any(os.path.isfile(launcher) and os.access(launcher, os.X_OK)
                   for launcher in (os.path.join(folder, name) for name in ("orquesta", "orquesta.cmd")))
    ]
    if plugin:
        path.insert(0, str(plugin / "bin"))
    return {**kept, "PATH": os.pathsep.join(path), "HOME": str(home), "TMPDIR": str(tmp),
            "CLAUDE_CONFIG_DIR": str(config_dir), "ORQUESTA_DATA": str(data_dir), "DISABLE_AUTOUPDATER": "1"}


def share_login(env):
    # Claude Code removes CLAUDE_CODE_OAUTH_TOKEN from the commands it runs, so managed runs read it from settings.
    token = env.get("CLAUDE_CODE_OAUTH_TOKEN")
    if token:
        path = Path(env["CLAUDE_CONFIG_DIR"]) / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        settings.setdefault("env", {})["CLAUDE_CODE_OAUTH_TOKEN"] = token
        write_json(path, settings)


def provider_error(result, attempts):
    # Claude Code reports a refused request (no login, exhausted quota, overload) as a success marked is_error.
    if result.get("is_error") and result.get("subtype") == "success":
        return f"the provider ended the director session: {str(result.get('result') or '')[:200]}"
    if any(attempt["status"] == "failed" and all(value == 0 for value in attempt["usage"].values())
           for attempt in attempts or ()):
        return "a managed run failed before using any tokens"
    return None


def configure_arm(launcher, project, env):
    configured = subprocess.run([launcher, "configure", "--subagent-model", "--explore"], cwd=project, env=env,
                                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                                check=False, timeout=60)
    if configured.returncode:
        raise RuntimeError(f"orquesta configure failed: {configured.stdout}{configured.stderr}")


def e2e_argv(args, budget_usd, plugin=None):
    argv = ["claude", "-p", "--output-format", "json", "--model", args.director_model,
            "--permission-mode", "bypassPermissions", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--max-budget-usd", f"{budget_usd:.6f}"]
    if plugin:
        argv.extend(["--plugin-dir", str(plugin)])
    return argv


def managed_usage(launcher, project, env):
    try:
        metrics = subprocess.run([str(launcher), "metrics", "report", "--json"], cwd=project, env=env,
                                 capture_output=True, encoding="utf-8", errors="replace", check=True, timeout=30)
        # "session" attempts are the director's own turns, already part of total_cost_usd.
        attempts = [attempt for task in json.loads(metrics.stdout)["tasks"] for attempt in task["attempts"]
                    if attempt["role"] != "session"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Could not read managed runs: {error}", file=sys.stderr)
        return None, {"attempts": None, "usd": None, "tokens": None, "retries": None}
    usd = [attempt.get("api_usd") for attempt in attempts]
    tokens = None
    if all(accounted(attempt["usage"]) for attempt in attempts):
        tokens = sum(attempt["usage"][key] for attempt in attempts for key in UNKNOWN)
    return export_attempts(attempts), {
        "attempts": len(attempts), "usd": None if None in usd else round(sum(usd), 6), "tokens": tokens,
        "retries": sum(attempt["role"] == "retry" for attempt in attempts),
    }


def model_tokens(models):
    if not isinstance(models, dict) or not models:
        return None
    counts = [usage.get(key) if isinstance(usage, dict) else None
              for usage in models.values() for key in MODEL_TOKENS]
    return sum(counts) if all(token(count) for count in counts) else None


def director_context(config_dir, session):
    if not isinstance(session, str) or not session:
        return None
    requests = {}
    for path in Path(config_dir).glob(f"projects/*/{session}.jsonl"):
        for event in events(path):
            message = event.get("message")
            request = event.get("requestId")
            # Subagent turns have their own context, not the director's.
            if (event.get("type") != "assistant" or event.get("isSidechain")
                    or not isinstance(request, str) or not isinstance(message, dict)):
                continue
            usage = message.get("usage")
            counts = [usage.get(key) if isinstance(usage, dict) else None for key in CONTEXT_TOKENS]
            if not all(token(count) for count in counts):
                return None
            requests[request] = sum(counts)
    if not requests:
        return None
    sizes = requests.values()
    return {"requests": len(sizes), "max": max(sizes), "mean": round(sum(sizes) / len(sizes))}


def select_tree(project, env, base, save_patch):
    listed = git(env, project, "worktree", "list", "--porcelain")
    main, *linked = [Path(line[len("worktree "):]).resolve()
                     for line in listed.splitlines() if line.startswith("worktree ")]
    linked = [tree for tree in linked if tree.is_dir()]
    # Without this, a nested worktree or a test cache counts as the agent's change.
    ignored = ["__pycache__/"] + [f"/{tree.relative_to(main).as_posix()}/" for tree in linked if main in tree.parents]
    exclude = main / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as stream:
        stream.write("\n" + "\n".join(ignored) + "\n")
    captured = {tree: capture_change(tree, env, base, save_patch) for tree in (main, *linked)}
    changed = [tree for tree in linked if captured[tree][1]]
    if len(changed) > 1:
        return None, None, {}, False
    chosen = changed[0] if changed else main
    label = f"worktree:{chosen.name}" if changed else "main"
    return chosen, label, *captured[chosen]


def run_e2e_arm(args, project, env, base, case, prompt, name, budget_usd, plugin=None):
    resolved = shutil.which("orquesta", path=env["PATH"])
    expected = str(plugin / "bin" / ("orquesta.cmd" if os.name == "nt" else "orquesta")) if plugin else None
    if os.path.normcase(resolved or "") != os.path.normcase(expected or ""):
        raise RuntimeError(f"{case.name} {name}: expected orquesta to resolve to {expected}, got {resolved}")
    if plugin:
        configure_arm(resolved, project, env)
    share_login(env)
    start = time.monotonic()
    exit_code, stdout, stderr = process_output(
        e2e_argv(args, budget_usd, plugin), project, prompt, args.budget + 15, env,
    )
    seconds = round(time.monotonic() - start, 3)
    if stderr.strip():
        print(stderr.rstrip(), file=sys.stderr)
    result = json_object(stdout)
    if not result:
        print(f"{case.name} {name}: no director result (exit {exit_code})", file=sys.stderr)
    launcher = plugin / "bin" / Path(args.launcher).name if plugin else args.launcher
    attempts, managed = managed_usage(launcher, project, env)
    tree, label, evidence, changed = select_tree(project, env, base, args.save_patches)
    grade = judge(case, tree, env, args.budget) if changed else {"status": "skipped"}
    completed = bool(exit_code == 0 and result.get("subtype") == "success" and not result.get("is_error")
                     and seconds <= args.budget and changed)
    accepted = completed and grade["status"] == "pass"
    cost = result.get("total_cost_usd")
    cost = cost if number(cost) and cost >= 0 else None
    tokens = model_tokens(result.get("modelUsage"))
    if tree is None:
        status = "ambiguous"
    else:
        status = "completed" if completed else "timeout" if exit_code == 124 else "failed"
    return {
        "accepted": accepted, "first_pass": accepted and managed["retries"] == 0,
        "escaped_defects": int(completed and grade["status"] == "fail"),
        "usd": None if cost is None or managed["usd"] is None else round(cost + managed["usd"], 6),
        "tokens": None if tokens is None or managed["tokens"] is None else tokens + managed["tokens"],
        "seconds": seconds, "attempts": attempts or [], "retries": managed["retries"] or 0,
        "status": status, "exit_code": exit_code, "within_budget": seconds <= args.budget,
        "grader": grade, "change": evidence, "tree": label, "orquesta_launcher": resolved and Path(resolved).relative_to(plugin.parent).as_posix(),
        "director": {
            "cost_usd": cost, "turns": result.get("num_turns"), "duration_ms": result.get("duration_ms"),
            "is_error": result.get("is_error"), "subtype": result.get("subtype"), "models": result.get("modelUsage"),
            "context": director_context(env["CLAUDE_CONFIG_DIR"], result.get("session_id")),
        },
        "managed": managed, "provider_error": provider_error(result, attempts),
    }


def copy_traces(env, destination):
    config = Path(env["CLAUDE_CONFIG_DIR"])
    secret = env.get("CLAUDE_CODE_OAUTH_TOKEN", "").encode()
    destination.mkdir(parents=True, exist_ok=True)
    for source in config.glob("projects/**/*.jsonl"):
        if source.is_symlink() or not source.is_file():
            continue
        content = source.read_bytes()
        target = destination / source.relative_to(config)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.replace(secret, b"[redacted]") if secret else content)


def run_case(args, case, iteration, collection, campaign=None):
    task = json.loads((case / "task.json").read_text(encoding="utf-8"))
    if "budget_seconds" in task:
        args = argparse.Namespace(**{**vars(args), "budget": task["budget_seconds"]})
    e2e = args.e2e and not args.offline
    prompt = task.get("prompt", task["brief"]) if e2e else task["brief"]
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
        trial_id = str(uuid.uuid4())
        expected_base = None
        provider_name = collection.get("provider")
        settings = collection.get("settings")
        for name in arms:
            own_root = tempfile.TemporaryDirectory(prefix="repo-") if e2e else contextlib.nullcontext(root)
            with own_root as arm_folder:
                arm_root = Path(arm_folder).resolve() if e2e else root
                project = arm_root / ("project" if e2e else name)
                base = init_project(case, project, env)
                if expected_base is not None and base != expected_base:
                    raise RuntimeError("Every arm must start at the same revision")
                expected_base = base
                if args.offline:
                    original = judge(case, project, env, args.budget)
                    if original["status"] != "fail":
                        raise RuntimeError(
                            f"{case.name}: expected the grader to reject the base, got {original['status']}")
                    continue
                if e2e:
                    add_origin(project, env)
                    config_dir = arm_root / "config"
                    config_dir.mkdir()
                    plugin = None
                    if name == "workflow":
                        git(env, project, "config", "orquesta.route", "true")
                        git(env, project, "config", "orquesta.isolate", "auto")
                        plugin = arm_root / "plugin"
                        shutil.copytree(ROOT / "plugin", plugin,
                                        ignore=shutil.ignore_patterns("evals", "__pycache__"))
                    home = arm_root / "home"
                    home.mkdir()
                    tmp = arm_root / "tmp"
                    tmp.mkdir()
                    arm_env = e2e_env(env, config_dir, arm_root / "measurements", home, tmp, plugin)
                    if shutil.which("claude", path=env.get("PATH")) and not shutil.which("claude", path=arm_env["PATH"]):
                        raise RuntimeError("claude shares a PATH directory with an installed orquesta; separate them")
                    measurement = run_e2e_arm(args, project, arm_env, base, case, prompt, name,
                                              args.max_run_usd, plugin)
                    if getattr(args, "traces", None):
                        traces = Path(case.name, trial_id, name)
                        copy_traces(arm_env, args.traces / traces)
                        measurement["traces"] = traces.as_posix()
                    results[name] = measurement
                    if measurement["usd"] is None:
                        campaign["stop"] = f"unknown cost in {case.name} {name}, so the cap cannot be enforced"
                        campaign["unknown"] = True
                    else:
                        campaign["spent"] += measurement["usd"]
                        if name == "workflow":
                            campaign["managed"] = max(campaign["managed"], measurement["managed"]["usd"])
                else:
                    if settings:
                        models = " ".join(settings[role]["model"] for role in ("implement", "review"))
                        git(env, project, "config", "orquesta.claudeModels", models)
                    arm_env = {**env, "ORQUESTA_DATA": str(root / f"measurements-{name}"), "ORQUESTA_BENCHMARK": "1"}
                    provider, measurement = run_arm(args, project, arm_env, base, case, task, name, settings)
                    if provider is not None and provider_name not in (None, provider):
                        raise RuntimeError("Every arm must use the same provider")
                    provider_name = provider or provider_name
                    results[name] = measurement
                summary = (f"{case.name} {name} · {measurement['status']} · {measurement['tokens']} tokens "
                           f"· {measurement['seconds']:.2f}s · grader {measurement['grader']['status']}")
                if e2e:
                    context = measurement.get("director", {}).get("context")
                    summary += (f" · context max {context['max']} mean {context['mean']}"
                                if context else " · context unknown")
                print(summary, flush=True)
                if e2e and measurement.get("provider_error"):
                    campaign["stop"] = f"{case.name} {name}: {measurement['provider_error']}; the pair was not recorded"
                    return None
                if e2e and campaign["stop"] and len(results) < len(arms):
                    return None
        if args.offline:
            if (case / "solution").is_dir():
                validate_solution(case, env, args.budget)
            print(f"{case.name}: reproducible base {expected_base} rejected by the grader")
            return None
        trial = {
            "trial": trial_id, "provider": provider_name, "case": case.name,
            "split": args.split, "kind": task["kind"], "budget_seconds": args.budget, "base": expected_base,
            "brief_hash": hashlib.sha256(prompt.encode()).hexdigest(), "order": list(arms),
            "max_retries": args.retries, **collection, **results,
        }
        if e2e:
            trial.update(stratum=task.get("stratum"), language=task.get("language"),
                         prompt_hash=trial["brief_hash"])
        if args.variant:
            trial["experiment"] = args.variant
            trial["fixture_tree"] = git(env, ROOT, "rev-parse", f"HEAD:{case.relative_to(ROOT).as_posix()}")
        return trial


def run_campaign(args, selected, fixtures, collection, data):
    campaign = {"spent": 0.0, "managed": 0.0, "stop": None, "unknown": False}
    capped = args.e2e and not args.offline
    finished = False
    try:
        for index in range(args.runs):
            for case_index, name in enumerate(selected):
                if capped and not campaign["stop"]:
                    reserve = 2 * args.max_run_usd + campaign["managed"]
                    if round(campaign["spent"] + reserve, 6) > args.max_cost_usd:
                        campaign["stop"] = (f"the next pair reserves {reserve:g} USD, "
                                            f"which would pass the campaign cap of {args.max_cost_usd:g} USD")
                if campaign["stop"]:
                    break
                trial = run_case(args, fixtures[name], index + case_index, collection, campaign)
                if trial:
                    data["pairs"].append(trial)
                    write_json(args.results, data)
                    print(f"{name} · {trial['provider']} · {trial['trial']}", flush=True)
        finished = True
    finally:
        if capped:
            lower = campaign["unknown"] or not finished
            spent = f"{'At least ' if lower else ''}{campaign['spent']:.2f} USD spent"
            print(f"{spent}. Stopped: {campaign['stop']}" if campaign["stop"] else spent, flush=True)


def main():
    parser = argparse.ArgumentParser(description="Run matched Orquesta benchmark cases.")
    cases = {path.name: path for path in sorted(CASES.iterdir()) if path.is_dir()}
    reserved = {path.name: path for path in sorted(HOLDOUT.glob("*")) if path.is_dir()}
    long_cases = case_dirs(LONG)
    fixtures = {**cases, **reserved, **long_cases}
    parser.add_argument("--launcher", type=lambda p: Path(p).resolve())
    parser.add_argument("--case", choices=sorted(fixtures), action="append")
    parser.add_argument("--results", type=Path)
    parser.add_argument("--split", choices=("calibration", "holdout", "long"), default="calibration")
    parser.add_argument("--budget", type=int, help="seconds per arm (default 180, or 900 with --e2e)")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--retries", type=int, choices=range(4), default=0)
    parser.add_argument("--variant", choices=("compact", "focused"), help="add a Claude-only experimental arm")
    parser.add_argument("--implement-model", help="exact Claude model ID for both implementations and the direct arm")
    parser.add_argument("--review-model", help="exact Claude model ID for the two independent reviews")
    parser.add_argument("--e2e", action="store_true", help="compare Claude Code with and without the plugin")
    parser.add_argument("--director-model", default="opus")
    parser.add_argument("--max-cost-usd", type=float, help="campaign cap, required for live --e2e runs")
    parser.add_argument("--max-run-usd", type=float, default=5.0, help="director cap per arm")
    parser.add_argument("--save-patches", action="store_true", help="include benchmark patches in the results")
    parser.add_argument("--traces", type=lambda p: Path(p).resolve(),
                        help="keep each live --e2e arm's transcripts in this directory")
    parser.add_argument("--offline", action="store_true", help="validate fixture setup without any model calls")
    args = parser.parse_args()
    if args.budget is None:
        args.budget = 900 if args.e2e else 180
    if args.e2e:
        if args.variant or args.implement_model or args.review_model:
            parser.error("--e2e does not accept --variant, --implement-model or --review-model")
        args.launcher = args.launcher or ROOT / "plugin" / "bin" / "orquesta"
    if not args.offline and (args.launcher is None or args.results is None):
        parser.error("--launcher and --results are required for model trials")
    if not 1 <= args.budget <= 3600 or args.runs <= 0:
        parser.error("expected a budget from 1 to 3600 seconds and at least one run")
    splits = {"calibration": cases, "holdout": reserved, "long": long_cases}
    everything = args.offline and args.split != "long"
    selected = args.case or list({**cases, **reserved} if everything else splits[args.split])
    if not args.offline and args.split == "calibration" and any(name in reserved for name in selected):
        parser.error("reserved cases require --split holdout")
    if not args.offline and any((name in long_cases) != (args.split == "long") for name in selected):
        parser.error("long cases require --split long, which takes no other cases")
    live_e2e = args.e2e and not args.offline
    if args.traces and not live_e2e:
        parser.error("--traces requires a live --e2e run")
    if live_e2e:
        if IS_WINDOWS:
            parser.error("live --e2e runs are not supported on Windows: configure would change your user PATH")
        if any(not number(value) or value <= 0 for value in (args.max_cost_usd, args.max_run_usd)):
            parser.error("live --e2e runs need a positive --max-cost-usd and --max-run-usd")
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            parser.error("run `claude setup-token` and export CLAUDE_CODE_OAUTH_TOKEN")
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
    elif args.implement_model or args.review_model:
        parser.error("per-role model IDs require a variant")
    if live_e2e or args.variant and not args.offline:
        changed = git(os.environ, ROOT, "status", "--porcelain",
                      "--", "plugin", "scripts/benchmark.py", "benchmark/cases", "benchmark/holdout",
                      "benchmark/long")
        if changed:
            parser.error("commit the launcher, runner and fixtures before collecting results")
        cli = subprocess.run(["claude", "--version"], check=True, capture_output=True, encoding="utf-8")
        collection = {
            "provider": "claude", "revision": git(os.environ, ROOT, "rev-parse", "HEAD"), "cli_version": cli.stdout.strip(),
        }
        if live_e2e:
            collection.update(mode="e2e", director_model=args.director_model)
        else:
            collection["settings"] = {"implement": {"model": args.implement_model, "effort": "medium"},
                                      "review": {"model": args.review_model, "effort": "high"}}
    data = {"version": 1, "pairs": []}
    if args.results and args.results.exists():
        data = json.loads(args.results.read_text(encoding="utf-8"))
        if data.get("version") != 1 or not isinstance(data.get("pairs"), list):
            parser.error("existing results use an unknown format")
    run_campaign(args, selected, fixtures, collection, data)


if __name__ == "__main__":
    main()
