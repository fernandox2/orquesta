import argparse
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path

import orquesta_ledger as ledger
import orquesta_policy as policy
import orquesta_provider as provider
import orquesta_route as router
import orquesta_workflow as workflow
from orquesta_registro import experimental_enabled, experimental_notice
from orquesta_usage import json_object, session_cursor


def add_verify(parser):
    parser.add_argument("--base", help="Git revision the change is compared against")
    parser.add_argument("--risk", choices=policy.RISKS, default="mechanical")
    parser.add_argument("--task", help="Orquesta task id")
    parser.add_argument("--json", action="store_true")


def add_route(parser):
    parser.add_argument("--kind", choices=router.KINDS, default="logic")
    parser.add_argument("--profile", choices=router.PROFILES, default="balanced")
    parser.add_argument("--model", help="pin a model for the task")
    parser.add_argument("--current-model", help="model of the current interactive session")
    parser.add_argument("--explore", action="append", default=[], metavar="QUESTION",
                        help="add an independent, read-only investigation")
    if provider.NAME == "codex":
        parser.add_argument("--visual", action="store_true", help="use Terra for visual investigation")


def positive(value):
    number = int(value)
    if not 1 <= number <= 3600:
        raise argparse.ArgumentTypeError("expected seconds between 1 and 3600")
    return number


def parser_for(command):
    parser = argparse.ArgumentParser(prog=f"orquesta {command}", allow_abbrev=False)
    if command == "start":
        parser.add_argument("prompt", nargs="?")
        return parser
    if command == "prepare":
        parser.add_argument("--local", action="store_true",
                            help="keep the policy in the Git common directory instead of the working tree")
        return parser
    if command == "track":
        parser.add_argument("event", choices=("start", "prompt", "stop", "interrupt"))
        return parser
    if command == "metrics":
        parser.add_argument("action", choices=("report",))
        parser.add_argument("--since", default="30d")
        parser.add_argument("--json", action="store_true")
        return parser
    if command == "benchmark":
        parser.add_argument("pairs", type=Path)
        parser.add_argument("--certify", action="store_true", help="enable adaptive routing for qualifying holdout groups")
        parser.add_argument("--release-check", action="store_true", help="require qualifying provider-wide holdout results")
        parser.add_argument("--json", action="store_true")
        return parser
    if command == "quota":
        parser.add_argument("--json", action="store_true")
        return parser
    add_verify(parser)
    if command in ("route", "run"):
        add_route(parser)
    if command == "route":
        parser.add_argument("--explain", action="store_true", help="show why this route was selected")
    if command in ("review", "run"):
        parser.add_argument("--brief", default="-", help="task brief path or - for stdin")
        parser.add_argument("--timeout", type=positive, default=600, help="seconds per agent invocation")
    if command == "review":
        parser.add_argument("--model")
        parser.add_argument("--full", action="store_true", help="use full independent review for this round")
        parser.add_argument("--incremental", action="store_true",
                            help="experimental: collect and compare review evidence across rounds")
        parser.add_argument("--output", type=Path, help="write the review evidence for CI")
    if command == "verify":
        parser.add_argument("--ci", action="store_true", help="verify an unmodified committed checkout")
        parser.add_argument("--review-receipt", type=Path)
        parser.add_argument("--output", type=Path, help="write verification results as JSON")
    if command == "run":
        parser.add_argument("--fast-feedback", action="store_true", help="try the configured focused tests before full checks")
        parser.add_argument("--incremental-review", action="store_true",
                            help="experimental: reuse evidence in successive independent reviews")
        parser.add_argument("--retries", type=int, choices=range(4), default=0)
        parser.add_argument("--baseline", action="store_true", help="measure direct implementation and project checks")
        parser.add_argument("--budget", type=positive, help="total seconds available to agents and checks")
        if len(provider.REVIEW_VARIANTS) > 1:
            parser.add_argument("--variant", choices=provider.REVIEW_VARIANTS, help="opt into a benchmark variant")
    return parser


def print_json(data):
    print(json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False))


def print_report(report, source=None):
    print(f"Verification {report['status']} · {report['risk']} · {report['fingerprint'][:12]}")
    if source:
        print(f"Policy: {source}")
    for entry in report["checks"]:
        details = entry.get("detail") or ", ".join(entry.get("paths", []))
        state = "cached" if entry.get("cached") else entry["status"]
        print(f"  {entry['id']} {state}" + (f" · {details}" if details else ""))
    review = report.get("review") or {}
    if review.get("required") is False:
        print(f"Independent review not required: {review['reason'].replace(': ', ' (')})")
    comparison = review.get("comparison")
    if comparison:
        from orquesta_review_evidence import summary
        print(summary(comparison))


def print_plan(decision, source):
    selected = decision["selected"]
    workers = []
    for role, slot in (("director", decision.get("director")),
                       *((role, selected[role]) for role in ("implement", "explore", "review"))):
        if slot:
            workers.append(f"{role} {slot['model'] or 'current/default'} ({slot['effort'] or 'default effort'})")
    print(f"{decision['provider']} · {selected['strategy']} · {' · '.join(workers)}")
    print(decision["reason"])
    print(f"Policy: {source}")
    quota = decision["quota"]
    print(f"Quota {quota['state']} · {quota['free_slots']} available agent slots")
    for item in decision["candidates"]:
        estimate = item["estimate"]
        print(f"  {item['strategy']} {item['implement']['model'] or 'current/default'}"
              f" · {estimate['n']} comparable tasks"
              + (f" · {estimate['tokens_per_acceptance']:,} tokens · "
                 f"{estimate['seconds_per_acceptance']:g}s per accepted task"
                 if estimate["tokens_per_acceptance"] is not None else ""))


def routed_base(root, task, name, requested, routed):
    trees = {policy.git_text(root, "rev-parse", "--verify", f"{commit}^{{tree}}") for commit in (requested, routed)}
    if len(trees) > 1:
        raise policy.WorkflowError(
            f"--base {name} ({requested}) differs from {routed}, the base task {task} was routed against. "
            f"Route the task again with --base {name}, or omit --base"
        )
    # The fingerprint covers the base commit, and Stop recomputes it from the routed one.
    return routed


def action_context(command, args):
    root = policy.repo_root()
    repo = workflow.identity(root)
    attached = ledger.get_task(args.task, provider.NAME, repo) if args.task else None
    if attached and attached["status"] != "open":
        raise policy.WorkflowError("The task has ended")
    worktree = None
    if command == "run" and args.kind != "query":
        worktree = args.worktree = workflow.task_worktree(root, args.task)
        root = worktree or root
    previous = attached["route"] if attached else None
    kind = getattr(args, "kind", None)
    # Use the base policy for every existing repository, including checks in CI.
    required = command not in ("route",) and not (command == "run" and kind == "query")
    try:
        base = policy.base_commit(root, args.base or (previous.get("base") if previous else None))
        if command in ("review", "verify") and args.base and previous and previous.get("base"):
            base = routed_base(root, args.task, args.base, base, previous["base"])
        data, source = policy.load_policy(root, base, required=required, allow_local=not getattr(args, "ci", False))
    except (policy.WorkflowError, OSError) as error:
        if not worktree:
            raise
        raise policy.WorkflowError(f"{error} (worktree: {worktree})") from error
    return root, repo, base, data, attached, source


def checks_cache_enabled(args):
    return not (getattr(args, "ci", False) or getattr(args, "baseline", False)
                or os.environ.get("ORQUESTA_BENCHMARK") == "1")


def requested_kind(args):
    if args.risk == "mechanical" or args.kind == "query":
        return args.kind
    return max((args.kind, args.risk), key=router.KINDS.index)


def decision_for(args, root, repo, base, data, attached, baseline=False):
    if len(args.explore) > 4:
        raise policy.WorkflowError("Use up to four independent investigations")
    kind = requested_kind(args)
    visual = getattr(args, "visual", False)
    if visual and kind != "query" and not args.explore:
        raise policy.WorkflowError("--visual needs a query or an exploration question")
    decision = router.plan(root, repo, kind, data, args.profile, args.model, args.current_model,
                           bool(attached), len(args.explore), baseline=baseline, visual=visual)
    decision["base"] = base
    return decision


def route_command(args, root, repo, base, data, attached, source):
    decision = decision_for(args, root, repo, base, data, attached)
    if attached:
        ledger.decide_task(args.task, provider.NAME, repo, root, decision["kind"], decision)
    session = attached["session"] if attached else os.environ.get("CLAUDE_CODE_SESSION_ID")
    isolation = workflow.route_isolation(root, session)
    if args.json:
        print_json({**decision, "policy_source": source, **({"isolation": isolation} if isolation else {})})
        return 0
    if args.explain:
        print_plan(decision, source)
    else:
        selected = decision["selected"]
        print(f"{selected['strategy']} {selected['implement']['model'] or 'current/default'}")
    if isolation:
        reason = f" ({isolation['reason']})" if isolation["reason"] else ""
        print(f"Isolation: {isolation['decision'].replace('-', ' ')}{reason}")
    return 0


def risk_for(args, attached, current, data):
    minimum = args.risk
    if attached and attached["kind"] in policy.RISKS:
        minimum = max((minimum, attached["kind"]), key=policy.RISKS.index)
    return policy.risk_for(current["paths"], data, minimum)


def verify_command(args, root, base, data, attached, source):
    if args.ci and not args.base:
        raise policy.WorkflowError("--ci requires the base revision supplied by CI")
    if args.ci and policy.git(root, "status", "--porcelain", "-z", "--untracked-files=normal"):
        raise policy.WorkflowError("CI verification requires a clean committed checkout")
    with operation(args.task, data):
        current = policy.snapshot(root, base, data)
        risk = risk_for(args, attached, current, data)
        if attached and not attached["route"]:
            repo = workflow.identity(root)
            chosen = parser_for("route").parse_args(["--kind", risk])
            decision = router.session_route(decision_for(chosen, root, repo, base, data, attached))
            ledger.decide_task(args.task, provider.NAME, repo, root, decision["kind"], decision)
        report = workflow.verify(root, data, current, risk, args.review_receipt, cache=checks_cache_enabled(args),
                                 task=args.task)
        if attached:
            report = ledger.record_check(args.task, provider.NAME, report)
    report = {**report, "policy_source": source}
    if args.output:
        policy.write_json(args.output, report)
    if args.json:
        print_json(report)
    else:
        print_report(report, source)
    return 0 if report["status"] == "pass" else 1


@contextmanager
def operation(task, data):
    with ExitStack() as held:
        if task:
            held.callback(settle, task=task)
            # Zero slots: the task stays busy before the capacity lease exists, while review runs its checks.
            held.enter_context(ledger.reserve("", 0, 0, workflow.gate_seconds(data) + 60, task=task))
        yield held


def review_command(args, root, repo, base, data, attached):
    with operation(args.task, data) as held:
        return review_held(args, root, repo, base, data, attached, held)


def review_held(args, root, repo, base, data, attached, held):
    brief = workflow.brief_from(args.brief)
    current = policy.snapshot(root, base, data)
    risk = risk_for(args, attached, current, data)
    pin = router.pinned_model(root, args.model) or (
        attached["route"].get("pinned_model") if attached and attached["route"] else None
    )
    reviewed_route = attached["route"]["selected"]["review"] if attached and attached["route"] else None
    if reviewed_route and risk == attached["kind"] and not args.model:
        chosen = reviewed_route
    else:
        chosen = router.assignment(pin or provider.model_for(root, risk, "review"), risk, "review")
    task = args.task or ledger.start_task(provider.NAME, repo, root, risk, variant="review")
    windows = provider.quota()
    account = provider.account()
    ledger.record_quota(provider.NAME, account, windows)
    status = "failed"
    finished = False
    try:
        report = policy.check_change(root, current, data, risk, require_review=False,
                                     cache=checks_cache_enabled(args), review_task=task, observe_tests=args.incremental)
        if report["status"] != "pass":
            ledger.record_blocked_review(task, report)
            blocked = []
            for item in report["checks"]:
                if item["status"] != "pass":
                    detail = item.get("detail") or ", ".join(item.get("paths", []))
                    blocked.append(f"{item['id']} ({item['status']}{': ' + detail if detail else ''})")
            state = "failed" if report["status"] == "fail" else "pending"
            raise policy.WorkflowError(f"Checks {state} before review: {', '.join(blocked)}")
        cached = {entry["id"] for entry in report["checks"] if entry.get("cached")}
        witness_seconds = sum(policy.test_replay_timeout(entry) for entry in data.get("checks", [])
                              if args.incremental and not args.full and entry["id"] in cached)
        held.enter_context(ledger.reserve(account, router.capacity(windows), 1,
                                          2 * args.timeout + witness_seconds + 60, task=task))
        receipt = workflow.review_change(root, task, data, current, risk, chosen, brief,
                                         lambda: args.timeout, report=report, variant="full" if args.full else "compact",
                                         incremental=args.incremental, persist=False)
        publish_receipt = partial(workflow.write_review, root, receipt, args.output, args.incremental)
        if receipt["blocking"]:
            publish_receipt()
        else:
            review_key = policy.review_generation_key(task, report["fingerprint"])
            generations = {**report["check_generations"], review_key: receipt["review_generation"]}
            proof = ledger.publish_verification(
                task, provider.NAME, {**report, "check_generations": generations}, count_check=False,
                finish_as=None if args.task else "answered", on_pass=publish_receipt)
            finished = not args.task
            if proof["status"] != "pass":
                raise policy.WorkflowError(proof["checks"][-1]["detail"])
            ledger.clear_findings(workflow.identity(root), root)
        status = "answered"
        if args.json:
            print_json(receipt)
        else:
            print(f"Independent review · {receipt['model']} · {len(receipt['blocking'])} blocking findings")
            if receipt.get("comparison"):
                from orquesta_review_evidence import summary
                print(summary(receipt["comparison"]))
            for item in receipt["blocking"]:
                print(f"  {item['path']}:{item['line']} {item['message']}")
        return 1 if receipt["blocking"] else 0
    finally:
        if not args.task and not finished:
            ledger.finish_task(task, provider.NAME, status)
        ledger.record_quota(provider.NAME, account, provider.quota())


def run_command(args, root, repo, base, data, attached):
    with operation(args.task, data) as held:
        return run_held(args, root, repo, base, data, attached, held)


def run_held(args, root, repo, base, data, attached, held):
    if args.fast_feedback and (args.baseline or args.kind == "query"):
        raise policy.WorkflowError("--fast-feedback requires a managed code change")
    if args.incremental_review and (args.baseline or args.kind == "query"):
        raise policy.WorkflowError("--incremental-review requires a managed code change")
    if args.baseline and (attached or args.explore or getattr(args, "variant", None) not in (None, "full")):
        raise policy.WorkflowError("A direct baseline uses a standalone implementation")
    brief = workflow.brief_from(args.brief)
    stored = attached["route"] if attached else None
    if (stored and stored["selected"].get("variant") != router.SESSION_VARIANT and not args.model
            and not args.current_model and not args.base and not getattr(args, "visual", False)):
        if requested_kind(args) != stored["kind"] or len(args.explore) != stored["selected"]["explorations"]:
            raise policy.WorkflowError("Run must match the recorded kind and exploration count")
        decision = stored
    else:
        decision = decision_for(args, root, repo, base, data, attached, baseline=args.baseline)
    requested = getattr(args, "variant", None)
    variant = requested if requested in ("compact", "focused") else "full"
    if variant != "full":
        decision = {**decision, "selected": {**decision["selected"], "variant": variant}}
        decision["selected"]["signature"] = router.signature(decision["selected"])
    kind = decision["kind"]
    category = "baseline" if args.baseline else ("workflow" if variant == "full" else variant)
    task = args.task or ledger.start_task(provider.NAME, repo, root, kind, category)
    ledger.decide_task(task, provider.NAME, repo, root, kind, decision)
    status = "failed"
    finished = False
    worktree = getattr(args, "worktree", None)
    location = {"worktree": str(worktree)} if worktree else {}
    try:
        status, response, report = workflow.execute(
            root, data, base, kind, decision, task, brief, args.explore, args.timeout, args.retries,
            baseline=args.baseline, budget=args.budget, variant=variant, cache=checks_cache_enabled(args),
            review_variant="full" if requested == "full" else "compact",
            fast_feedback=args.fast_feedback, incremental_review=args.incremental_review, held=held,
        )
        if status == "accepted":
            status = "unverified"
            publish_receipt = (partial(workflow.write_review, root, report["review"], None, args.incremental_review)
                               if "session" in report.get("review", {}) else None)
            if args.task:
                report = ledger.record_check(task, provider.NAME, report, on_pass=publish_receipt)
            else:
                report = ledger.finish_task(task, provider.NAME, "accepted", report, on_pass=publish_receipt)
                finished = True
            if report["status"] == "pass":
                status = "accepted"
                if publish_receipt:
                    ledger.clear_findings(workflow.identity(root), root)
        changes = policy.change_summary(root, report) if report is not None else None
        if args.json:
            print_json({"task": task, "status": status, "route": decision, "result": response, "verification": report,
                        **({"changes": changes} if changes else {}), **location})
        else:
            print(response)
            if worktree:
                print(f"Worktree: {worktree}")
            if report is not None:
                print_report(report)
                print("\n".join(policy.change_lines(changes)))
            print(f"Task {task} · {status}")
        return 0 if status in ("accepted", "answered") else 1
    except policy.WorkflowError as error:
        if not args.json:
            if worktree:
                print(f"Worktree: {worktree}")
            raise
        print_json({"task": task, "status": status, "error": str(error), **location})
        return 1
    except KeyboardInterrupt:
        status = "abandoned"
        raise
    finally:
        if not args.task and not finished:
            ledger.finish_task(task, provider.NAME, status)


def report_metrics(args):
    if re.fullmatch(r"[0-9]{1,5}d", args.since) is None:
        raise policy.WorkflowError("--since expects a number of days, for example 30d")
    since = time.time() - int(args.since[:-1]) * 86400
    rows = ledger.task_rows(provider.NAME, since)
    workflow_rows = [row for row in rows if row["variant"] == "workflow"]
    changes = [row for row in workflow_rows if row["route"]]
    prompt_rows = [row for row in workflow_rows if not row["route"]]
    baseline = [row for row in rows if row["variant"] == "baseline"]
    labels = provider.account_labels()
    observations = []
    for window in ledger.quota_deltas(provider.NAME, since):
        account = window.pop("account")
        observations.append({**window, "account": labels.get(account) or account.partition(":")[2][:8]})
    report = {
        "version": 2, "provider": provider.NAME, "since_days": int(args.since[:-1]),
        "workflow": ledger.totals(changes), "unpaired_baseline": ledger.totals(baseline),
        "prompts": {
            "answered": sum(row["status"] == "answered" for row in prompt_rows),
            "unrouted_changes": sum(row["status"] == "unverified" for row in prompt_rows),
            "interrupted": sum(row["status"] == "abandoned" for row in prompt_rows),
            "open": sum(row["ended"] is None for row in prompt_rows),
        },
        "quota_window_observations": observations,
        "reviews": ledger.review_totals(rows), "tasks": rows,
        "blocked_reviews": ledger.blocked_review_totals(provider.NAME, since),
    }
    if args.json:
        print_json(report)
        return 0
    data = report["workflow"]
    def known(value, suffix=""):
        return f"{value}{suffix}" if value is not None else "unknown"
    print(f"{provider.NAME} · {data['tasks']} tasks · {data['accepted']} accepted · {data['answered']} answers")
    print(f"{data['unverified']} unverified · {data['failed']} failed · {data['abandoned']} abandoned · {data['open']} open")
    print(f"Tokens per accepted change {known(data['tokens_per_accepted'])}"
          f" · {data['complete_token_tasks']}/{data['change_tasks']} changes fully measured")
    print(f"Elapsed p50 {known(data['elapsed_p50_seconds'], 's')} · p95 {known(data['elapsed_p95_seconds'], 's')}"
          f" · agent time {data['agent_seconds']:g}s · {data['first_pass']} accepted on first verification")
    print(f"API-equivalent USD {known(data['api_usd'])} · billed USD {known(data['billed_usd'])}"
          f" · across {data['cost_samples']['api_usd']} and {data['cost_samples']['billed_usd']} measured attempts")
    prompts = report["prompts"]
    print(f"Prompts without a route · {prompts['answered']} answered · {prompts['unrouted_changes']} with changes"
          f" · {prompts['interrupted']} interrupted · {prompts['open']} open")
    if report["quota_window_observations"]:
        for window in report["quota_window_observations"]:
            print(f"Account quota {window['account']} {window['window']} · {window['points']:g} pp"
                  f" · {window['n']} observations")
    else:
        print("Account quota change unknown")
    for mode, group in report["reviews"].items():
        if group["attempts"]:
            reasons = "".join(f" · {reason} {count}" for reason, count in sorted(group["reasons"].items()))
            attempts = group["attempts"]
            print(f"Reviews {mode} · {attempts} {'attempt' if attempts == 1 else 'attempts'} · "
                  f"{known(group['tokens'])} tokens{reasons}")
    return 0


def quota_command(args):
    windows = provider.quota()
    result = {"provider": provider.NAME, "state": router.quota_state(windows),
              "windows": windows, "capacity": router.capacity(windows)}
    if args.json:
        print_json(result)
    else:
        print(f"{provider.NAME} quota · {result['state']}")
        for window in windows:
            print(f"  {window['window']} {window['used']:g}% · resets {time.strftime('%c', time.localtime(window['resets_at']))}")
    return 0


def changed_since(root, started):
    try:
        entries = policy.git(root, "status", "--porcelain", "-z", "--no-renames", required=False)
        if entries is None:
            return False
        for entry in entries.split(b"\0"):
            if len(entry) > 3:
                try:
                    if os.stat(os.path.join(os.fsdecode(root), os.fsdecode(entry[3:]))).st_mtime > started:
                        return True
                except OSError:
                    continue
        stamp = policy.git_text(root, "log", "-1", "--format=%ct", required=False)
        return bool(stamp) and int(stamp) > started
    except (policy.WorkflowError, ValueError, OSError):
        return False


def close_state(row, event):
    if event != "stop":
        return "abandoned"
    if row["kind"] == "query":
        return "answered"
    if row["kind"] == "unclassified":
        return "unverified" if changed_since(row["root"], row["started"]) else "answered"
    if row["fingerprint"] and row["route"] and row.get("checked_head"):
        # The ledger confirms this proof against Git after acquiring its writer lock.
        return "accepted"
    return "unverified"


def close_native(row, event, transcript):
    result = provider.session_usage(transcript or row["transcript"], row["cursor"], row["started"])
    ledger.finish_session(row, close_state(row, event), event, result)


def settle(task=None):
    for row in ledger.stopped_tasks(provider.NAME, task):
        ledger.finish_stopped(row, close_state(row, row["event"]))


def track(event):
    if os.environ.get("ORQUESTA_MANAGED") == "1":
        return 0
    payload = json_object(sys.stdin.read())
    settle()
    if event == "start":
        bin_dir = Path(__file__).resolve().parents[1] / "bin"
        launcher = bin_dir / ("orquesta.cmd" if os.name == "nt" else "orquesta")
        print_json({"hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": (
                "Make a small repository change within the repository's review threshold (2 files and 30 changed "
                "lines by default), not critical, directly, in a linked worktree if the repository has a remote, "
                "then run `orquesta verify --task <id> --risk <mechanical|logic>`. If it reports the independent "
                "review pending, run `orquesta review --task <id> --brief -` with the request, then verify again. "
                "Use the Orquesta task skill before editing larger or critical changes. "
                f"The Orquesta launcher is {launcher}."
            ),
        }})
        return 0
    session = payload.get("session_id")
    cwd = payload.get("cwd")
    transcript = payload.get("transcript_path")
    if not isinstance(session, str) or not isinstance(cwd, str) or not session:
        return 0
    if not isinstance(transcript, str):
        transcript = None
    if event == "prompt":
        try:
            root = policy.repo_root(cwd)
        except policy.WorkflowError:
            return 0
        active = ledger.active_task(provider.NAME, session)
        if active:
            close_native(active, "interrupt", transcript)
        task = ledger.start_task(provider.NAME, workflow.identity(root), root, "unclassified",
                                 session=session, transcript=transcript, cursor=session_cursor(transcript))
        if provider.NAME == "claude":
            # The Codex package does not bundle orquesta_cuenta.
            from orquesta_cuenta import cuenta_actual, route_enabled
            if not route_enabled(str(root), cuenta_actual(), session):
                return 0
        context =f"Orquesta task ID for this turn: {task}. Use --task {task} for route and verification."
        model = payload.get("model")
        if isinstance(model, str) and provider.valid_model(model):
            context += f" Current model: {model}."
        if provider.NAME == "claude":
            context += provider.context_notice(transcript, root)
        print_json({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}})
        return 0
    active = ledger.active_task(provider.NAME, session)
    if active and event == "stop" and provider.NAME == "claude" and payload.get("stop_hook_active") is not True:
        from orquesta_cuenta import cuenta_actual, route_enabled
        if (route_enabled(active["root"], cuenta_actual(), session) and close_state(active, "stop") == "unverified"
                and changed_since(active["root"], active["started"])):
            print_json({"decision": "block", "reason": (
                f"Files changed in {active['root']} during this turn without a passing verification. Run "
                f"`orquesta verify --task {active['id']} --risk <mechanical|logic|critical>` (then "
                f"`orquesta review --task {active['id']} --brief -` if verify reports the independent review "
                "pending), or say in your reply why those changes are not this session's to verify."
            )})
            return 0
    if active:
        close_native(active, event, transcript)
        ledger.record_quota(provider.NAME, provider.account(), provider.quota())
    return 0


def main(command, argv):
    if command == "metrics" and provider.NAME == "claude":
        if argv[:1] == ["verify"] or (argv[:1] == ["report"] and "--legacy" in argv[1:]):
            import cmd_metrics
            return cmd_metrics.main([arg for arg in argv if arg != "--legacy"])
    args = parser_for(command).parse_args(argv)
    try:
        if command == "start":
            return provider.start_director(Path.cwd(), args.prompt)
        if command == "prepare":
            path, created = policy.prepare(policy.repo_root(), local=args.local)
            print(f"{'Created' if created else 'Found'} {path}. Confirm the commands for each component.")
            return 0
        if command == "metrics":
            return report_metrics(args)
        if command == "benchmark":
            from orquesta_benchmark import from_file
            report = from_file(args.pairs, provider.NAME, args.certify)
            if args.json:
                print_json(report)
            else:
                for group in (*report["groups"], report["release"]):
                    print(f"{group['kind']} · {group['split']} · {group['mode']} · {group['pairs']} paired trials"
                          f" · qualifies {group['qualifies']}")
                    for label, key in (("USD", "usd"), ("Tokens", "token"), ("Time", "time")):
                        value = group[f"{key}_savings_percent"]
                        interval = group[f"{key}_savings_95_percent_interval"]
                        measured = "unknown" if value is None else f"{value:.1f}%"
                        print(f"  {label} savings {measured} · 95% interval {interval or 'unavailable'}")
                    for reason in group["reasons"]:
                        print(f"  not qualified: {reason}")
                for experiment in report["experiments"]:
                    compared = experiment["compared_to_workflow"]
                    print(f"{experiment['experiment']} · {experiment['split']} · {compared['pairs']} matched trials")
                    for name, arm in (
                        ("baseline", experiment["compared_to_direct"]["baseline"]),
                        ("workflow", compared["workflow"]), ("variant", compared["variant"]),
                    ):
                        print(f"  {name} · {arm['tokens_per_accepted']} tokens per accepted change"
                              f" · {arm['accepted']}/{arm['runs']} accepted · {arm['escaped_defects']} escaped defects"
                              f" · {arm['retries']} retries · p50 {arm['p50_seconds']}s · p95 {arm['p95_seconds']}s")
            certified = any(group["qualifies"] for group in report["groups"])
            release = report["release"]["qualifies"]
            if (args.certify and not certified) or (args.release_check and not release):
                return 1
            return 0
        if command == "track":
            return track(args.event)
        if command == "quota":
            return quota_command(args)
        option = next((flag for flag, name in (("--incremental", "incremental"),
                                               ("--incremental-review", "incremental_review"))
                       if getattr(args, name, False)), None)
        if option and not experimental_enabled():
            error = policy.WorkflowError(experimental_notice(option))
            if not args.json:
                raise error
            print_json({"error": str(error)})
            return 1
        root, repo, base, data, attached, source = action_context(command, args)
        if command == "route":
            return route_command(args, root, repo, base, data, attached, source)
        if command == "verify":
            return verify_command(args, root, base, data, attached, source)
        if command == "review":
            return review_command(args, root, repo, base, data, attached)
        return run_command(args, root, repo, base, data, attached)
    except (policy.WorkflowError, OSError, sqlite3.Error) as error:
        print(f"orquesta {command}: {error}", file=sys.stderr)
        return 1
