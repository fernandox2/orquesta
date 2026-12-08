import hashlib
import json
import time
from collections import defaultdict

import orquesta_ledger as ledger
import orquesta_provider as provider
from orquesta_policy import WorkflowError
from orquesta_registro import config_value

PROFILES = ("balanced", "tokens", "time")
KINDS = ("query", "mechanical", "logic", "critical")
MIN_SAMPLE = 5


def assignment(model, kind, role):
    return {"model": model, "effort": provider.effort(kind, role)}


def capacity(windows):
    if not windows:
        return 1
    if any(window["used"] >= 95 for window in windows):
        return 0
    if len({window["window"] for window in windows}) > 1 and all(
        window["used"] < (80 if window["window"] == "7d" else 85) for window in windows
    ):
        return 2
    return 1


def quota_state(windows):
    return ("observed" if len({window["window"] for window in windows}) > 1 else "partial") if windows else "unknown"


def pinned_model(root, override=None):
    model = override or config_value(provider.PIN_KEY, root)
    if model and not provider.valid_model(model):
        raise WorkflowError(f"{model} is not a {provider.NAME} model")
    return model


def choices(root, kind, role, pin):
    return [pin] if pin else (provider.models(root, kind, role) or [None])


def signature(candidate):
    fields = ("strategy", "implement", "review", "explore", "parallel")
    return hashlib.sha256(json.dumps([candidate.get(key) for key in fields], sort_keys=True).encode()).hexdigest()[:16]


def summarize(candidate, previous):
    sample = previous[candidate["signature"]]
    accepted = [row for row in sample if row["status"] in ("accepted", "answered")]
    tokens = [ledger.total_tokens(task) for task in sample]
    usable = len(sample) >= MIN_SAMPLE and accepted and all(value is not None for value in tokens)
    return {
        "n": len(sample), "acceptance": round(len(accepted) / len(sample), 3) if sample else None,
        "tokens_per_acceptance": round(sum(tokens) / len(accepted)) if usable else None,
        "seconds_per_acceptance": round(sum(ledger.elapsed(task) for task in sample) / len(accepted), 3) if usable else None,
    }


def history(repo, kind):
    groups = defaultdict(list)
    for row in ledger.task_rows(provider.NAME, since=time.time() - 90 * 86400, repo=repo):
        if row["route"] and row["kind"] == kind and row["ended"] is not None and row["variant"] == "workflow":
            groups[row["route"]["selected"]["signature"]].append(row)
    return groups


def pick(candidates, profile, margin):
    fastest = min(candidates, key=lambda item: item["estimate"]["seconds_per_acceptance"])
    if profile == "time":
        return fastest
    if profile == "balanced":
        deadline = fastest["estimate"]["seconds_per_acceptance"] * (1 + margin)
        candidates = [item for item in candidates if item["estimate"]["seconds_per_acceptance"] <= deadline]
    return min(candidates, key=lambda item: (item["estimate"]["tokens_per_acceptance"],
                                            item["estimate"]["seconds_per_acceptance"]))


def plan(root, repo, kind, policy, profile, model, current_model, native, explorations, baseline=False):
    pin = pinned_model(root, model)
    if current_model and not provider.valid_model(current_model):
        raise WorkflowError(f"{current_model} is not a {provider.NAME} model")
    windows = provider.quota()
    slots = capacity(windows)
    free = max(0, slots - ledger.active_slots(provider.account()))
    review_kind = "logic" if kind == "mechanical" else kind
    reviewers = choices(root, review_kind, "review", pin)
    reviews = reviewers[:1] if kind in ("logic", "critical") else [None]
    direct_model = pin or current_model
    candidates = []

    def add(strategy, implement, review, explore=None, parallel=False):
        candidate = {
            "strategy": strategy, "implement": assignment(implement, kind, "implement"),
            "review": assignment(review, kind, "review") if kind in ("logic", "critical") else None,
            "explore": assignment(explore, kind, "explore") if explorations else None,
            "explorations": explorations, "parallel": parallel,
        }
        candidate["signature"] = signature(candidate)
        candidates.append(candidate)

    # A model pinned to another version requires an isolated invocation.
    must_launch = bool(native and pin and pin != current_model)
    solo_model = choices(root, kind, "implement", pin)[0] if not native and not baseline else None
    add("delegate" if must_launch else "direct", direct_model or solo_model,
        reviews[0], choices(root, kind, "explore", pin)[0] if explorations else None)
    if baseline:
        candidates[0]["implement"]["effort"] = None
        candidates[0]["signature"] = signature(candidates[0])
    if not baseline and kind in ("logic", "critical") and free >= 2 and not must_launch:
        scout = choices(root, kind, "explore", pin)[0] if explorations else None
        for model_choice in choices(root, kind, "implement", pin)[:3]:
            for reviewer in reviewers[:2]:
                if native or model_choice != candidates[0]["implement"]["model"] or reviewer != reviews[0]:
                    add("delegate", model_choice, reviewer, scout)
                if explorations >= 2:
                    add("delegate", model_choice, reviewer, scout, parallel=True)
    previous = history(repo, kind)
    for candidate in candidates:
        candidate["estimate"] = summarize(candidate, previous)

    initial = candidates[0]
    reason = "Direct execution keeps coordination out of this task."
    if kind in ("logic", "critical"):
        reason = "Limited or unobserved quota favors the current model and a separate review."
        if len(candidates) > 1 and native:
            initial = candidates[1]
            reason = "Fresh quota supports a scoped implementer and a separate reviewer."
        if not native:
            reason = "A scoped implementation followed by a separate review."
        if profile == "time" and explorations >= 2 and any(c["parallel"] for c in candidates):
            initial = next(c for c in candidates if c["parallel"])
            reason = "Independent exploration can run concurrently with fresh quota."
    if baseline:
        reason = "Direct provider baseline."
    if must_launch:
        reason = "An isolated invocation uses the pinned model."

    selected = initial
    calibrated = ledger.qualified(provider.NAME, kind)
    observed = [item for item in candidates if item["estimate"]["tokens_per_acceptance"] is not None
                and item["estimate"]["acceptance"] >= 0.8]
    if (not baseline and calibrated and len(observed) > 1
            and initial["estimate"]["tokens_per_acceptance"] is not None):
        eligible = [item for item in observed
                    if item["estimate"]["acceptance"] >= initial["estimate"]["acceptance"]]
        selected = pick(eligible, profile, policy.get("time_margin", 0.10))
        reason = "Selected from measured acceptance, total tokens and elapsed time on comparable tasks."
    return {
        "version": 1, "provider": provider.NAME, "kind": kind, "profile": profile, "pinned_model": pin,
        "quota": {"state": quota_state(windows), "windows": windows, "free_slots": free},
        "selected": selected, "candidates": candidates, "review_if_risk_increases": assignment(reviewers[0], review_kind, "review"),
        "reason": reason, "calibrated": calibrated,
    }
