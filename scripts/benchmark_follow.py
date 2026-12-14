"""Replay follow/resume decisions offline and score the separate developer study."""
import argparse
import csv
import json
import math
import os
import shlex
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORIES = ROOT / "benchmark" / "follow-histories.json"
LAUNCHER = ROOT / "plugin" / "bin" / ("orquesta.cmd" if os.name == "nt" else "orquesta")
PARTICIPANTS = ("P1", "P2", "P3")
FIELDS = ("participant", "order", "arm", "history", "seconds", "decision", "sha", "fresh")


def view(case, value):
    if "error" in value:
        return value
    checks = []
    for name, state in value["checks"].items():
        pending = state in ("IN_PROGRESS", "QUEUED", "PENDING")
        checks.append({"name": name, "workflowName": "CI", "status": state if pending else "COMPLETED",
                       "conclusion": "" if pending else state, "detailsUrl": ""})
    return {"number": case["pr"], "url": f"https://github.com/example/orquesta-pilot/pull/{case['pr']}",
            "submittedReviews": value.get("submittedReviews", []), "updatedAt": "2026-01-01T00:00:00Z",
            "headRefOid": value["sha"], "state": value.get("state", "OPEN"),
            "isDraft": value.get("draft", False), "reviewDecision": value.get("review", ""),
            "mergeStateStatus": value.get("merge", "CLEAN"), "statusCheckRollup": checks}


def gh_fixture(argv):
    value = json.loads(Path(os.environ["ORQUESTA_FOLLOW_FIXTURE"]).read_text(encoding="utf-8"))
    if "error" in value:
        sys.exit(value["error"])
    if argv[:3] == ["api", "--hostname", "github.com"] and argv[-1] == f"repos/example/orquesta-pilot/pulls/{value['number']}":
        print(json.dumps({"number": value["number"], "html_url": value["url"], "head": {"sha": value["headRefOid"]},
                          "state": "open" if value["state"] == "OPEN" else "closed", "merged": value["state"] == "MERGED",
                          "updated_at": value["updatedAt"]}))
        return
    if argv[:2] == ["api", "graphql"] and f"number={value['number']}" in argv:
        rows = value["submittedReviews"]
        print(json.dumps([{"data": {"repository": {"pullRequest": {"headRefOid": value["headRefOid"],
            "author": {"__typename": "User", "id": "synthetic-author"},
            "url": value["url"], "reviewDecision": value["reviewDecision"] or None, "updatedAt": "2026-01-01T00:00:00Z",
            "reviews": {"totalCount": len(rows), "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": rows}}}}}]))
        return
    if len(argv) != 5 or argv[:2] != ["pr", "view"] or argv[3] != "--json":
        sys.exit("Unsupported command in offline gh fixture")
    if argv[2] not in (str(value["number"]), value["url"]):
        sys.exit("Different PR requested")
    print(json.dumps({k: value[k] for k in argv[4].split(",")}))


def install_fixture(folder):
    script = Path(__file__).resolve()
    if os.name == "nt":
        (folder / "gh.cmd").write_text(f'@"{sys.executable}" -B "{script}" --fixture-gh %*\r\n', encoding="utf-8")
    else:
        gh = folder / "gh"
        gh.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -B {shlex.quote(str(script))} --fixture-gh "$@"\n')
        gh.chmod(0o755)


def replay(launcher, case):
    with tempfile.TemporaryDirectory(prefix="orquesta-follow-") as temp:
        root = Path(temp)
        repo = root / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        install_fixture(root)
        feed = root / "observation.json"
        env = {**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"],
               "ORQUESTA_FOLLOW_FIXTURE": str(feed), "ORQUESTA_DATA": str(root / "data"),
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "ORQUESTA_PYTHON": sys.executable,
               "ORQUESTA_EXPERIMENTAL": "1"}
        command = [sys.executable, str(launcher)] if launcher.suffix == ".py" else [str(launcher)]
        required = [flag for name in case["required"] for flag in ("--require", name)]
        feed.write_text(json.dumps(view(case, case["initial"])), encoding="utf-8")
        subprocess.run([*command, "follow", str(case["pr"]), "--until", case["goal"], "--once", "--json", *required],
                       env=env, cwd=repo, check=True, stdout=subprocess.PIPE, timeout=45)
        feed.write_text(json.dumps(view(case, case["final"])), encoding="utf-8")
        run = subprocess.run([*command, "resume", "--json"], env=env, cwd=repo, capture_output=True,
                             encoding="utf-8", timeout=45)
        if run.returncode != (3 if "error" in case["final"] else 0):
            raise RuntimeError(f"resume failed for {case['id']}: {run.stderr.strip()}")
        return json.loads(run.stdout)


def schedule(histories, participant):
    index = PARTICIPANTS.index(participant)
    # Rotate cases, cross over the arm on each case, and use both arms for every history across the study.
    offset = (0, 4, 7)[index]
    ordering = histories[offset:] + histories[:offset]
    return [(case, "resume" if (histories.index(case) + index) % 2 else "usual") for case in ordering]


def score_humans(path, cases):
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("Unexpected CSV header. Use --template to create the 30 assignments.")
        rows = list(reader)
    assignments = {(user, str(i)): (case, arm) for user in PARTICIPANTS
                   for i, (case, arm) in enumerate(schedule(cases, user), 1)}
    case_counts = Counter((case["id"], arm) for case, arm in assignments.values())
    decision_times = {"usual": [], "resume": []}
    correct = Counter()
    balanced_correct = Counter()
    wrong_sha = Counter()
    for row in rows:
        target = assignments.pop((row["participant"], row["order"]), None)
        if not target or (row["history"], row["arm"]) != (target[0]["id"], target[1]):
            raise ValueError("Duplicate or mismatched crossover assignment.")
        if not row["decision"] or not row["sha"] or row["fresh"].lower() not in ("true", "false"):
            raise ValueError("Record a decision, head SHA and true/false freshness for every trial.")
        elapsed = float(row["seconds"])
        if not math.isfinite(elapsed) or elapsed <= 0:
            raise ValueError("Each measured duration must be positive and finite.")
        case, arm = target
        expected = case["expected"]
        sha = row["sha"].strip().lower()
        fresh = row["fresh"].lower() == "true"
        accurate = (row["decision"], sha, fresh) == (
            expected["decision"], expected["sha"], expected["fresh"])
        correct[arm] += accurate
        wrong_sha[arm] += sha != "unsure" and (sha != expected["sha"] or (fresh and not expected["fresh"]))
        # Each case has one or two respondents per arm. Give both arms equal weight on every case.
        weight = 2 // case_counts[case["id"], arm]
        balanced_correct[arm] += weight * accurate
        decision_times[arm].extend([elapsed if accurate else math.inf] * weight)
    if assignments:
        raise ValueError("The study requires all 30 timed responses.")
    medians = {}
    for arm, times in decision_times.items():
        value = statistics.median(times)
        medians[arm] = value if math.isfinite(value) else None
    measurable = all(value is not None for value in medians.values())
    reduction = 100 * (1 - medians["resume"] / medians["usual"]) if measurable else None
    print(json.dumps({"participants": 3, "histories": len(cases), "trials_per_arm": 15,
                      "median_seconds_to_correct_decision": medians,
                      "correct": {arm: correct[arm] for arm in medians},
                      "history_balanced_accuracy_percent": {
                          arm: 100 * balanced_correct[arm] / len(times) for arm, times in decision_times.items()},
                      "wrong_sha": {arm: wrong_sha[arm] for arm in medians},
                      "reduction_percent": round(reduction, 2) if measurable else None,
                      "meets_pilot_target": measurable and medians["resume"] <= 0.7 * medians["usual"]
                      and correct["resume"] >= correct["usual"] and balanced_correct["resume"] >= balanced_correct["usual"]
                      and wrong_sha["resume"] == 0}, indent=2))


def main():
    if sys.argv[1:2] == ["--fixture-gh"]:
        gh_fixture(sys.argv[2:])
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, default=LAUNCHER)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--template", metavar="CSV", type=Path, help="write blank counterbalanced assignments")
    mode.add_argument("--score", metavar="CSV", type=Path, help="score 30 completed human observations")
    mode.add_argument("--card", nargs=2, metavar=("HISTORY", "ARM"), help="show one blinded usual/resume stimulus")
    args = parser.parse_args()
    histories = json.loads(HISTORIES.read_text(encoding="utf-8"))["histories"]
    if args.template:
        with args.template.open("x", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(FIELDS)
            for participant in PARTICIPANTS:
                for order, (case, arm) in enumerate(schedule(histories, participant), 1):
                    writer.writerow([participant, order, arm, case["id"], "", "", "", ""])
        return 0
    if args.score:
        score_humans(args.score, histories)
        return 0
    if args.card:
        key, arm = args.card
        case = next((case for case in histories if case["id"] == key), None)
        if case is None or arm not in ("usual", "resume"):
            parser.error("use a recorded history ID and the assigned usual or resume arm")
        print(f"PR: {case['title']} | goal: {case['goal']} | required checks: {case['required']}")
        evidence = ({"before": view(case, case["initial"]), "now": view(case, case["final"])} if arm == "usual"
                    else replay(args.launcher.resolve(), case))
        print(json.dumps(evidence, indent=2))
        return 0
    passed = 0
    for case in histories:
        result = replay(args.launcher.resolve(), case)
        expected = case["expected"]
        exact = all(result[k] == expected[k] for k in ("decision", "sha", "fresh"))
        changed = any(change.startswith("New head ") for change in result["changes"])
        ok = exact and changed == expected["new_head"] and expected.get("action_contains", "") in result["next"]
        print(f"{case['id']} {'PASS' if ok else 'FAIL'}  {result['decision']}  {result['sha'][:12]}")
        passed += int(ok)
    print(f"Offline decision replay: {passed}/{len(histories)}. Human response time was not measured.")
    return 0 if passed == len(histories) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
