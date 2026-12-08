import json
import math
import random
import re
import statistics
from collections import defaultdict

from orquesta_ledger import p95, qualify
from orquesta_policy import WorkflowError, number

MIN_CASES = 5
RESAMPLES = 1000


def measure(arms):
    accepted = [arm for arm in arms if arm["accepted"]]
    tokens = [arm["tokens"] for arm in arms]
    times = [arm["seconds"] for arm in accepted]
    return {
        "runs": len(arms), "acceptance_rate": len(accepted) / len(arms) if arms else None,
        "accepted": len(accepted), "first_pass": sum(arm["first_pass"] for arm in accepted),
        "escaped_defects": sum(arm["escaped_defects"] for arm in arms),
        "retries": sum(arm.get("retries", 0) for arm in arms),
        "failed_attempts": sum(attempt.get("status") in ("timeout", "failed", "interrupted", "open")
                               for arm in arms for attempt in arm.get("attempts", [])),
        "unknown_tokens": tokens.count(None),
        "tokens_per_accepted": sum(tokens) / len(accepted) if accepted and all(t is not None for t in tokens) else None,
        "p50_seconds": statistics.median(times) if times else None,
        "p95_seconds": p95(times),
    }


def difference(baseline, workflow, metric):
    left, right = baseline[metric], workflow[metric]
    return (left - right) / left * 100 if left and right is not None else None


def validate(rows, provider):
    if not isinstance(rows, list) or not rows:
        raise WorkflowError("The benchmark file must contain paired trials")
    seen = set()
    for pair in rows:
        if not isinstance(pair, dict) or pair.get("provider") != provider:
            raise WorkflowError("All trials must use this plugin's provider")
        for key in ("case", "base", "brief_hash", "trial"):
            if not isinstance(pair.get(key), str) or not pair[key]:
                raise WorkflowError(f"Every pair needs a {key}")
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", pair["base"]) or not re.fullmatch(
            r"[0-9a-f]{64}", pair["brief_hash"]
        ):
            raise WorkflowError("Each pair needs exact base and brief hashes")
        if pair["trial"] in seen:
            raise WorkflowError(f"Duplicate trial {pair['trial']}")
        seen.add(pair["trial"])
        if pair.get("split") not in ("calibration", "holdout") or pair.get("kind") not in (
            "mechanical", "logic", "critical",
        ):
            raise WorkflowError("Each pair needs a known split and task kind")
        if type(pair.get("budget_seconds")) is not int or pair["budget_seconds"] <= 0:
            raise WorkflowError("Each pair needs a positive budget")
        names = ("baseline", "workflow", "variant") if "variant" in pair else ("baseline", "workflow")
        if "variant" in names and (provider != "claude" or pair.get("experiment") not in ("compact", "focused")):
            raise WorkflowError(f"Invalid Claude comparison in {pair['trial']}")
        for name in names:
            arm = pair.get(name)
            if (not isinstance(arm, dict) or type(arm.get("accepted")) is not bool
                    or type(arm.get("first_pass")) is not bool
                    or type(arm.get("escaped_defects")) is not int or arm["escaped_defects"] < 0
                    or not number(arm.get("seconds")) or arm["seconds"] < 0
                    or arm["accepted"] and (arm["escaped_defects"] != 0 or arm["seconds"] > pair["budget_seconds"])
                    or (arm.get("tokens") is not None and (type(arm["tokens"]) is not int or arm["tokens"] < 0))):
                raise WorkflowError(f"Invalid measurements in {pair['trial']} {name}")
    train = {row["case"] for row in rows if row["split"] == "calibration"}
    held_out = {row["case"] for row in rows if row["split"] == "holdout"}
    if train & held_out:
        raise WorkflowError("Calibration and holdout must use different cases")


def confidence(rows, metric, reference="baseline", candidate="workflow"):
    cases = defaultdict(list)
    for row in rows:
        cases[row["case"]].append(row)
    blocks = list(cases.values())
    if len(blocks) < MIN_CASES or any(row[arm]["tokens"] is None
                                    for row in rows for arm in (reference, candidate)
                                    if metric == "tokens_per_accepted"):
        return None
    rng = random.Random(3)
    values = []
    for _ in range(RESAMPLES):
        sample = [row for block in rng.choices(blocks, k=len(blocks)) for row in block]
        value = difference(measure([row[reference] for row in sample]),
                           measure([row[candidate] for row in sample]), metric)
        if value is not None:
            values.append(value)
    if len(values) < RESAMPLES * 0.95:
        return None
    values.sort()
    return [round(values[math.ceil(len(values) * fraction) - 1], 2) for fraction in (0.025, 0.975)]


def summarize(trials, split, kind, reference="baseline", candidate="workflow"):
    baseline = measure([row[reference] for row in trials])
    workflow = measure([row[candidate] for row in trials])
    count = len({row["case"] for row in trials})
    token_interval = confidence(trials, "tokens_per_accepted", reference, candidate)
    time_interval = confidence(trials, "p50_seconds", reference, candidate)
    qualified = bool(
        split == "holdout" and workflow["accepted"] >= baseline["accepted"]
        and workflow["escaped_defects"] < baseline["escaped_defects"]
        and token_interval and token_interval[0] > 0 and time_interval and time_interval[0] > 0
    )
    return {
        "split": split, "kind": kind, "pairs": len(trials), "distinct_cases": count,
        reference: baseline, candidate: workflow, "qualifies": qualified,
        "token_savings_percent": difference(baseline, workflow, "tokens_per_accepted"),
        "time_savings_percent": difference(baseline, workflow, "p50_seconds"),
        "token_savings_95_percent_interval": token_interval, "time_savings_95_percent_interval": time_interval,
    }


def compare(rows, provider):
    validate(rows, provider)
    groups = defaultdict(list)
    for row in rows:
        groups[(row["split"], row["kind"])].append(row)
    return [summarize(trials, split, kind) for (split, kind), trials in sorted(groups.items())]


def compare_experiments(rows):
    groups = defaultdict(list)
    for row in rows:
        if "variant" in row:
            parameters = {key: row.get(key) for key in (
                "experiment", "split", "kind", "revision", "cli_version", "budget_seconds", "max_retries", "settings",
            )}
            groups[json.dumps(parameters, sort_keys=True)].append(row)
    comparisons = []
    for key, trials in sorted(groups.items()):
        parameters = json.loads(key)
        split, kind = parameters["split"], parameters["kind"]
        compared = summarize(trials, split, kind, "workflow", "variant")
        direct = summarize(trials, split, kind, "baseline", "variant")
        consistent = all(row[arm].get("settings_match") is True
                         and row[arm].get("grader", {}).get("status") in ("pass", "fail", "skipped")
                         for row in trials for arm in ("baseline", "workflow", "variant"))
        distinct_fixtures = {(row["case"], row["base"], row["brief_hash"], row.get("fixture_tree")) for row in trials}
        consistent = consistent and len(distinct_fixtures) == compared["distinct_cases"]
        interval = compared["token_savings_95_percent_interval"]
        verified = bool(
            consistent and split == "holdout" and interval and interval[0] > 0
            and compared["variant"]["accepted"] >= compared["workflow"]["accepted"]
            and compared["variant"]["escaped_defects"] <= compared["workflow"]["escaped_defects"]
        )
        comparisons.append({
            **parameters, "compared_to_workflow": compared, "compared_to_direct": direct,
            "settings_and_grading_complete": consistent, "saving_verified": verified,
            "qualifies": verified and direct["qualifies"],
        })
    return comparisons


def from_file(path, provider, certify=False):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise WorkflowError(f"Could not read benchmark pairs: {error}") from error
    if not isinstance(data, dict) or data.get("version") != 1:
        raise WorkflowError("Unknown benchmark file version")
    pairs = data.get("pairs")
    validate(pairs, provider)
    legacy = [row for row in pairs if "variant" not in row]
    results = compare(legacy, provider) if legacy else []
    if certify:
        for group in results:
            if group["qualifies"]:
                qualify(provider, group["kind"], group["pairs"])
    release = summarize([pair for pair in legacy if pair["split"] == "holdout"], "holdout", "all")
    return {"version": 1, "provider": provider, "groups": results, "release": release,
            "experiments": compare_experiments(pairs)}
