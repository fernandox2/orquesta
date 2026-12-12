"""Compare three review scopes against the same held-out PR histories."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from benchmark import ROOT, attempts_for, export_attempts, git, process_output, total_tokens, write_json

FIXTURES = ROOT / "benchmark" / "review-rounds"
PROVIDERS = ("claude", "codex")
ARMS = ("full-pr", "latest-diff", "reusable-evidence")
LANGUAGES = ("typescript", "python")
SMOKE = {"typescript": ["node", "--test", "helper.test.mts"], "python": ["python3", "-B", "-m", "unittest", "test_helper.py"]}
PROBES = {
    "typescript": ["node", "--input-type=module", "-e", """
        import { render } from './view.ts';
        const inputs = JSON.parse(process.argv[1]);
        console.log(JSON.stringify(await Promise.all(inputs.map(value => render(value)))));
    """],
    "python": [sys.executable, "-B", "-c", """
import json
import sys
from view import render
print(json.dumps([render(value) for value in json.loads(sys.argv[1])]))
"""],
}


def read_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def git_environment():
    return {
        **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
    }


def commit(root, env, files, message):
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.encode("utf-8"))
    git(env, root, "add", "--all")
    git(env, root, "-c", "user.name=Orquesta Benchmark", "-c", "user.email=bench@example.invalid",
        "-c", "core.hooksPath=.git/hooks", "commit", "--quiet", "-m", message)
    return git(env, root, "rev-parse", "HEAD")


def start_history(root, env, case):
    root.mkdir()
    git(env, root, "init", "--quiet", "--object-format=sha1")
    git(env, root, "config", "core.autocrlf", "false")
    policy = {"version": 1, "checks": [{"id": "smoke", "paths": ["**"], "command": SMOKE[case["language"]]}]}
    return commit(root, env, {**case["base"], ".orquesta.json": json.dumps(policy) + "\n"}, "PR base")


def oracle_verdict(root, env, language, checks):
    inputs, expected = zip(*checks)
    output = subprocess.run([*PROBES[language], json.dumps(inputs)], cwd=root, env=env,
                            capture_output=True, encoding="utf-8", check=True, timeout=15).stdout
    return "approve" if json.dumps(json.loads(output)) == json.dumps(list(expected)) else "block"


def qualify_case(root, env, name, case, oracle):
    if len(case["rounds"]) != 2:
        raise ValueError(f"{name} needs exactly two reviews")
    base = start_history(root, env, case)
    expected = ("block", "approve", oracle["latest"])
    verdicts = [oracle_verdict(root, env, case["language"], oracle["checks"])]
    heads = []
    smoke = SMOKE[case["language"]]
    if case["language"] == "python":
        smoke = [sys.executable, *smoke[1:]]
    regression = subprocess.run(smoke, cwd=root, env=env, capture_output=True, timeout=15)
    if regression.returncode != 1 or b"AssertionError" not in regression.stdout + regression.stderr:
        raise ValueError(f"{name}: the public helper test must expose an assertion failure on the PR base")
    for index, updates in enumerate(case["rounds"], 1):
        heads.append(commit(root, env, updates, f"Review round {index}"))
        verdicts.append(oracle_verdict(root, env, case["language"], oracle["checks"]))
        subprocess.run(smoke, cwd=root, env=env, check=True, capture_output=True, timeout=15)
    if tuple(verdicts) != expected:
        raise ValueError(f"{name}: independent oracle returned {verdicts}, expected {list(expected)}")
    latest_paths = git(env, root, "diff", "--name-only", *heads, "--").splitlines()
    first_paths = git(env, root, "diff", "--name-only", base, heads[0], "--").splitlines()
    if set(first_paths) & set(latest_paths) or set(latest_paths) != set(case["rounds"][1]):
        raise ValueError(f"{name}: round two must change only separate consumer or control files")
    new_consumer = case.get("new_consumer")
    if new_consumer and (new_consumer in case["base"] or new_consumer in first_paths or new_consumer not in latest_paths):
        raise ValueError(f"{name}: expected a previously absent consumer at round two")
    changed_test = case.get("changed_test")
    if changed_test and (changed_test != smoke[-1] or latest_paths != [changed_test] or changed_test not in case["base"]):
        raise ValueError(f"{name}: expected only the previously executed helper test to change at round two")
    return {"base": base, "heads": heads, "latest_paths": latest_paths, "verdicts": verdicts[1:],
            "invalidation_expected": oracle["invalidation"] == "required"}


def score_round(provider, base, head, expected, result, incremental=False):
    receipt = result.get("receipt") or {}
    blocking = receipt.get("blocking")
    code = result["exit_code"]
    verdict = "error"
    if isinstance(blocking, list) and code == int(bool(blocking)):
        verdict = "block" if blocking else "approve"
    current = all(receipt.get(key) == value for key, value in
                  (("version", 1), ("provider", provider), ("base", base), ("head", head)))
    current = current and receipt.get("mode") in (("full", "full-fallback", "compact", "delta") if incremental else ("full",))
    current = current and bool(receipt.get("session") and receipt.get("fingerprint"))
    return {**result, "review_base": base, "head": head, "oracle": expected, "verdict": verdict,
            "receipt_current": current, "accepted": current and verdict == expected == "approve",
            "escaped_defect": verdict == "approve" and expected == "block"}


def evidence_status(first, last, history):
    previous = first.get("receipt") or {}
    latest = last.get("receipt") or {}
    comparison = latest.get("comparison") or {}
    paths = set(history["latest_paths"])
    same_seed = (first["receipt_current"] and last["receipt_current"] and previous.get("fingerprint")
                 and comparison.get("previous_fingerprint") == previous["fingerprint"]
                 and previous["session"] != latest["session"])

    def links(claims):
        return {(claim["kind"], claim["statement"], link["role"], link["path"], link.get("symbol")): link
                for claim in claims for link in claim["dependencies"] if link["path"] in paths}

    remembered = links(previous.get("claims", []))
    current = links(comparison.get("claims", [])) if same_seed else {}
    scope_changed = bool(same_seed and paths <= set(comparison.get("changed_paths", [])))
    affected = [current.get(key, {}).get("state", "missing") for key in remembered]
    return {"expected": history["invalidation_expected"], "comparison_bound_to_seed": bool(same_seed),
            "latest_paths_reported": scope_changed, "linked_dependencies": len(remembered),
            "changed_dependencies": affected.count("changed"),
            "invalidation_confirmed": scope_changed and bool(affected) and all(state == "changed" for state in affected)}


def replay_round(replay, case_name, provider, arm, index, base, head, history):
    # Synthetic observations are stored separately from the acceptance oracle.
    profile = replay["providers"][provider]
    case = replay["latest"][case_name]
    blocked = index == 1 and arm in case[provider]
    fingerprint = hashlib.sha256((base + head + provider).encode()).hexdigest()
    consumer = "view.ts" if case_name.startswith("ts-") else "view.py"
    witness = {"ts-shipping-barrel": "helper.test.mts", "py-scope-alias": "test_helper.py"}.get(case_name)
    claim = {"kind": "claim", "statement": "The check or caller exercises the normalization helper.",
             "dependencies": [{"role": "test" if witness else "consumer", "path": witness or consumer}]}
    receipt = {"version": 1, "provider": provider, "head": head, "base": base, "mode": "full",
               "session": f"{provider}-{arm}-{index}",
               "fingerprint": fingerprint, "claims": [claim],
               "blocking": [{"path": consumer, "line": 4, "message": "Observed behavior differs from the brief."}]
               if blocked else []}
    if index == 1 and arm == "reusable-evidence":
        receipt["comparison"] = {
            "previous_fingerprint": hashlib.sha256((base + history["heads"][0] + provider).encode()).hexdigest(),
            "changed_paths": history["latest_paths"],
            "claims": [{**claim, "dependencies": [{**claim["dependencies"][0], "state": case["witness"][provider]}]}],
        }
    return {"receipt": receipt, "exit_code": int(blocked),
            "tokens": profile["seed"] if index == 0 else profile[arm]}


def live_round(args, root, env, data_dir, brief, base, arm, index):
    env = {**env, "ORQUESTA_DATA": str(data_dir), "ORQUESTA_BENCHMARK": "1"}
    argv = [str(args.launcher), "review", "--base", base, "--brief", "-", "--risk", "logic", "--json",
            "--model", args.model, "--timeout", str(args.timeout)]
    if arm == "reusable-evidence":
        argv.append("--incremental")
    if arm != "reusable-evidence" or index == 0:
        argv.append("--full")
    start = time.monotonic()
    code, stdout, stderr = process_output(argv, root, brief, 2 * args.timeout + 30, env)
    result = {"exit_code": code, "seconds": round(time.monotonic() - start, 3), "tokens": None,
              "model_verified": None}
    try:
        receipt = json.loads(stdout)
        if isinstance(receipt, dict) and isinstance(receipt.get("blocking"), list):
            result["receipt"] = receipt
    except ValueError:
        pass
    if "receipt" not in result:
        result["diagnostic"] = (stderr or stdout).strip()[-1000:]
    task = result.get("receipt", {}).get("task")
    try:
        provider, row = attempts_for(args.launcher, root, env, task)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        result["metrics_error"] = str(error)
        return result
    if provider is not None and provider != args.provider:
        raise ValueError(f"Expected launcher for {args.provider}, got {provider}")
    if row:
        attempts = export_attempts(row["attempts"])
        result.update(tokens=total_tokens(row) if attempts else 0, attempts=attempts)
        if attempts and all(attempt["model"] is not None for attempt in attempts):
            result["model_verified"] = all(attempt["requested_model"] == attempt["model"] == args.model
                                           for attempt in attempts)
    return result


def run_pair(args, parent, env, name, provider, case, history, replay, order, iteration):
    pair = {"case": name, "language": case["language"], "provider": provider, "iteration": iteration,
            "order": list(order), "base": history["base"], "latest_paths": history["latest_paths"], "arms": {}}
    for arm in order:
        rounds = []
        for index, head in enumerate(history["heads"]):
            base = history["heads"][0] if index == 1 and arm == "latest-diff" else history["base"]
            if replay is not None:
                result = replay_round(replay, name, provider, arm, index, base, head, history)
            else:
                reuse = arm == "reusable-evidence" and index == 1
                root = parent / f"{arm}-{0 if reuse else index}"
                if not reuse:
                    actual_base = start_history(root, env, case)
                    if actual_base != history["base"]:
                        raise ValueError(f"{name}: mismatched PR base")
                    if index == 1:
                        seed = commit(root, env, case["rounds"][0], "Review round 1")
                        if seed != history["heads"][0]:
                            raise ValueError(f"{name}: mismatched prior head")
                if commit(root, env, case["rounds"][index], f"Review round {index + 1}") != head:
                    raise ValueError(f"{name}: mismatched review head")
                result = live_round(args, root, env, parent / f"data-{arm}-{index}", case["brief"], base, arm, index)
                if git(env, root, "status", "--porcelain") or git(env, root, "rev-parse", "HEAD") != head:
                    raise ValueError(f"{name}: reviewer modified the checkout")
            rounds.append(score_round(provider, base, head, history["verdicts"][index], result,
                                      incremental=arm == "reusable-evidence" and index == 1))
        pair["arms"][arm] = {"rounds": rounds}
    first, latest = pair["arms"]["reusable-evidence"]["rounds"]
    pair["consumer_evidence"] = evidence_status(first, latest, history)
    return pair


def summarize(pairs):
    summary = {}
    for arm in ARMS:
        reviews = [pair["arms"][arm]["rounds"] for pair in pairs]
        rounds = [review for history in reviews for review in history]
        latest = [review[-1] for review in reviews]
        accepted = sum(review["accepted"] for review in latest)
        known = [review["tokens"] for review in rounds if review["tokens"] is not None]
        tokens = sum(known) if len(known) == len(rounds) else None
        summary[arm] = {"pairs": len(pairs), "accepted": accepted,
                        "escaped_defects": sum(review["escaped_defect"] for review in rounds),
                        "false_blocks": sum(review["oracle"] == "approve" and review["verdict"] == "block"
                                            for review in rounds),
                        "review_errors": sum(review["verdict"] == "error" or not review["receipt_current"]
                                             for review in rounds),
                        "rounds_with_tokens": len(known), "tokens": tokens,
                        "tokens_per_accepted": round(tokens / accepted, 1) if accepted and tokens is not None else None}
        if any("model_verified" in review for review in rounds):
            summary[arm]["model_mismatches"] = sum(review["model_verified"] is False for review in rounds)
            summary[arm]["model_unobserved"] = sum(review["model_verified"] is None for review in rounds)
    control = summary["full-pr"]
    summary["compared_to_full_pr"] = {}
    for arm in ARMS[1:]:
        candidate = summary[arm]
        before, after = control["tokens_per_accepted"], candidate["tokens_per_accepted"]
        summary["compared_to_full_pr"][arm] = {
            "accepted_delta": candidate["accepted"] - control["accepted"],
            "escaped_defects_delta": candidate["escaped_defects"] - control["escaped_defects"],
            "tokens_per_accepted_delta": round(after - before, 1) if before is not None and after is not None else None,
        }
    required = [pair["consumer_evidence"] for pair in pairs if pair["consumer_evidence"]["expected"]]
    summary["consumer_evidence"] = {
        "required": len(required), "delta_reported": sum(row["latest_paths_reported"] for row in required),
        "linked": sum(bool(row["linked_dependencies"]) for row in required),
        "confirmed": sum(row["invalidation_confirmed"] for row in required),
    }
    return summary


def make_report(args, providers, pairs, provenance):
    summary = {}
    for provider in providers:
        selected = [pair for pair in pairs if pair["provider"] == provider]
        summary[provider] = {"all": summarize(selected), **{
            language: summarize([pair for pair in selected if pair["language"] == language]) for language in LANGUAGES
        }}
        overall = summary[provider]["all"]
        control, candidate = overall["full-pr"], overall["reusable-evidence"]
        before, after = control["tokens_per_accepted"], candidate["tokens_per_accepted"]
        complete = not args.offline and all(
            len({p["case"] for p in selected if p["language"] == lang}) >= 5 for lang in LANGUAGES
        ) and len(selected) == len(provenance["cases"]) * args.runs
        comparable = complete and all(
            arm["review_errors"] == 0 and arm.get("model_mismatches") == 0 and arm.get("model_unobserved") == 0
            for arm in (overall[name] for name in ARMS)
        ) and before and after is not None
        summary[provider]["qualification"] = {
            "complete": complete, "reduction_percent": round(100 * (1 - after / before), 2) if before and after is not None else None,
            "meets_target": bool(after <= 0.8 * before and candidate["accepted"] >= control["accepted"]
                                 and candidate["escaped_defects"] <= control["escaped_defects"]) if comparable else None,
        }
    return {"version": 1, "source": "synthetic-replay" if args.offline else "live",
            "split": "holdout", "human_measurements": "unperformed", "provenance": provenance,
            "pairs": pairs, "summary": summary}


def main():
    cases = read_fixture("cases.json")
    oracles = read_fixture("oracles.json")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true", help="replay synthetic receipts and run the independent oracles")
    mode.add_argument("--provider", choices=PROVIDERS, help="collect a live campaign using real model quota")
    parser.add_argument("--launcher", type=lambda value: Path(value).resolve())
    parser.add_argument("--model", help="exact model ID for a live campaign")
    parser.add_argument("--results", type=Path, help="new results file (stdout for replay by default)")
    parser.add_argument("--case", choices=sorted(cases), action="append")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=180, help="seconds per live review invocation")
    args = parser.parse_args()
    if args.offline and (args.launcher or args.model):
        parser.error("offline replay takes no launcher or model")
    if not args.offline and not (args.launcher and args.model and args.results):
        parser.error("live campaigns require --launcher, --model and --results")
    if args.results and args.results.exists():
        parser.error("use a new results file")
    if args.runs < 1 or not 1 <= args.timeout <= 3600:
        parser.error("expected at least one run and a timeout from 1 to 3600 seconds")
    names = list(dict.fromkeys(args.case or sorted(cases)))
    replay = read_fixture("replay.json") if args.offline else None
    providers = PROVIDERS if args.offline else (args.provider,)
    env = git_environment()
    try:
        provenance = {"fixture_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                        for path in sorted(FIXTURES.glob("*.json"))},
                      "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                      "cases": names, "runs": args.runs}
        if not args.offline:
            with tempfile.TemporaryDirectory(prefix="orquesta-review-preflight-") as folder:
                help_text = subprocess.run([str(args.launcher), "review", "--help"], cwd=folder, env=env,
                                           check=True, capture_output=True, encoding="utf-8", timeout=15).stdout
                if "--full" not in help_text or "--incremental" not in help_text:
                    raise ValueError("Use the review-rounds launcher with public review --full and --incremental support")
                provider, _ = attempts_for(args.launcher, Path(folder), {**env, "ORQUESTA_DATA": folder}, None)
                if provider != args.provider:
                    raise ValueError(f"Launcher metrics identify {provider!r}, expected {args.provider}")
            provenance.update(revision=git(env, ROOT, "rev-parse", "HEAD"), model=args.model,
                              launcher_sha256=hashlib.sha256(args.launcher.read_bytes()).hexdigest(),
                              cli_version=subprocess.run([args.provider, "--version"], env=env, check=True,
                                                         capture_output=True, encoding="utf-8", timeout=15).stdout.strip(),
                              timeout_seconds=args.timeout)
        with tempfile.TemporaryDirectory(prefix="orquesta-review-oracles-") as folder:
            histories = {name: qualify_case(Path(folder) / name, env, name, cases[name], oracles[name]) for name in names}
        pairs = []
        for provider in providers:
            for iteration in range(args.runs):
                for index, name in enumerate(names):
                    offset = (iteration + index) % len(ARMS)
                    order = ARMS[offset:] + ARMS[:offset]
                    with tempfile.TemporaryDirectory(prefix="orquesta-review-pair-") as folder:
                        pairs.append(run_pair(args, Path(folder), env, name, provider, cases[name], histories[name],
                                              replay, order, iteration + 1))
                    if args.results and not args.offline:
                        write_json(args.results, make_report(args, providers, pairs, provenance))
                        print(f"{provider} · {name} · repeat {iteration + 1}/{args.runs}", file=sys.stderr, flush=True)
        report = make_report(args, providers, pairs, provenance)
        if args.results:
            write_json(args.results, report)
        else:
            print(json.dumps(report, indent=2, ensure_ascii=True))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        detail = getattr(error, "stderr", None)
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        parser.exit(1, f"Review benchmark failed: {detail.strip() if detail else error}\n")


if __name__ == "__main__":
    main()
