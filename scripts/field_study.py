import argparse
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "lib"))

from orquesta_cuenta import trial_arm
from orquesta_policy import number
from orquesta_transcripciones import cuentas_claude, listar_conversaciones, marca_de_tiempo
from orquesta_usage import token

PRICE = {"input": 4.0, "write": 8.0, "read": 0.2, "output": 20.0}
USAGE_FIELDS = {"input": "input_tokens", "write": "cache_creation_input_tokens",
                "read": "cache_read_input_tokens", "output": "output_tokens"}
TASK_RE = re.compile(r"Orquesta task ID for this turn: ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")
ORQ_RE = re.compile(r"orquesta(?:\.cmd)?\S*\s+(run|review|verify|route|wait-ci|clean|task|prepare|metrics|tokens)\b")
BUCKETS = ((50_000, "<50K"), (100_000, "50-100K"), (200_000, "100-200K"), (float("inf"), ">=200K"))
SCENARIOS = (
    ("upper", 1, 1.0, True, True),
    ("central", 3, 0.65, False, True),
    ("central-no-carry", 3, 0.65, False, False),
    ("lower", 5, 0.5, False, False),
)
WINDOWS = (200_000, 400_000, 1_000_000)
NO_COMPACTION = "no auto compaction"
COMPACTION_OUTPUT_TOKENS = 8_000
LONG_CONTEXT = 200_000
MIN_ARM_SESSIONS = 30
RESAMPLES = 2000
MANAGED_ROLES = ("implement", "retry", "review", "review-compact", "query")


def usd(**tokens):
    return sum(count * PRICE[kind] for kind, count in tokens.items()) / 1e6


def bucket(context):
    return next(label for limit, label in BUCKETS if context < limit)


def as_dict(value):
    return value if isinstance(value, dict) else {}


def blocks(content):
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def text_size(content):
    if isinstance(content, str):
        return len(content)
    return sum(len(str(block.get("text", ""))) for block in blocks(content))


def read_events(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict) and not event.get("isSidechain"):
                    yield event
    except OSError:
        return


def parse(path):
    requests, calls = {}, defaultdict(lambda: {"count": 0, "chars": 0, "skill_chars": 0, "run_requests": []})
    pending, task, epoch, boundary = {}, None, 0, False
    session, prompts, compactions, prompt_at = Path(path).stem, [], [], {}
    for event in read_events(path):
        kind = event.get("type")
        if isinstance(event.get("sessionId"), str) and event["sessionId"]:
            session = event["sessionId"]
        if kind == "user" and as_dict(event.get("origin")).get("kind") == "human":
            if isinstance(event.get("uuid"), str) and event["uuid"]:
                prompts.append(event["uuid"])
                prompt_at.setdefault(event["uuid"], len(requests))
        if kind == "attachment":
            attachment = as_dict(event.get("attachment"))
            if attachment.get("type") == "hook_additional_context":
                found = TASK_RE.search(json.dumps(attachment.get("content")))
                task = found.group(1) if found else task
            continue
        if kind == "system" and event.get("subtype") == "compact_boundary":
            epoch, boundary = epoch + 1, True
            metadata = as_dict(event.get("compactMetadata"))
            identity = event.get("uuid")
            compactions.append({
                "id": identity if isinstance(identity, str) and identity else None,
                "trigger": metadata.get("trigger"),
                "pre": metadata["preTokens"] if token(metadata.get("preTokens")) else 0,
                "post": metadata["postTokens"] if token(metadata.get("postTokens")) else 0,
                "at": len(requests),
            })
            continue
        message = as_dict(event.get("message"))
        if kind == "user" and event.get("isCompactSummary"):
            epoch, boundary = epoch if boundary else epoch + 1, False
        elif kind == "assistant":
            model = str(message.get("model") or "")
            usage = as_dict(message.get("usage"))
            request = str(event.get("requestId") or message.get("id") or "")
            if usage and request and not model.startswith("<"):
                values = {name: usage.get(field) if token(usage.get(field)) else 0
                          for name, field in USAGE_FIELDS.items()}
                if request in requests:
                    previous = requests[request]["values"]
                    requests[request]["values"] = {name: max(previous[name], values[name]) for name in values}
                else:
                    requests[request] = {"id": request, "task": task, "values": values, "model": model, "epoch": epoch,
                                       "time": marca_de_tiempo(event.get("timestamp"))}
            for block in blocks(message.get("content")):
                if block.get("type") != "tool_use":
                    continue
                data = as_dict(block.get("input"))
                if block.get("name") == "Bash":
                    command = str(data.get("command") or "")
                    found = ORQ_RE.search(command)
                    if not found:
                        continue
                    calls[task]["count"] += 1
                    calls[task]["chars"] += len(command)
                    if found.group(1) == "run" and not re.search(r"--kind[ =]query", command):
                        calls[task]["run_requests"].append(request)
                    pending[str(block.get("id"))] = (task, "chars")
                elif block.get("name") == "Skill" and str(data.get("skill") or "").startswith("orquesta"):
                    pending[str(block.get("id"))] = (task, "skill_chars")
        elif kind == "user":
            for block in blocks(message.get("content")):
                if block.get("type") != "tool_result":
                    continue
                origin = pending.pop(str(block.get("tool_use_id")), None)
                if origin:
                    calls[origin[0]][origin[1]] += text_size(block.get("content"))
    previous, drops = None, 0
    for record in requests.values():
        values = record["values"]
        record["context"] = values["input"] + values["write"] + values["read"]
        if previous is not None and previous > 30_000 and record["context"] < 0.6 * previous:
            drops += 1
        record["epoch"] += drops
        previous = record["context"]
    return list(requests.values()), calls, session, prompts, {"compactions": compactions, "prompt_at": prompt_at}


def window_of(tokens):
    return next((limit for limit in WINDOWS if tokens <= limit), WINDOWS[-1])


def assign_windows(requests, compactions):
    autos = [{**item, "window": window_of(item["pre"])} for item in compactions if item["trigger"] == "auto"]
    for index, request in enumerate(requests):
        earlier = [item for item in autos if item["at"] <= index]
        later = [item for item in autos if item["at"] > index]
        found = earlier[-1] if earlier else later[0] if later else None
        request["window"] = found["window"] if found else None
    for item in autos:
        nearby = [requests[position] for position in (item["at"] - 1, item["at"]) if 0 <= position < len(requests)]
        item["task"] = nearby[0]["task"] if nearby else None
    return autos


def profile(path):
    requests = parse(path)[0]
    if not requests:
        return None
    contexts = [request["context"] for request in requests]
    base = contexts[0]
    return {
        "requests": len(contexts), "base": base, "added": max(0, contexts[-1] - base),
        "peak": max(0, max(contexts) - base), "work_reads": sum(max(0, context - base) for context in contexts),
        "writes": sum(request["values"]["write"] for request in requests),
        "output": sum(request["values"]["output"] for request in requests),
    }


def load_report(metrics, days):
    if metrics:
        with open(metrics, encoding="utf-8") as stream:
            return json.load(stream)
    launcher = ROOT / "plugin" / "bin" / ("orquesta.cmd" if os.name == "nt" else "orquesta")
    result = subprocess.run([str(launcher), "metrics", "report", "--json", "--since", f"{days}d"],
                            capture_output=True, encoding="utf-8", errors="replace", check=True, timeout=120)
    return json.loads(result.stdout)


def ledger_tasks(report):
    tasks = {}
    for task in blocks(as_dict(report).get("tasks")):
        if isinstance(task.get("id"), str):
            tasks[task["id"]] = {"started": task.get("started"), "attempts": blocks(task.get("attempts"))}
    return tasks


def spent(attempts):
    return sum(attempt["api_usd"] for attempt in attempts if number(attempt.get("api_usd")))


def with_role(task, *roles):
    return [attempt for attempt in task["attempts"] if attempt.get("role") in roles]


def director_tasks(sessions, ledger):
    found = {}
    for requests, calls in sessions:
        positions = defaultdict(list)
        for index, request in enumerate(requests):
            if request["task"] in ledger:
                positions[request["task"]].append(index)
        for task, indexes in positions.items():
            own = [requests[index] for index in indexes]
            last = indexes[-1]
            stats = calls.get(task, {"count": 0, "chars": 0, "skill_chars": 0, "run_requests": []})
            run_contexts = [request["context"] for request in own if request["id"] in stats["run_requests"]]
            info = found.setdefault(task, {
                "start": own[0]["context"], "opus": True, "usd": 0.0, "context_tokens": 0, "later": 0,
                "run_context": 0, "calls": 0, "chars": 0,
            })
            info["opus"] = info["opus"] and all("opus" in request["model"] for request in own)
            info["usd"] += sum(usd(**request["values"]) for request in own)
            info["context_tokens"] += sum(request["context"] for request in own)
            info["later"] = sum(request["epoch"] == requests[last]["epoch"] for request in requests[last + 1:])
            info["run_context"] = max([info["run_context"], *run_contexts])
            info["calls"] += stats["count"]
            info["chars"] += stats["chars"] + stats["skill_chars"]
    return found


def delegation(info, task, profiles):
    implement = with_role(task, "implement", "retry")
    known = [profiles.get(attempt.get("session")) for attempt in implement]
    if not all(known) or not all(number(attempt.get("api_usd")) for attempt in implement):
        return None
    context = info["run_context"] or info["start"]
    tokens = info["chars"] / 4
    overhead = usd(read=info["calls"] * context + tokens * info["later"], write=tokens)
    carried = usd(read=sum(work["added"] for work in known) * info["later"])
    savings = {}
    for name, factor, ratio, total_writes, carry in SCENARIOS:
        inline = sum(usd(
            read=(work["requests"] * context + work["work_reads"]) / factor,
            write=max(0, work["writes"] - work["base"]) if total_writes else work["peak"],
            output=work["output"] * ratio,
        ) for work in known)
        savings[name] = inline + (carried if carry else 0) - overhead - spent(implement)
    return {"context": context, "implement_usd": spent(implement), "overhead_usd": overhead, "savings": savings}


def economics(measured):
    scenarios = {}
    for name, *_ in SCENARIOS:
        savings = [item["savings"][name] for item in measured]
        scenarios[name] = {
            "saving_usd": sum(savings), "median_saving_usd": statistics.median(savings) if savings else 0,
            "tasks_saved": sum(saving > 0 for saving in savings),
        }
    return {
        "tasks": len(measured), "implement_usd": sum(item["implement_usd"] for item in measured),
        "overhead_usd": sum(item["overhead_usd"] for item in measured), "scenarios": scenarios,
    }


def compaction_windows(windowed, matched):
    rows = []
    for window in (*WINDOWS, None):
        sessions, prompts, requests, autos = 0, 0, [], []
        for item in windowed:
            own = [request for request in item["requests"] if request["window"] == window and request["task"] in matched]
            found = [compact for compact in item["compactions"]
                     if compact["window"] == window and compact["task"] in matched]
            sessions += bool(own or found)
            prompts += sum(label == window and task in matched for label, task in item["prompts"])
            requests += own
            autos += found
        cost = sum(usd(**request["values"]) for request in requests)
        cost += sum(usd(read=compact["pre"], output=COMPACTION_OUTPUT_TOKENS) for compact in autos)
        rows.append({
            "window": NO_COMPACTION if window is None else f"{window // 1000}K",
            "sessions": sessions, "human_prompts": prompts, "requests": len(requests), "compactions": len(autos),
            "compactions_per_100_prompts": 100 * len(autos) / prompts if prompts else None,
            "mean_context": statistics.mean(request["context"] for request in requests) if requests else 0,
            "mean_write_tokens": statistics.mean(request["values"]["write"] for request in requests) if requests else 0,
            "usd": cost,
            "usd_per_request": cost / len(requests) if requests else None,
            "usd_per_prompt": cost / prompts if prompts else None,
        })
    return rows


def starting_context(origins, sessions, matched, director_usd):
    starts = [context for context, tasks in origins if not tasks.isdisjoint(matched)]
    priced = [request for requests, _ in sessions for request in requests if request["task"] in matched]
    median = statistics.median(starts) if starts else 0
    reread_usd = usd(read=sum(min(request["context"], median) for request in priced))
    rebuilds = sum(request["values"]["write"] >= median / 2 for request in priced)
    return {
        "sessions": len(starts), "median_tokens": median, "min_tokens": min(starts, default=0),
        "max_tokens": max(starts, default=0), "reread_usd": reread_usd,
        "reread_share": reread_usd / director_usd if director_usd else 0,
        "priced_requests": len(priced), "cache_rebuilds": rebuilds,
        "saving_usd_per_10k_tokens": usd(read=len(priced) * 10_000, write=rebuilds * 10_000),
    }


def tally(attempts):
    return {"count": len(attempts), "usd": spent(attempts)}


def review_study(reviews):
    every = [attempt for attempts in reviews for attempt in attempts]
    by_reason = defaultdict(list)
    for attempt in every:
        by_reason[str(attempt.get("review") or "unlabeled")].append(attempt)
    repeats, fix_loops = [], 0
    for attempts in reviews:
        passed = blocked = fixed = False
        for attempt in attempts:
            if passed:
                repeats.append(attempt)
            found = attempt.get("blocking")
            if token(found):
                blocked = blocked or found > 0
                passed = passed or found == 0
                fixed = fixed or (blocked and found == 0)
        fix_loops += fixed
    recorded = [attempt for attempt in every if token(attempt.get("blocking"))]
    return {
        **tally(every),
        "unpriced": sum(not number(attempt.get("api_usd")) for attempt in every),
        "tasks": sum(bool(attempts) for attempts in reviews),
        "tasks_with_more_than_one": sum(len(attempts) > 1 for attempts in reviews),
        "by_reason": {label: tally(by_reason[label]) for label in sorted(by_reason)},
        "recorded": tally(recorded),
        "with_blocking": tally([attempt for attempt in recorded if attempt["blocking"]]),
        "repeats_after_pass": tally(repeats),
        "fix_loop_tasks": fix_loops,
    }


def in_period(moment, since, until):
    return number(moment) and (since is None or moment >= since) and (until is None or moment < until)


def bootstrap(on, off):
    rng = random.Random(0)
    ratios = []
    for _ in range(RESAMPLES):
        sums = [(sum(row["usd"] for row in drawn), sum(row["prompts"] for row in drawn))
                for drawn in (rng.choices(arm, k=len(arm)) for arm in (on, off))]
        (on_usd, on_prompts), (off_usd, off_prompts) = sums
        if on_prompts and off_prompts and off_usd:
            ratios.append((on_usd / on_prompts) / (off_usd / off_prompts))
    if not ratios:
        return None
    ratios.sort()
    return [ratios[int(0.025 * len(ratios))], ratios[min(len(ratios) - 1, int(0.975 * len(ratios)))]]


def trial_study(rows, matched, ledger):
    claimed, arms = set(), {"on": [], "off": []}
    for row in rows:
        tasks = {request["task"] for request in row["requests"] if request["task"] in matched} - claimed
        claimed |= tasks
        arms[trial_arm(row["session"])].append({
            "prompts": row["prompts"], "requests": row["requests"],
            "director": sum(usd(**request["values"]) for request in row["requests"]),
            "managed": sum(spent(with_role(ledger[task], *MANAGED_ROLES)) for task in tasks),
        })
    result = {}
    for name, group in arms.items():
        for row in group:
            row["usd"] = row["director"] + row["managed"]
        contexts = [request["context"] for row in group for request in row["requests"]]
        prompts = sum(row["prompts"] for row in group)
        total = sum(row["usd"] for row in group)
        result[name] = {
            "sessions": len(group), "human_prompts": prompts,
            "director_usd": sum(row["director"] for row in group),
            "managed_usd": sum(row["managed"] for row in group),
            "usd_per_prompt": total / prompts if prompts else None,
            "mean_context": statistics.mean(contexts) if contexts else 0,
            "share_over_200k": sum(context > LONG_CONTEXT for context in contexts) / len(contexts) if contexts else 0,
        }
    on, off = result["on"], result["off"]
    ratio = on["usd_per_prompt"] / off["usd_per_prompt"] if on["usd_per_prompt"] and off["usd_per_prompt"] else None
    interval = bootstrap(arms["on"], arms["off"])
    if min(on["sessions"], off["sessions"]) < MIN_ARM_SESSIONS:
        verdict = "insufficient sample"
    elif interval and interval[1] < 1:
        verdict = "Orquesta saved"
    elif interval and interval[0] > 1:
        verdict = "Orquesta cost more"
    else:
        verdict = "inconclusive"
    return {**result, "ratio": ratio, "interval": interval, "verdict": verdict}


def study(report, accounts, since=None, until=None, trial=False):
    ledger = {task: info for task, info in ledger_tasks(report).items()
              if since is None and until is None or in_period(info["started"], since, until)}
    managed = {attempt["session"] for task in ledger.values() for attempt in task["attempts"]
               if attempt.get("role") != "session" and isinstance(attempt.get("session"), str)}
    started = [task["started"] for task in ledger.values() if number(task["started"])]
    listed_from = since if since is not None else min(started, default=time.time()) - 86400
    sessions, profiles, seen, seen_prompts, origins, rows = [], {}, set(), set(), {}, []
    windowed, seen_compactions, parsed = [], set(), []
    for account in accounts:
        for path, role in listar_conversaciones(account, None, listed_from):
            stem = Path(path).stem
            if stem in managed:
                profiles[stem] = profile(path) or profiles.get(stem)
            elif role == "director":
                requests, calls, session, prompt_ids, marks = parse(path)
                if since is not None or until is not None:
                    begun = next((request["time"] for request in requests), None)
                    if begun is None:
                        begun = os.path.getmtime(path)
                    if not in_period(begun, since, until):
                        continue
                first = next((request for request in requests if "opus" in request["model"]), None)
                if first:
                    _, tasks = origins.setdefault(first["id"], (first["context"], set()))
                    tasks.update(request["task"] for request in requests)
                # A resumed session copies the earlier requests into its new transcript.
                autos = assign_windows(requests, marks["compactions"])
                parsed.append((requests, calls, session, prompt_ids, marks, autos))
    # The transcript holding most of a session sets its windows, whatever order the files are listed in.
    for every, calls, session, prompt_ids, marks, autos in sorted(parsed, key=lambda item: -len(item[0])):
        requests = [request for request in every if request["id"] not in seen]
        seen.update(request["id"] for request in requests)
        prompt_ids = list(dict.fromkeys(uuid for uuid in prompt_ids if uuid not in seen_prompts))
        seen_prompts.update(prompt_ids)
        if requests:
            autos = [compact for compact in autos if compact["id"] not in seen_compactions]
            seen_compactions.update(compact["id"] for compact in autos if compact["id"])
            labels = []
            for uuid in prompt_ids:
                following = marks["prompt_at"][uuid]
                if following < len(every):
                    labels.append((every[following]["window"], every[following]["task"]))
            windowed.append({"requests": requests, "compactions": autos, "prompts": labels})
            sessions.append((requests, calls))
            rows.append({"session": session, "prompts": len(prompt_ids), "requests": requests})
    found = director_tasks(sessions, ledger)
    matched = {task: info for task, info in found.items() if info["opus"]}
    delegated = {task for task in matched if with_role(ledger[task], "implement", "retry")}
    director_usd = sum(info["usd"] for info in matched.values())
    reread_usd = usd(read=sum(info["context_tokens"] for info in matched.values()))

    regimes = []
    for _, label in BUCKETS:
        row = {"context": label}
        for mode, wanted in (("not_delegated", False), ("delegated", True)):
            group = [task for task, info in matched.items()
                     if bucket(info["start"]) == label and (task in delegated) == wanted]
            row[mode] = {
                "tasks": len(group), "director_usd": sum(matched[task]["usd"] for task in group),
                "managed_usd": sum(spent(with_role(ledger[task], "implement", "retry", "review",
                                                   "review-compact", "query")) for task in group),
            }
        regimes.append(row)

    measured = [item for item in (delegation(matched[task], ledger[task], profiles) for task in delegated) if item]
    reviews = [with_role(ledger[task], "review", "review-compact") for task in matched]
    starting = starting_context(origins.values(), sessions, matched, director_usd)
    result = {
        "coverage": {
            "ledger_tasks": len(ledger), "director_sessions": starting["sessions"], "matched_tasks": len(matched),
            "tasks_not_opus": len(found) - len(matched), "tasks_without_transcript": len(ledger) - len(found),
            "managed_runs": len(managed),
            "managed_transcripts_found": sum(bool(work) for work in profiles.values()),
        },
        "director": {"usd": director_usd, "reread_usd": reread_usd,
                     "reread_share": reread_usd / director_usd if director_usd else 0},
        "starting_context": starting,
        "context": regimes,
        "delegation": {
            "delegated_tasks": len(delegated), **economics(measured),
            "by_director_context": [
                {"context": label, **economics([item for item in measured if bucket(item["context"]) == label])}
                for _, label in BUCKETS
            ],
        },
        "reviews": review_study(reviews),
        "compaction": compaction_windows(windowed, matched),
    }
    if trial:
        result["trial"] = trial_study(rows, matched, ledger)
    return result


def print_study(result):
    coverage, director = result["coverage"], result["director"]
    print(f"Coverage: {coverage['matched_tasks']}/{coverage['ledger_tasks']} ledger tasks matched · "
          f"{coverage['tasks_without_transcript']} without a transcript · {coverage['tasks_not_opus']} not Opus · "
          f"{coverage['director_sessions']} director sessions · managed transcripts "
          f"{coverage['managed_transcripts_found']}/{coverage['managed_runs']}")
    print(f"Director spend US${director['usd']:.2f} · re-reading context {director['reread_share']:.0%}")
    starting = result["starting_context"]
    if starting["sessions"]:
        print(f"Starting context: {starting['sessions']} director sessions · median "
              f"{starting['median_tokens'] / 1000:.0f}K · min {starting['min_tokens'] / 1000:.0f}K · max "
              f"{starting['max_tokens'] / 1000:.0f}K · re-reading it {starting['reread_share']:.0%} of director spend")
        print(f"  each 10K tokens removed saves about US${starting['saving_usd_per_10k_tokens']:.2f} "
              f"({starting['priced_requests']} priced requests, {starting['cache_rebuilds']} cache rebuilds)")
    print("\nBy director context at the start of the task:")
    for row in result["context"]:
        if not (row["not_delegated"]["tasks"] or row["delegated"]["tasks"]):
            continue
        for mode in ("not_delegated", "delegated"):
            group = row[mode]
            print(f"  {row['context']:9} {mode.replace('_', ' '):14} tasks {group['tasks']:4} · director "
                  f"US${group['director_usd']:.2f} · managed US${group['managed_usd']:.2f}")
    economy = result["delegation"]
    print(f"\nDelegation (positive = delegating saved): {economy['tasks']}/{economy['delegated_tasks']} "
          f"delegated tasks measured")
    for group in ({"context": "all", **economy}, *economy["by_director_context"]):
        if not group["tasks"]:
            continue
        print(f"  director context {group['context']}: {group['tasks']} tasks · implementers "
              f"US${group['implement_usd']:.2f} · overhead US${group['overhead_usd']:.2f}")
        for name, scenario in group["scenarios"].items():
            print(f"    {name:17} net saving US${scenario['saving_usd']:+.2f} · median "
                  f"US${scenario['median_saving_usd']:+.2f} · {scenario['tasks_saved']}/{group['tasks']} saved")
    reviews = result["reviews"]
    print(f"\nReviews: {reviews['count']} · US${reviews['usd']:.2f} ({reviews['unpriced']} without cost) · "
          f"{reviews['tasks']} tasks, {reviews['tasks_with_more_than_one']} with more than one")
    for label, group in reviews["by_reason"].items():
        print(f"  {label}: {group['count']} · US${group['usd']:.2f}")
    recorded, blocking, repeats = (reviews[key] for key in ("recorded", "with_blocking", "repeats_after_pass"))
    if recorded["count"]:
        print(f"  recorded outcome: {recorded['count']} · US${recorded['usd']:.2f} · with blocking findings "
              f"{blocking['count']} · US${blocking['usd']:.2f}")
        print(f"  repeats after a pass: {repeats['count']} · US${repeats['usd']:.2f} · "
              f"tasks with a fix loop: {reviews['fix_loop_tasks']}")
    else:
        print("  no review in this period has a recorded outcome")
    print("\nCompaction windows:")
    for row in result["compaction"]:
        if not (row["requests"] or row["compactions"]):
            continue
        rate = "n/a" if row["compactions_per_100_prompts"] is None else f"{row['compactions_per_100_prompts']:.1f}"
        per_request = "n/a" if row["usd_per_request"] is None else f"US${row['usd_per_request']:.4f}"
        per_prompt = "n/a" if row["usd_per_prompt"] is None else f"US${row['usd_per_prompt']:.4f}"
        print(f"  {row['window']:18} sessions {row['sessions']:4} · prompts {row['human_prompts']:5} · requests "
              f"{row['requests']:6} · compactions {row['compactions']:4} ({rate} per 100 prompts) · mean context "
              f"{row['mean_context'] / 1000:.0f}K · mean cache write {row['mean_write_tokens'] / 1000:.1f}K · "
              f"{per_request} per request · {per_prompt} per prompt")


def print_trial(trial):
    print("\nSession trial (routing on vs off, assigned by session id):")
    for name in ("on", "off"):
        arm = trial[name]
        per_prompt = f"US${arm['usd_per_prompt']:.4f}" if arm["usd_per_prompt"] is not None else "n/a"
        print(f"  {name:3} sessions {arm['sessions']:4} · human prompts {arm['human_prompts']:5} · director "
              f"US${arm['director_usd']:.2f} · managed US${arm['managed_usd']:.2f} · per prompt {per_prompt} · "
              f"mean context {arm['mean_context'] / 1000:.0f}K · over 200K {arm['share_over_200k']:.0%}")
    if trial["ratio"] is None or trial["interval"] is None:
        print("  on/off ratio of USD per human prompt: n/a")
    else:
        low, high = trial["interval"]
        print(f"  on/off ratio of USD per human prompt: {trial['ratio']:.2f} (95% interval {low:.2f} to {high:.2f})")
    print(f"  Verdict: {trial['verdict']}")


def instant(text):
    try:
        return datetime.fromisoformat(text).timestamp()
    except (ValueError, OverflowError, OSError):
        raise argparse.ArgumentTypeError(f"expected an ISO 8601 date or date-time, got {text!r}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measure Orquesta on your own usage. Runs locally.")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--since", type=instant, help="start of the period (ISO 8601 date or local date-time)")
    parser.add_argument("--until", type=instant, help="end of the period, exclusive")
    parser.add_argument("--trial", action="store_true", help="compare sessions with routing on and off")
    parser.add_argument("--metrics", type=Path, help="read a saved `orquesta metrics report --json`")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.days <= 0:
        parser.error("--days expects a positive number")
    if args.since is not None and args.until is not None and args.until <= args.since:
        parser.error("--until must be after --since")
    days = max(1, math.ceil((time.time() - args.since) / 86400) + 1) if args.since is not None else args.days
    try:
        report = load_report(args.metrics, days)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("field_study: could not read the metrics report", file=sys.stderr)
        return 1
    result = study(report, cuentas_claude(), args.since, args.until, args.trial)
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        print_study(result)
        if args.trial:
            print_trial(result["trial"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
