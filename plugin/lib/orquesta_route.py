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
SESSION_VARIANT = "session"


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


def signature(candidate):
    fields = ("strategy", "implement", "review", "explore", "parallel", "variant")
    return hashlib.sha256(json.dumps([candidate.get(key) for key in fields], sort_keys=True).encode()).hexdigest()[:16]


def session_route(decision):
    selected = {**decision["selected"], "strategy": "direct", "implement": {"model": None, "effort": None},
                "explore": None, "explorations": 0, "parallel": False, "variant": SESSION_VARIANT}
    selected.pop("estimate", None)
    selected["signature"] = signature(selected)
    return {**decision, "selected": selected, "candidates": [], "director": None,
            "reason": "The current session made the change."}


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


def plan(root, repo, kind, policy, profile, model, current_model, native, explorations, baseline=False, visual=False):
    pin = pinned_model(root, model)
    if current_model and not provider.valid_model(current_model):
        raise WorkflowError(f"{current_model} is not a {provider.NAME} model")
    windows = provider.quota()
    slots = capacity(windows)
    free = max(0, slots - ledger.active_slots(provider.account()))
    implementer = (pin or current_model) if baseline else (pin or provider.model_for(root, kind, "implement", visual))
    implement = assignment(implementer, kind, "implement")
    if baseline and not pin:
        implement["effort"] = None
    director = None if baseline else assignment(pin or provider.model_for(root, kind, "director"), kind, "director")
    review = None
    if not baseline and kind != "query":
        review_kind = "logic" if kind == "mechanical" else kind
        review = assignment(pin or provider.model_for(root, review_kind, "review"), review_kind, "review")
    explore = assignment(pin or provider.model_for(root, kind, "explore", visual), kind, "explore") if explorations else None
    initial = {
        "strategy": "delegate" if native and (explorations or implementer != current_model) else "direct",
        "implement": implement, "review": review if kind in ("logic", "critical") else None,
        "explore": explore, "explorations": explorations, "parallel": False,
    }
    candidates = [initial]
    if explore and explorations >= 2 and free >= 2:
        candidates.append({**initial, "parallel": True})
    previous = history(repo, kind)
    for candidate in candidates:
        candidate["signature"] = signature(candidate)
        candidate["estimate"] = summarize(candidate, previous)

    reason = "The provider assigns a model to each role."
    if profile == "time" and len(candidates) > 1:
        initial = candidates[1]
        reason = "Independent exploration can run concurrently with fresh quota."
    if baseline:
        reason = "Direct provider baseline."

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
        "selected": selected, "candidates": candidates, "director": director, "review_if_risk_increases": review,
        "reason": reason, "calibrated": calibrated,
    }
