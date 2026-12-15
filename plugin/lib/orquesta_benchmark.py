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
RELEASE_MIN_CASES = 24
STRATA = ("tiny", "function", "multi-file", "trap")
STRATUM_MIN_CASES = 4
NON_INFERIORITY_POINTS = 5.0
STRATUM_MAX_OVERHEAD = 0.10


def measure(arms):
    accepted = [arm for arm in arms if arm["accepted"]]
    tokens = [arm["tokens"] for arm in arms]
    costs = [arm.get("usd") for arm in arms]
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
        "unknown_usd": costs.count(None),
        "usd_per_accepted": sum(costs) / len(accepted) if accepted and all(c is not None for c in costs) else None,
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
        if pair.get("split") not in ("calibration", "holdout", "long") or pair.get("kind") not in (
            "mechanical", "logic", "critical",
        ):
            raise WorkflowError("Each pair needs a known split and task kind")
        if type(pair.get("budget_seconds")) is not int or pair["budget_seconds"] <= 0:
            raise WorkflowError("Each pair needs a positive budget")
        unclassified = pair.get("stratum", "") is None and pair.get("mode") == "e2e"
        if "stratum" in pair and pair["stratum"] not in STRATA and not unclassified:
            raise WorkflowError(f"Unknown stratum in {pair['trial']}")
        if pair.get("mode", "managed") not in ("managed", "e2e"):
            raise WorkflowError(f"Unknown mode in {pair['trial']}")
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
                    or (arm.get("tokens") is not None and (type(arm["tokens"]) is not int or arm["tokens"] < 0))
                    or (arm.get("usd") is not None and (not number(arm["usd"]) or arm["usd"] < 0))):
                raise WorkflowError(f"Invalid measurements in {pair['trial']} {name}")
    train = {row["case"] for row in rows if row["split"] == "calibration"}
    held_out = {row["case"] for row in rows if row["split"] == "holdout"}
    if train & held_out:
        raise WorkflowError("Calibration and holdout must use different cases")
    for mode in ("managed", "e2e"):
        for case, trials in by_case([row for row in rows if row.get("mode", "managed") == mode]).items():
            if len({row.get("stratum") for row in trials}) > 1:
                raise WorkflowError(f"Pairs of {case} declare different strata")


def by_case(rows):
    cases = defaultdict(list)
    for row in rows:
        cases[row["case"]].append(row)
    return cases


def resamples(rows):
    blocks = list(by_case(rows).values())
    if len(blocks) < MIN_CASES:
        return
    rng = random.Random(3)
    for _ in range(RESAMPLES):
        yield [row for block in rng.choices(blocks, k=len(blocks)) for row in block]


def percentile(values, fraction):
    return round(sorted(values)[math.ceil(len(values) * fraction) - 1], 2)


def confidence(rows, metric, reference="baseline", candidate="workflow"):
    required = {"tokens_per_accepted": "tokens", "usd_per_accepted": "usd"}.get(metric)
    if required and any(row[arm].get(required) is None for row in rows for arm in (reference, candidate)):
        return None
    values = []
    for sample in resamples(rows):
        value = difference(measure([row[reference] for row in sample]),
                           measure([row[candidate] for row in sample]), metric)
        if value is not None:
            values.append(value)
    if len(values) < RESAMPLES * 0.95:
        return None
    return [percentile(values, fraction) for fraction in (0.025, 0.975)]


def acceptance_lower_bound(rows, reference="baseline", candidate="workflow"):
    values = [sum(row[candidate]["accepted"] - row[reference]["accepted"] for row in sample) / len(sample) * 100
              for sample in resamples(rows)]
    return percentile(values, 0.05) if values else None


def cost_ratio(rows, reference, candidate):
    costs = [[row[arm].get("usd") for row in rows] for arm in (reference, candidate)]
    if any(value is None for arm in costs for value in arm) or not sum(costs[0]):
        return None
    return sum(costs[1]) / sum(costs[0])


def stratum_overhead(rows, reference, candidate):
    strata = {}
    for stratum in STRATA:
        cases = by_case([row for row in rows if row.get("stratum") == stratum])
        if not cases:
            continue
        ratios = [cost_ratio(trials, reference, candidate) for trials in cases.values()]
        median = None if None in ratios else round(statistics.median(ratios), 6)
        strata[stratum] = {"cases": len(cases), "median_cost_ratio": median,
                           "within_cap": median is not None and median <= 1 + STRATUM_MAX_OVERHEAD}
    return strata


def release_reasons(cases, strata):
    reasons = []
    if cases < RELEASE_MIN_CASES:
        reasons.append(f"fewer than {RELEASE_MIN_CASES} distinct holdout cases")
    for name in STRATA:
        stratum = strata.get(name, {"cases": 0})
        count = stratum["cases"]
        if count < STRATUM_MIN_CASES:
            reasons.append(f"stratum {name}: {count} case{'' if count == 1 else 's'} (needs {STRATUM_MIN_CASES})")
        if count and not stratum["within_cap"]:
            ratio = stratum["median_cost_ratio"]
            reasons.append(f"stratum {name}: median cost ratio unknown" if ratio is None else
                           f"stratum {name}: median cost ratio {ratio:.2f} exceeds {1 + STRATUM_MAX_OVERHEAD:.2f}")
    return reasons


def summarize(trials, split, kind, reference="baseline", candidate="workflow", release=False):
    baseline = measure([row[reference] for row in trials])
    workflow = measure([row[candidate] for row in trials])
    count = len({row["case"] for row in trials})
    token_interval = confidence(trials, "tokens_per_accepted", reference, candidate)
    time_interval = confidence(trials, "p50_seconds", reference, candidate)
    usd_interval = confidence(trials, "usd_per_accepted", reference, candidate)
    acceptance = acceptance_lower_bound(trials, reference, candidate)
    strata = stratum_overhead(trials, reference, candidate)
    opponent = "direct" if reference == "baseline" else reference
    reasons = []
    if split != "holdout":
        reasons.append("not a holdout split")
    if workflow["escaped_defects"] > baseline["escaped_defects"]:
        reasons.append(f"more escaped defects than {opponent}")
    if acceptance is None:
        reasons.append(f"fewer than {MIN_CASES} distinct cases to bound acceptance")
    elif acceptance < -NON_INFERIORITY_POINTS:
        reasons.append("acceptance below the non-inferiority margin")
    if baseline["unknown_usd"] or workflow["unknown_usd"]:
        reasons.append("usd not measured")
    elif usd_interval is None:
        reasons.append("usd savings interval unavailable")
    elif usd_interval[1] < 0:
        reasons.append(f"usd cost higher than {opponent}")
    elif usd_interval[0] <= 0:
        reasons.append("usd savings interval includes zero")
    if release:
        reasons += release_reasons(count, strata)
    return {
        "split": split, "kind": kind, "pairs": len(trials), "distinct_cases": count,
        reference: baseline, candidate: workflow, "qualifies": not reasons, "reasons": reasons,
        "usd_savings_percent": difference(baseline, workflow, "usd_per_accepted"),
        "usd_savings_95_percent_interval": usd_interval,
        "acceptance_difference_lower_bound": acceptance, "strata": strata,
        "token_savings_percent": difference(baseline, workflow, "tokens_per_accepted"),
        "time_savings_percent": difference(baseline, workflow, "p50_seconds"),
        "token_savings_95_percent_interval": token_interval, "time_savings_95_percent_interval": time_interval,
    }


def compare(rows, provider):
    validate(rows, provider)
    groups = defaultdict(list)
    for row in rows:
        groups[(row["split"], row["kind"], row.get("mode", "managed"))].append(row)
    return [{**summarize(trials, split, kind), "mode": mode}
            for (split, kind, mode), trials in sorted(groups.items())]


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
        direct = summarize(trials, split, kind, "baseline", "variant", release=True)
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
    end_to_end = [pair for pair in legacy if pair["split"] == "holdout" and pair.get("mode") == "e2e"]
    release = {**summarize(end_to_end, "holdout", "all", release=True), "mode": "e2e"}
    if not end_to_end:
        release.update(qualifies=False, reasons=["no end-to-end pairs", *release["reasons"]])
    return {"version": 1, "provider": provider, "groups": results, "release": release,
            "experiments": compare_experiments(pairs)}
