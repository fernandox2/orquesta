"""Verify saved benchmark patches and optionally regrade the disputed quantity boundary."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from benchmark import CASES, HOLDOUT, capture_change, init_project, judge
from orquesta_benchmark import compare_experiments
from orquesta_policy import read_policy, snapshot, write_json


def replay(project, case, trial, arm, env):
    evidence = arm["change"]
    patch = evidence["patch"].encode("utf-8", "surrogateescape")
    if hashlib.sha256(patch).hexdigest() != evidence["patch_sha256"]:
        raise ValueError("The patch does not match its digest")
    if arm["tokens"] is not None and sum(sum(a["usage"].values()) for a in arm["attempts"]) != arm["tokens"]:
        raise ValueError("The attempt usage does not match the total")
    if not patch and arm["grader"]["status"] == "skipped":
        return False
    base = init_project(case, project, env)
    if base != trial["base"]:
        raise ValueError("The fixture does not match its saved base")
    subprocess.run(["git", "apply", "--index", "-"], cwd=project, env=env, input=patch, check=True)
    change, _ = capture_change(project, env, base, False)
    if change["tree"] != evidence["tree"]:
        raise ValueError("The replay does not match the saved tree")
    report = evidence.get("verification")
    if report:
        current = snapshot(project, base, read_policy(project, base, allow_local=False))
        if report["fingerprint"] != current["fingerprint"]:
            raise ValueError("The verification does not match the saved change")
        receipt = report.get("review")
        if receipt and receipt.get("required", True):
            editors = {a["session"] for a in arm["attempts"] if a["stage"] in ("implement", "retry")}
            if receipt["fingerprint"] != current["fingerprint"] or receipt["base"] != base or receipt["session"] in editors:
                raise ValueError("Invalid independent review receipt")
    observed = judge(case, project, env, trial["budget_seconds"])
    if observed["status"] != arm["grader"]["status"]:
        raise ValueError("The replay did not reproduce the grader verdict")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--quantity-sensitivity", action="store_true")
    args = parser.parse_args()
    if args.source.resolve() == args.output.resolve():
        parser.error("write the replay report to a separate file")
    trials = json.loads(args.source.read_text(encoding="utf-8"))["pairs"]
    env = {
        **os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
    }
    regraded = []
    result = {"replayed_patches": 0}
    with tempfile.TemporaryDirectory(prefix="orquesta-replay-") as folder:
        root = Path(folder)
        adjusted = root / "adjusted"
        if args.quantity_sensitivity:
            shutil.copytree(HOLDOUT / "python-quantity", adjusted)
            grader = adjusted / "grader/test_hidden.py"
            original = grader.read_text(encoding="utf-8")
            if original.count(', "00"') != 1:
                raise ValueError('Could not identify the disputed "00" assertion')
            grader.write_text(original.replace(', "00"', ''), encoding="utf-8")
            result.update({
                "case": "python-quantity", "omitted_assertion": 'reject the ASCII string "00"',
                "adjusted_grader_sha256": hashlib.sha256(grader.read_bytes()).hexdigest(),
            })
        for trial in trials:
            name = trial["case"]
            case = HOLDOUT / name if (HOLDOUT / name).is_dir() else CASES / name
            for arm_name in trial["order"]:
                arm = trial[arm_name]
                with tempfile.TemporaryDirectory(dir=root) as temp:
                    project = Path(temp) / "project"
                    if not replay(project, case, trial, arm, env):
                        continue
                    result["replayed_patches"] += 1
                    if args.quantity_sensitivity and name == "python-quantity":
                        grade = judge(adjusted, project, env, trial["budget_seconds"])
                        regraded.append({
                            "trial": trial["trial"], "arm": arm_name, "patch_sha256": arm["change"]["patch_sha256"],
                            "original_grade": arm["grader"]["status"], "adjusted_grade": grade["status"],
                        })
                        passes = arm["status"] == "accepted" and arm["exit_code"] == 0 and arm["within_budget"]
                        arm["accepted"] = passes and grade["status"] == "pass"
                        arm["escaped_defects"] = int(passes and grade["status"] == "fail")
                        arm["grader"] = grade
    result.update({"regraded": regraded, "experiments": compare_experiments(trials)})
    write_json(args.output, result)
    print(f"Verified {result['replayed_patches']} patches. Regraded {len(regraded)} with the adjusted quantity grader.")


if __name__ == "__main__":
    main()
