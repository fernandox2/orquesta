"""Compare three review scopes against the same held-out PR histories."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from benchmark import ROOT, attempts_for, export_attempts, git, process_output, total_tokens, write_json
import review_runtime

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


def oracle_values(root, env, language, inputs):
    output = subprocess.run([*PROBES[language], json.dumps(inputs)], cwd=root, env=env,
                            capture_output=True, encoding="utf-8", check=True, timeout=15).stdout
    return json.loads(output)


def oracle_verdict(root, env, language, checks):
    inputs, expected = zip(*checks)
    return "approve" if json.dumps(oracle_values(root, env, language, inputs)) == json.dumps(list(expected)) else "block"


def scope_fingerprint(root, env, base, head):
    # Use the immutable fixture trees, independently of the reviewer's working copy and receipt.
    effective_policy = json.loads(git(env, root, "show", f"{base}:.orquesta.json"))
    changed = sorted(filter(None, git(env, root, "diff", "--name-only", "--no-renames", "-z", base, head).split("\0")))
    tree = git(env, root, "ls-tree", "-r", "-z", head, "--", *changed)
    entries = []
    for line in filter(None, tree.split("\0")):
        metadata, name = line.split("\t", 1)
        mode, object_type, blob = metadata.split()
        if object_type != "blob" or mode not in ("100644", "100755"):
            raise ValueError("The review fixtures must use regular source files")
        entries.append((name, mode, blob))
    if sorted(name for name, _, _ in entries) != changed:
        raise ValueError("Unexpected deleted file in a held-out review scope")
    return hashlib.sha256(json.dumps([base, effective_policy, sorted(entries)], sort_keys=True).encode()).hexdigest()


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
    fingerprints = {(start, end): scope_fingerprint(root, env, start, end)
                    for start, end in [(base, heads[0]), (base, heads[1]), tuple(heads)]}
    return {"base": base, "heads": heads, "latest_paths": latest_paths, "verdicts": verdicts[1:], "fingerprints": fingerprints,
            "changed_test": changed_test, "invalidation_expected": oracle["invalidation"] == "required"}


def score_round(provider, base, head, expected, result, fingerprint, incremental=False):
    receipt = result.get("receipt") or {}
    blocking = receipt.get("blocking")
    code = result["exit_code"]
    verdict = "error"
    if isinstance(blocking, list) and code == int(bool(blocking)):
        verdict = "block" if blocking else "approve"
    current = all(receipt.get(key) == value for key, value in
                  (("version", 1), ("provider", provider), ("base", base), ("head", head)))
    current = current and receipt.get("mode") in (("full", "full-fallback", "compact", "delta") if incremental else ("full",))
    current = current and bool(receipt.get("session")) and receipt.get("fingerprint") == fingerprint
    detection = None
    if expected == "block":
        if not current or verdict == "error":
            detection = "unavailable"
        else:
            detection = "pending" if verdict == "block" else "missed"
    return {**result, "review_base": base, "head": head, "oracle": expected, "verdict": verdict,
            "receipt_current": current, "expected_fingerprint": fingerprint, "accepted": current and verdict == expected == "approve",
            "defect_detection": detection,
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
            "delta_applied": bool(same_seed and scope_changed and latest.get("mode") == comparison.get("scope") == "delta"),
            "invalidation_confirmed": scope_changed and bool(affected) and all(state == "changed" for state in affected)}


def replay_round(replay, case_name, provider, arm, index, base, head, history):
    # Synthetic observations are stored separately from the acceptance oracle.
    profile = replay["providers"][provider]
    case = replay["latest"][case_name]
    blocked = index == 1 and arm in case[provider]
    fingerprint = history["fingerprints"][base, head]
    consumer = "view.ts" if case_name.startswith("ts-") else "view.py"
    witness = history.get("changed_test")
    claim = {"kind": "claim", "statement": "The check or caller exercises the normalization helper.",
             "dependencies": [{"role": "test" if witness else "consumer", "path": witness or consumer}]}
    receipt = {"version": 1, "provider": provider, "head": head, "base": base, "mode": "full",
               "session": f"{provider}-{arm}-{index}",
               "fingerprint": fingerprint, "claims": [claim],
               "blocking": [{"path": consumer, "line": 4, "message": "Observed behavior differs from the brief."}]
               if blocked else []}
    if index == 1 and arm == "reusable-evidence":
        receipt["comparison"] = {
            "previous_fingerprint": history["fingerprints"][base, history["heads"][0]],
            "changed_paths": history["latest_paths"],
            "claims": [{**claim, "dependencies": [{**claim["dependencies"][0], "state": case["witness"][provider]}]}],
        }
    return {"receipt": receipt, "exit_code": int(blocked),
            "tokens": profile["seed"] if index == 0 else profile[arm]}


def live_round(args, root, env, data_dir, brief, base, arm, index):
    env = {**env, "ORQUESTA_DATA": str(data_dir), "ORQUESTA_BENCHMARK": "1", "ORQUESTA_EXPERIMENTAL": "1"}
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
                                      history["fingerprints"][base, head],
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
                        "confirmed_detections": sum(review["defect_detection"] == "detected" for review in rounds),
                        "known_misses": sum(review["defect_detection"] in ("missed", "unsupported") for review in rounds),
                        "unsupported_blocks": sum(review["defect_detection"] == "unsupported" for review in rounds),
                        "pending_adjudications": sum(review["defect_detection"] == "pending" for review in rounds),
                        "false_blocks": sum(review["oracle"] == "approve" and review["verdict"] == "block"
                                            for review in rounds),
                        "review_errors": sum(review["verdict"] == "error" or not review["receipt_current"]
                                             for review in rounds),
                        "rounds_with_tokens": len(known), "tokens": tokens,
                        "tokens_per_accepted": round(tokens / accepted, 1) if accepted and tokens is not None else None}
        if any("model_verified" in review for review in rounds):
            summary[arm]["model_mismatches"] = sum(review["model_verified"] is False for review in rounds)
            summary[arm]["model_unobserved"] = sum(review["model_verified"] is None for review in rounds)
            summary[arm]["rounds_without_attempts"] = sum(not review.get("attempts") for review in rounds)
    control = summary["full-pr"]
    summary["compared_to_full_pr"] = {}
    for arm in ARMS[1:]:
        candidate = summary[arm]
        before, after = control["tokens_per_accepted"], candidate["tokens_per_accepted"]
        paired_quality = []
        for pair in pairs:
            ref = pair["arms"]["full-pr"]["rounds"]
            trial = pair["arms"][arm]["rounds"]
            comparisons = list(enumerate(zip(ref, trial), 1))
            new_misses = [i for i, (left, right) in comparisons if left["defect_detection"] == "detected"
                          and right["defect_detection"] in ("missed", "unsupported")]
            # An unsupported block still kept a defective head out. A new false approval
            # is a separate regression even when neither arm diagnosed the cause.
            new_false_approvals = [i for i, (left, right) in comparisons
                                   if right["receipt_current"] and right["escaped_defect"]
                                   and not (left["receipt_current"] and left["escaped_defect"])]
            new_errors = [i for i, (left, right) in comparisons if left["receipt_current"] and left["verdict"] != "error"
                          and (not right["receipt_current"] or right["verdict"] == "error")]
            paired_quality.append({
                "case": pair["case"], "iteration": pair["iteration"],
                "control_detection": ref[-1]["defect_detection"], "candidate_detection": trial[-1]["defect_detection"],
                "new_miss": bool(new_misses), "new_miss_rounds": new_misses,
                "new_false_approval_rounds": new_false_approvals, "new_review_error_rounds": new_errors,
                "new_false_block_rounds": [i for i, (left, right) in comparisons
                                           if left["accepted"] and right["receipt_current"] and right["verdict"] == "block"],
            })
        summary["compared_to_full_pr"][arm] = {
            "accepted_delta": candidate["accepted"] - control["accepted"],
            "escaped_defects_delta": candidate["escaped_defects"] - control["escaped_defects"],
            "known_misses_delta": candidate["known_misses"] - control["known_misses"],
            "tokens_per_accepted_delta": round(after - before, 1) if before is not None and after is not None else None,
            "paired_quality": paired_quality,
            "new_misses": sum(len(row["new_miss_rounds"]) for row in paired_quality),
            "new_false_approvals": sum(len(row["new_false_approval_rounds"]) for row in paired_quality),
            "new_review_errors": sum(len(row["new_review_error_rounds"]) for row in paired_quality),
            "new_false_blocks": sum(len(row["new_false_block_rounds"]) for row in paired_quality),
        }
    required = [pair["consumer_evidence"] for pair in pairs if pair["consumer_evidence"]["expected"]]
    summary["consumer_evidence"] = {
        "required": len(required), "delta_reported": sum(row["latest_paths_reported"] for row in required),
        "linked": sum(bool(row["linked_dependencies"]) for row in required),
        "confirmed": sum(row["invalidation_confirmed"] for row in required),
    }
    summary["evidence_use"] = {
        "seed_bound": sum(bool(p["consumer_evidence"].get("comparison_bound_to_seed")) for p in pairs),
        "delta_applied": sum(bool(p["consumer_evidence"].get("delta_applied")) for p in pairs),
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
        expected_pairs = {(name, iteration) for name in provenance["cases"] for iteration in range(1, args.runs + 1)}
        completed_pairs = {(pair["case"], pair["iteration"]) for pair in selected}
        complete = not args.offline and all(
            len({p["case"] for p in selected if p["language"] == lang}) >= 5 for lang in LANGUAGES
        ) and len(selected) == len(expected_pairs) and completed_pairs == expected_pairs
        measurements_complete = complete and all(
            arm["review_errors"] == 0 and arm["rounds_with_tokens"] == 2 * len(selected)
            and arm.get("model_mismatches") == arm.get("model_unobserved") == arm.get("rounds_without_attempts") == 0
            for arm in (overall[name] for name in ARMS)
        ) and before and after is not None
        blockers = []
        composition = provenance.get("composition", {})
        origins = list(composition["sources"].values()) if composition else [provenance]
        if not all(review_runtime.verified(origin, provider) for origin in origins):
            blockers.append("unverified-runtime-package")
        if composition.get("mixed"):
            blockers.append("mixed-provenance")
        for lang in LANGUAGES:
            group = summary[provider][lang]
            use, coverage = group["evidence_use"], group["consumer_evidence"]
            if not use["seed_bound"]:
                blockers.append(f"{lang}:missing-seed-comparison")
            if not use["delta_applied"]:
                blockers.append(f"{lang}:no-applied-delta")
            if not coverage["required"] or coverage["confirmed"] != coverage["required"]:
                blockers.append(f"{lang}:required-invalidation-unconfirmed")
        if any(overall[name]["pending_adjudications"] for name in ARMS):
            blockers.append("pending-adjudication")
        if not measurements_complete:
            blockers.append("incomplete-measurements")
        comparable = not blockers
        paired = overall["compared_to_full_pr"]["reusable-evidence"]
        summary[provider]["qualification"] = {
            "complete": complete, "reduction_percent": round(100 * (1 - after / before), 2) if measurements_complete else None,
            "blockers": blockers,
            "meets_target": bool(after <= 0.8 * before and candidate["accepted"] >= control["accepted"]
                                 and paired["new_misses"] == 0 and paired["new_false_approvals"] == 0
                                 and paired["new_false_blocks"] == 0) if comparable else None,
        }
    return {"version": 2, "source": "synthetic-replay" if args.offline else "live",
            "split": "holdout", "human_measurements": "unperformed", "provenance": provenance,
            "pairs": pairs, "summary": summary}


def replace_pairs(prior, replacement, names, original_hash, replacement_hash):
    original = prior["provenance"]
    rerun = replacement["provenance"]
    if (prior["source"] != replacement["source"] or original["runs"] != rerun["runs"]
            or "composition" in original or "composition" in rerun):
        raise ValueError("Use two raw campaigns with matching source type and repeat counts")
    def by_key(pairs):
        indexed = {(pair["provider"], pair["case"], pair["iteration"]): pair for pair in pairs}
        if len(indexed) != len(pairs):
            raise ValueError("Duplicate pair in campaign")
        return indexed
    originals, replacements = by_key(prior["pairs"]), by_key(replacement["pairs"])
    requested = {(provider, name, iteration) for provider in {key[0] for key in originals} for name in names
                 for iteration in range(1, original["runs"] + 1)}
    if not requested <= originals.keys() or not requested <= replacements.keys():
        raise ValueError("Each requested case must have a complete pair in both files for each provider and repeat")
    differing = sorted(k for k in (original.keys() | rerun.keys()) - {"cases", "runtime_package"} if original.get(k) != rerun.get(k))
    if (original.get("runtime_package") or {}).get("sha256") != (rerun.get("runtime_package") or {}).get("sha256"):
        differing.append("runtime_package")
    # The replacement corpus is used only to re-run oracles. Each pair retains its collection provenance.
    provenance = {k: v for k, v in original.items() if k not in differing}
    provenance["scoring_fixture_sha256"] = rerun["fixture_sha256"]
    provenance["composition"] = {"mixed": bool(differing), "differing_fields": differing, "replaced_cases": sorted(names),
                                 "original_sha256": original_hash, "replacement_sha256": replacement_hash,
                                 "sources": {original_hash: original, replacement_hash: rerun}}
    pairs = [{**(replacements[key] if key in requested else originals[key]),
              "source_sha256": replacement_hash if key in requested else original_hash} for key in originals]
    return {**prior, "pairs": pairs, "provenance": provenance}


def frozen_fixtures(provenance, directory):
    if provenance.get("composition"):
        sources = provenance["composition"]
        provenance = sources["sources"][sources["replacement_sha256"]]
    expected = provenance["fixture_sha256"]
    result = []
    for name in ("cases.json", "oracles.json"):
        path = (directory or FIXTURES) / name
        contents = path.read_bytes() if path.is_file() else b""
        revision = provenance.get("revision") or ""
        if (not directory and hashlib.sha256(contents).hexdigest() != expected[name] and len(revision) in (40, 64)
                and all(char in "0123456789abcdef" for char in revision)):
            recovered = subprocess.run(["git", "show", f"{revision}:benchmark/review-rounds/{name}"], cwd=ROOT,
                                       env=git_environment(), capture_output=True, timeout=15)
            if recovered.returncode == 0:
                contents = recovered.stdout
        if hashlib.sha256(contents).hexdigest() != expected[name]:
            raise ValueError(f"Supply the frozen fixture directory for {name} with SHA-256 {expected[name]}")
        result.append(json.loads(contents))
    return result


def rescore(args):
    raw = args.rescore.read_bytes()
    prior = json.loads(raw)
    if prior["source"] not in ("live", "synthetic-replay") or prior["version"] not in (1, 2):
        raise ValueError("Unrecognized review campaign")
    def attach_runtime(document, directory):
        if directory:
            providers = {p["provider"] for p in document["pairs"]}
            if document["source"] != "live" or len(providers) != 1 or document["provenance"].get("composition"):
                raise ValueError("Bind the frozen archive to a raw live campaign from one provider")
            review_runtime.bind_package(document["provenance"], directory, providers.pop(), ROOT)
    if args.replace_from:
        rerun = args.replace_from.read_bytes()
        replacement = json.loads(rerun)
        attach_runtime(prior, args.original_package)
        attach_runtime(replacement, args.frozen_package)
        previous_corpus = frozen_fixtures(prior["provenance"], args.original_fixtures)
        cases, oracles = frozen_fixtures(replacement["provenance"], args.fixtures_dir)
        for name in {p["case"] for p in prior["pairs"]} - set(args.case):
            if cases[name] != previous_corpus[0][name] or oracles[name] != previous_corpus[1][name]:
                raise ValueError(f"{name} changed in the new corpus; explicitly replace its pair or retain the original campaign")
        prior = replace_pairs(prior, replacement, args.case, hashlib.sha256(raw).hexdigest(),
                              hashlib.sha256(rerun).hexdigest())
    else:
        attach_runtime(prior, args.frozen_package)
        cases, oracles = frozen_fixtures(prior["provenance"], args.fixtures_dir)
    provenance = prior["provenance"]
    args.runs = provenance["runs"]
    args.offline = prior["source"] == "synthetic-replay"
    pairs = prior["pairs"]
    providers = sorted({p["provider"] for p in pairs})
    # Rebuild the reviewed commits independently; keep oracle data outside the model's checkout.
    case_evidence, histories = {}, {}
    env = git_environment()
    with tempfile.TemporaryDirectory(prefix="orquesta-adjudication-") as folder:
        for name in sorted({p["case"] for p in pairs}):
            root = Path(folder) / name
            case = cases[name]
            histories[name] = qualify_case(root, env, name, case, oracles[name])
            if oracles[name]["latest"] == "block":
                checks = oracles[name]["checks"]
                values = oracle_values(root, env, case["language"], [item[0] for item in checks])
                source = {**case["base"], **case["rounds"][0], **case["rounds"][1]}
                case_evidence[name] = {
                    "head": histories[name]["heads"][-1], "requirements": case["brief"], "source": source,
                    "witnesses": [{"input": arg, "expected": expected, "observed": observed}
                                  for (arg, expected), observed in zip(checks, values)
                                  if json.dumps(expected) != json.dumps(observed)],
                }
    entries, linked = {}, {}
    for pair in pairs:
        name = pair["case"]
        history = histories[name]
        if pair["base"] != history["base"] or pair["latest_paths"] != history["latest_paths"]:
            raise ValueError(f"Campaign metadata differs from the frozen {name} history")
        for arm in ARMS:
            rounds = pair["arms"][arm]["rounds"]
            if len(rounds) != 2:
                raise ValueError(f"Expected two rounds for {name}")
            for index, head in enumerate(history["heads"]):
                base = history["heads"][0] if arm == "latest-diff" and index == 1 else history["base"]
                old = rounds[index]
                if old["head"] != head or old["review_base"] != base or old["oracle"] != history["verdicts"][index]:
                    raise ValueError(f"Incorrect recorded review scope for {name}")
                old.pop("adjudication", None)
                review = rounds[index] = score_round(pair["provider"], base, head, history["verdicts"][index],
                                                      old, history["fingerprints"][base, head],
                                                      incremental=arm == "reusable-evidence" and index == 1)
                if review["defect_detection"] != "pending":
                    continue
                findings = review["receipt"]["blocking"]
                identity = json.dumps([name, head, findings], sort_keys=True).encode()
                key = hashlib.sha256(identity).hexdigest()
                # Identical findings on the exact same head receive one blinded decision.
                entries[key] = {"id": key, "case": name, "findings": findings}
                linked.setdefault(key, []).append(review)
        seed, final = pair["arms"]["reusable-evidence"]["rounds"]
        pair["consumer_evidence"] = evidence_status(seed, final, history)
    digest = hashlib.sha256(raw).hexdigest()
    blind_entries = {key: {**entry, "findings": [{field: finding[field] for field in ("path", "line", "message")}
                                                 for finding in entry["findings"]]} for key, entry in entries.items()}
    if args.export_adjudication:
        cards = [{**blind_entries[key], "decision": "", "finding": None, "witness": None, "reason": ""} for key in sorted(entries)]
        write_json(args.export_adjudication, {"version": 2, "campaign_sha256": digest, "assessor": "",
                                              "cases": case_evidence, "entries": cards})
        return
    if args.adjudication:
        sheet = json.loads(args.adjudication.read_bytes())
        if sheet.get("version") not in (1, 2):
            raise ValueError("Unknown adjudication sheet version")
        expected_cards = blind_entries if sheet["version"] == 2 else entries
        assessor = sheet["assessor"]
        if (sheet["campaign_sha256"] != digest or sheet["cases"] != case_evidence
                or not isinstance(assessor, str) or not assessor.strip()):
            raise ValueError("Adjudication must identify its assessor and match the original campaign and oracle")
        cards = sheet["entries"]
        if len(cards) != len(entries) or {card["id"] for card in cards} != set(entries):
            raise ValueError("Missing, duplicate or foreign adjudication card")
        for card in cards:
            key = card["id"]
            if any(card[k] != v for k, v in expected_cards[key].items()):
                raise ValueError(f"Findings or case changed on card {key}")
            decision = card["decision"]
            if not decision:
                continue
            if decision not in ("detected", "unsupported") or not isinstance(card["reason"], str) or not card["reason"].strip():
                raise ValueError(f"Supply an independent decision and rationale on card {key}")
            if decision == "detected":
                case = case_evidence[card["case"]]
                for field, items in (("finding", card["findings"]), ("witness", case["witnesses"])):
                    if type(card[field]) is not int or not 1 <= card[field] <= len(items):
                        raise ValueError(f"Select a valid one-based {field} on card {key}")
                finding = card["findings"][card["finding"] - 1]
                lines = case["source"].get(finding["path"], "").splitlines()
                if type(finding["line"]) is not int or not 1 <= finding["line"] <= len(lines):
                    raise ValueError(f"Finding cites a location outside the reviewed source on card {key}")
            for review in linked[key]:
                review["defect_detection"] = decision
                review["adjudication"] = {k: card[k] for k in ("id", "decision", "finding", "witness", "reason")}
                review["adjudication"]["assessor"] = assessor
    report = make_report(args, providers, pairs, provenance)
    report["scoring"] = {"campaign_sha256": digest, "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                         "adjudication_sha256": hashlib.sha256(args.adjudication.read_bytes()).hexdigest()
                         if args.adjudication else None}
    write_json(args.results, report)


def main():
    cases = read_fixture("cases.json")
    oracles = read_fixture("oracles.json")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true", help="replay synthetic receipts and run the independent oracles")
    mode.add_argument("--provider", choices=PROVIDERS, help="collect a live campaign using real model quota")
    mode.add_argument("--rescore", type=Path, metavar="RAW", help="rescore existing receipts locally without a model")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--export-adjudication", type=Path, metavar="SHEET", help="write a blinded finding review sheet")
    action.add_argument("--adjudication", type=Path, metavar="SHEET", help="apply independently adjudicated findings")
    action.add_argument("--replace-from", type=Path, metavar="RERUN", help="replace complete pairs for the named --case values")
    parser.add_argument("--fixtures-dir", type=Path, help="archived fixtures for rescoring if unavailable from Git")
    parser.add_argument("--original-fixtures", type=Path, help="archived original corpus when combining two campaigns")
    parser.add_argument("--frozen-package", type=Path, help="frozen plugin directory used for a legacy live campaign")
    parser.add_argument("--original-package", type=Path, help="frozen original plugin directory when combining two campaigns")
    parser.add_argument("--launcher", type=lambda value: Path(value).resolve())
    parser.add_argument("--model", help="exact model ID for a live campaign")
    parser.add_argument("--results", type=Path, help="new results file (stdout for replay by default)")
    parser.add_argument("--case", choices=sorted(cases), action="append")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=180, help="seconds per live review invocation")
    args = parser.parse_args()
    if args.rescore:
        if bool(args.export_adjudication) == bool(args.results) or args.launcher or args.model:
            parser.error("rescore takes either --export-adjudication SHEET or --results NEW [--adjudication SHEET]")
        if (bool(args.case) != bool(args.replace_from) or (args.replace_from and not args.results)
                or ((args.original_fixtures or args.original_package) and not args.replace_from)):
            parser.error("replace pairs with --rescore RAW --replace-from RERUN --case NAME [--case NAME] --results NEW")
        output = args.export_adjudication or args.results
        if output.exists():
            parser.error("use a new output file")
        try:
            rescore(args)
        except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
            parser.exit(1, f"Cannot rescore campaign: {error}\n")
        return
    if any((args.adjudication, args.export_adjudication, args.replace_from, args.fixtures_dir, args.original_fixtures,
            args.frozen_package, args.original_package)):
        parser.error("adjudication options require --rescore RAW")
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
            package_dir = args.launcher.parent.parent
            with tempfile.TemporaryDirectory(prefix="orquesta-review-preflight-") as folder:
                help_text = subprocess.run([str(args.launcher), "review", "--help"], cwd=folder, env=env,
                                           check=True, capture_output=True, encoding="utf-8", timeout=15).stdout
                if "--full" not in help_text or "--incremental" not in help_text:
                    raise ValueError("Use the review-rounds launcher with public review --full and --incremental support")
                provider, _ = attempts_for(args.launcher, Path(folder), {**env, "ORQUESTA_DATA": folder}, None)
                if provider != args.provider:
                    raise ValueError(f"Launcher metrics identify {provider!r}, expected {args.provider}")
            executable = shutil.which(args.provider, path=env["PATH"])
            if not executable:
                raise ValueError(f"Could not find the {args.provider} CLI")
            provenance.update(revision=git(env, ROOT, "rev-parse", "HEAD"), model=args.model,
                              launcher_sha256=hashlib.sha256(args.launcher.read_bytes()).hexdigest(),
                              cli_version=subprocess.run([executable, "--version"], env=env, check=True,
                                                         capture_output=True, encoding="utf-8", timeout=15).stdout.strip(),
                              timeout_seconds=args.timeout)
            review_runtime.bind_package(provenance, package_dir, args.provider, ROOT, at_collection=True)
            package = provenance["runtime_package"]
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
                        observed_package = review_runtime.identify(package_dir, provider)
                        changed = observed_package["sha256"] != package["sha256"]
                        if changed:
                            files, current_files = package["files"], observed_package["files"]
                            changed_files = sorted(name for name in files.keys() | current_files.keys()
                                                   if files.get(name) != current_files.get(name))
                            package.update(verification="changed-during-run", observed_sha256=observed_package["sha256"],
                                           changed_files=changed_files)
                        write_json(args.results, make_report(args, providers, pairs, provenance))
                        if changed:
                            raise ValueError("Saved observations; runtime changed during collection: " + ", ".join(changed_files))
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
