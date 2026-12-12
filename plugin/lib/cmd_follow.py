"""Persist PR decisions in the Git common directory for both Orquesta plugins."""
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import urlsplit
import uuid

from cmd_wait_ci import GhAusente, GhFalla, action_job, complete_rollup, ejecutar_gh
from orquesta_platform import pid_alive
from orquesta_policy import git_path, repo_root, WorkflowError


PR_FIELDS = "number,url,headRefOid,state,isDraft,updatedAt"
FIELDS = PR_FIELDS + ",reviewDecision,mergeStateStatus,statusCheckRollup"
TERMINAL = ("CLOSED", "MERGED")
FAILED = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}
PENDING = {"EXPECTED", "PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}
TARGETS = ("checks", "approval", "merge")
SCHEMA = """CREATE TABLE IF NOT EXISTS follows (
    url TEXT PRIMARY KEY, number INTEGER NOT NULL, goal TEXT NOT NULL, required TEXT NOT NULL,
    snapshot TEXT NOT NULL, seen TEXT, observed REAL NOT NULL, selected REAL NOT NULL,
    monitor INTEGER NOT NULL, interval INTEGER NOT NULL, owner TEXT, expires REAL NOT NULL DEFAULT 0,
    lease_epoch INTEGER NOT NULL DEFAULT 0
)"""


def parse(command, argv):
    parser = argparse.ArgumentParser(prog="orquesta " + command)
    parser.add_argument("pr", nargs=None if command == "follow" else "?", help="PR number or URL")
    parser.add_argument("--json", action="store_true")
    if command == "follow":
        parser.add_argument("--until", choices=TARGETS, default="checks")
        parser.add_argument("--require", action="append", default=[], metavar="CHECK")
        parser.add_argument("--interval", type=int, default=30, metavar="SECONDS")
        parser.add_argument("--once", action="store_true", help="record the PR without a background monitor")
    else:
        parser.add_argument("--stop", action="store_true", help="stop monitoring and keep the last observation")
    args = parser.parse_args(argv)
    if args.pr and not (re.fullmatch(r"[1-9][0-9]*", args.pr) or pr_url(args.pr)):
        parser.error("expected a PR number or an HTTPS pull request URL")
    if command == "follow" and (not 1 <= args.interval <= 3600 or any(not s.strip() for s in args.require)):
        parser.error("expected an interval of 1–3600 seconds and nonempty check names")
    return args


def pr_url(value):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
    except ValueError:
        return False
    return (url.scheme == "https" and url.hostname and not url.username and not url.password
            and not url.query and not url.fragment and re.fullmatch(r"/[^/]+/[^/]+/pull/[1-9][0-9]*/?", url.path))


class ReviewHeadChanged(WorkflowError):
    def __init__(self, url, previous, reported):
        super().__init__(f"PR head changed while reading reviews: {previous[:12]} and {reported[:12]}")
        self.url = url
        self.previous = previous
        self.reported = reported


def head_review(url, head, aggregate):
    parsed = urlsplit(url)
    owner, repo, _, number = parsed.path.strip("/").split("/")
    query = """query($owner:String!, $repo:String!, $number:Int!, $endCursor:String) {
      repository(owner:$owner, name:$repo) { pullRequest(number:$number) {
        url headRefOid reviewDecision updatedAt author { __typename ... on User { id } }
        reviews(first:100, after:$endCursor, states:[APPROVED,CHANGES_REQUESTED,DISMISSED]) {
          totalCount pageInfo { hasNextPage endCursor }
          nodes { id submittedAt state authorCanPushToRepository author { __typename ... on User { id } } commit { oid } }
        }
      } }
    }"""
    pages = ejecutar_gh(["api", "graphql", "--hostname", parsed.hostname, "--paginate", "--slurp",
                         "-f", "query=" + " ".join(query.split()), "-f", "owner=" + owner,
                         "-f", "repo=" + repo, "-F", "number=" + number])
    if not isinstance(pages, list) or not pages:
        raise ValueError("missing review pages")
    seen, cursors, opinions = set(), set(), {}
    expected = None
    for index, page in enumerate(pages):
        pr = page["data"]["repository"]["pullRequest"]
        if pr["url"].rstrip("/").lower() != url.rstrip("/").lower():
            raise ValueError("invalid PR review page")
        reported = pr["headRefOid"]
        if not isinstance(reported, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", reported):
            raise ValueError("missing review head")
        if reported != head:
            raise ReviewHeadChanged(url, head, reported)
        if page.get("errors") or (pr["reviewDecision"] or "") != aggregate:
            raise ValueError("incomplete review page or changed PR review decision")
        connection = pr["reviews"]
        count = connection["totalCount"]
        observation = (count, pr["updatedAt"])
        if index == 0:
            expected = observation
        nodes, info = connection["nodes"], connection["pageInfo"]
        if (expected != observation or type(count) is not int or count < 0 or not isinstance(nodes, list)
                or info["hasNextPage"] is not (index < len(pages) - 1)):
            raise ValueError("incomplete review pagination")
        if info["hasNextPage"]:
            cursor = info["endCursor"]
            if not cursor or cursor in cursors:
                raise ValueError("invalid review page cursor")
            cursors.add(cursor)
        for review in nodes:
            review_id = review["id"]
            if not isinstance(review_id, str) or not review_id or review_id in seen:
                raise ValueError("missing or duplicated review")
            seen.add(review_id)
            actor, state = review["author"], review["state"]
            if not actor or actor["__typename"] != "User" or actor == pr["author"]:
                continue
            can_push = review["authorCanPushToRepository"]
            if type(can_push) is not bool:
                raise ValueError("missing review author permission")
            if not can_push:
                continue
            if state in ("COMMENTED", "PENDING"):
                continue
            if state not in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                raise ValueError("unknown review state")
            user = actor["id"]
            timestamp = datetime.fromisoformat(review["submittedAt"].replace("Z", "+00:00"))
            if not isinstance(user, str) or not user or timestamp.tzinfo is None:
                raise ValueError("incomplete submitted review")
            opinion = state if (review["commit"] or {}).get("oid") == head else ""
            last = opinions.get(user)
            if last is None or timestamp > last[0]:
                opinions[user] = timestamp, opinion
            elif timestamp == last[0] and opinion != last[1]:
                opinions[user] = timestamp, ""  # Conflicting opinions with no observable order.
    if len(seen) != expected[0]:
        raise ValueError("missing submitted reviews")
    states = {opinion for _, opinion in opinions.values()}
    opinion = "APPROVED" if "APPROVED" in states else ""
    if "CHANGES_REQUESTED" in states:
        opinion = "CHANGES_REQUESTED"
    updated = datetime.fromisoformat(expected[1].replace("Z", "+00:00"))
    if updated.tzinfo is None:
        raise ValueError("missing review update time")
    return opinion, [updated.timestamp(), max((t.timestamp() for t, _ in opinions.values()), default=0)]


def check_time(value):
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo and stamp.year > 1:
                return stamp.timestamp()
        except (ValueError, OverflowError, OSError):
            pass  # GitHub can emit a missing or default start time.


def check_history(raw, head, url):
    if not isinstance(raw, (type(None), list)):
        raise ValueError("incomplete check rollup")
    checks = []
    retired = set()
    for item in complete_rollup(raw or [], head, url):
        name = item.get("name") or item.get("context")
        if not isinstance(name, str) or not name:
            raise ValueError("check has no name")
        status = item.get("status")
        state = (item.get("conclusion") if status == "COMPLETED" else status) or item.get("state") or "UNKNOWN"
        checks.append({"name": name, "workflow": item.get("workflowName") or "", "state": state,
                       "link": item.get("detailsUrl") or item.get("targetUrl") or ""})
        if item.get("context"):
            checks[-1]["status_context"] = True
        started = check_time(item.get("startedAt"))
        event = check_time(item.get("completedAt")) if status == "COMPLETED" else None
        if event is None:
            event = check_time(item.get("createdAt"))
        if event is not None or started is not None:
            checks[-1]["event_time"] = event if event is not None else started
            if started is not None and not item.get("context"):
                checks[-1]["started_at"] = started
        retired.update(item.get("retired_job_ids", ()))
        if "attempt_evidence" in item:
            checks[-1]["attempt_evidence"] = item["attempt_evidence"]
        if item.get("attempt_unconfirmed"):
            checks[-1]["attempt_unconfirmed"] = True
        if "uncertainty" in item:
            checks[-1]["uncertainty"] = item["uncertainty"]
            checks[-1]["resolution"] = item["resolution"]
    return sorted(checks, key=lambda c: (c["workflow"], c["name"], c["link"], c["state"])), sorted(retired)


def observe(pr, confirm_approval=False):
    try:
        return read_observation(pr, confirm_approval)
    except ReviewHeadChanged as conflict:
        # The review endpoint has positively identified another head. A 403 or
        # an isolated repeat from the first replica cannot corroborate its SHA.
        try:
            current = read_observation(conflict.url, confirm_approval)
        except ReviewHeadChanged:
            raise
        except WorkflowError as error:
            raise conflict from error
        if current["sha"] != conflict.reported and current.get("reviews_complete") is not True:
            raise conflict
        return current


def read_observation(pr, confirm_approval):
    try:
        details_error = None
        try:
            record = ejecutar_gh(["pr", "view", pr, "--json", FIELDS], timeout=20)
        except GhFalla as error:
            # Review or check permissions may be narrower than access to the PR itself.
            record = ejecutar_gh(["pr", "view", pr, "--json", PR_FIELDS], timeout=20)
            details_error = str(error)
        url, head, number = record["url"], record["headRefOid"], record["number"]
        if (not pr_url(url) or not isinstance(number, int) or int(url.rstrip("/").rsplit("/", 1)[1]) != number
                or not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", head)
                or record["state"] not in ("OPEN", "CLOSED", "MERGED")
                or not isinstance(record["isDraft"], bool)):
            raise ValueError("incomplete PR observation")
        if (pr.isdigit() and int(pr) != number) or (pr_url(pr) and pr.rstrip("/").lower() != url.rstrip("/").lower()):
            raise ValueError("GitHub returned a different PR")
        checks, retired = [], []
        identity_only = details_error is not None
        checks_unreadable = identity_only
        review, merge = None, None
        if details_error is None:
            review, merge = record["reviewDecision"] or "", record["mergeStateStatus"]
            try:
                checks, retired = check_history(record["statusCheckRollup"], head, url)
                unresolved = [f"{c['name']}: {c['uncertainty']}" for c in checks if "uncertainty" in c]
                if unresolved:
                    details_error = "; ".join(unresolved)
                    if record["state"] in TERMINAL:
                        checks = [c for c in checks if "uncertainty" not in c]
            except (GhAusente, GhFalla, KeyError, TypeError, ValueError, AttributeError) as error:
                # The initial PR read established identity and state. A missing
                # page cannot establish the latest outcomes for that head.
                checks_unreadable = True
                details_error = str(error)
        evidence = {"checks_complete": details_error is None}
        if identity_only:
            if not record.get("updatedAt"):
                raise ValueError("missing update time in PR identity response")
            evidence.update(identity_only=True, reviews_complete=False, reviews_error=details_error)
        if checks_unreadable:
            evidence["checks_unreadable"] = True
        if details_error is not None:
            evidence["checks_error"] = details_error
        if record.get("updatedAt"):
            updated = datetime.fromisoformat(record["updatedAt"].replace("Z", "+00:00"))
            if updated.tzinfo is None:
                raise ValueError("missing PR update time")
            evidence["pr_updated_at"] = updated.timestamp()
        if retired:
            evidence["retired_action_job_ids"] = retired
        if confirm_approval and record["state"] == "OPEN" and review in ("", "APPROVED"):
            try:
                evidence["head_review"], evidence["review_version"] = head_review(url, head, review)
                evidence["reviews_complete"] = True
            except (GhAusente, GhFalla, KeyError, TypeError, ValueError, AttributeError) as error:
                evidence.update(reviews_complete=False, reviews_error=str(error))
        return {**evidence, "url": url, "number": number, "sha": head, "state": record["state"], "draft": record["isDraft"],
                "review": review, "merge": merge, "checks": checks}
    except (GhAusente, GhFalla, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise WorkflowError(f"invalid GitHub PR observation: {exc}") from exc


def decision(snap, goal, required):
    checks = snap["checks"]
    failed = [item["name"] for item in checks if item["state"] in FAILED]
    states = {item["state"] for item in checks}
    required_pending = [name for name in required if not any(c["name"] == name for c in checks)
                        or any(c["state"] != "SUCCESS" for c in checks if c["name"] == name)]
    complete = snap.get("checks_complete", True)
    requirements_met = not required_pending and (not required or complete)
    if snap["state"] == "MERGED":
        return "merged", "PR merged", True
    if snap["state"] == "CLOSED":
        return "closed", "PR closed without merging", True
    checks_passed = complete and "SUCCESS" in states and states <= {"SUCCESS", "SKIPPED", "NEUTRAL"} and requirements_met
    approved = snap["review"] in ("", "APPROVED") and snap.get("reviews_complete", True) and snap.get("head_review") == "APPROVED"
    done = goal == "checks" and checks_passed or goal == "approval" and approved and requirements_met
    if failed:
        return "failed", "Inspect failed checks: " + ", ".join(failed), done
    if snap["review"] == "CHANGES_REQUESTED" or snap.get("head_review") == "CHANGES_REQUESTED":
        return "changes-requested", "Address the requested changes", done
    if snap["merge"] == "DIRTY":
        return "conflict", "Resolve the branch conflict", done
    if required_pending:
        return "waiting-checks", "Await successful required checks: " + ", ".join(required_pending), done
    if not requirements_met:
        return "waiting-checks", "Await complete results for the required checks: " + ", ".join(required), False
    if states & PENDING:
        return "waiting-checks", "Wait for checks in progress", done
    if not complete or states - {"SUCCESS", "NEUTRAL", "SKIPPED"} or "SUCCESS" not in states:
        return "unknown-checks", "Check coverage is incomplete or no successful check was observed", done
    if snap["draft"]:
        return "draft", "Observed checks passed; PR is a draft", done
    if snap["review"] == "REVIEW_REQUIRED":
        return "waiting-approval", "Observed checks passed; human approval is required", done
    if goal == "approval" and not approved:
        if snap.get("reviews_complete") is False:
            return "waiting-approval", "Confirm human approval when review history is available", False
        return "waiting-approval", "Await recorded human approval", done
    if snap["merge"] in ("BEHIND", "BLOCKED"):
        return "blocked", "Inspect the remaining GitHub merge requirements", done
    if goal == "merge":
        return "waiting-merge", "Wait for the PR to be merged", done
    return "goal-met", "Approval recorded" if goal == "approval" else "Observed checks passed", done


def differences(previous, current):
    if not previous:
        return ["Tracking started"]
    changes = []
    if previous["sha"] != current["sha"]:
        changes.append(f"New head {current['sha'][:12]} replaces {previous['sha'][:12]}; previous checks belong to the old head")
    for key in ("state", "review", "merge", "draft"):
        if current[key] is not None and previous[key] != current[key]:
            changes.append(f"{key}: {previous[key] or 'unset'} → {current[key] or 'unset'}")
    if current.get("reviews_complete") is not False and previous.get("head_review") != current.get("head_review"):
        changes.append("Review evidence for the observed head changed")
    if previous.get("checks_complete", True) != current.get("checks_complete", True):
        changes.append("Check history is complete" if current.get("checks_complete", True) else "Check history is incomplete")
    elif previous["checks"] != current["checks"]:
        changes.append("Check results changed")
    return changes


def unreadable_evidence(snapshot):
    return (snapshot.get("checks_unreadable", False) or snapshot.get("reviews_complete") is False
            or any(check.get("resolution") == "unreadable" for check in snapshot["checks"]))


def connect(path):
    db = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    return db


def ensure_schema(db):
    db.execute(SCHEMA)
    # An existing monitor and its snapshots survive upgrades. Serialize concurrent migrations.
    if "lease_epoch" not in {col["name"] for col in db.execute("PRAGMA table_info(follows)")}:
        db.execute("BEGIN IMMEDIATE")
        if "lease_epoch" not in {col["name"] for col in db.execute("PRAGMA table_info(follows)")}:
            db.execute("ALTER TABLE follows ADD COLUMN lease_epoch INTEGER NOT NULL DEFAULT 0")
        db.commit()


def select(db, ref):
    if ref is None:
        row = db.execute("SELECT * FROM follows ORDER BY selected DESC, url LIMIT 1").fetchone()
    elif ref.isdigit():
        rows = db.execute("SELECT * FROM follows WHERE number=?", (int(ref),)).fetchall()
        if len(rows) > 1:
            raise WorkflowError("more than one tracked PR has this number; use its URL")
        row = rows[0] if rows else None
    else:
        row = db.execute("SELECT * FROM follows WHERE lower(url)=lower(?)", (ref.rstrip("/"),)).fetchone()
    if row is None:
        raise WorkflowError("no matching followed PR; run orquesta follow <pr>")
    return row


def verified_action_jobs(snapshot):
    """Group corroborated job IDs by workflow run and job name on this PR."""
    groups = {}
    for run, name, job, state in snapshot.get("historical_action_jobs", []):
        groups.setdefault((run, name), {})[job] = state
    observed = {}
    for check in snapshot["checks"]:
        if check.get("attempt_evidence") not in ("history", "latest"):
            continue
        job = action_job(snapshot["url"], check.get("link"))
        if job:
            observed.setdefault((job[-2], check["name"]), {})[job[-1]] = check["state"]
    groups.update(observed)
    return groups


def reconcile_action_jobs(saved, current):
    if saved["sha"] != current["sha"]:
        return current
    retired = set(saved.get("retired_action_job_ids", [])) | set(current.get("retired_action_job_ids", []))
    partial = not current.get("checks_complete", True)
    if not retired and not partial:
        return current
    previous_jobs = verified_action_jobs(saved) if partial else {}
    result = dict(current)
    if retired:
        result["retired_action_job_ids"] = sorted(retired)
    if previous_jobs:
        # Keep earlier identities for comparison without presenting old checks as current.
        known = verified_action_jobs(current)
        history = [[run, name, job, state] for (run, name), jobs in previous_jobs.items() if (run, name) not in known
                   for job, state in jobs.items() if int(job) not in retired]
        if history:
            result["historical_action_jobs"] = sorted(history)
    checks = []
    for check in current["checks"]:
        if check.get("attempt_evidence") or check.get("attempt_unconfirmed"):
            job = action_job(current["url"], check.get("link"))
            if job and int(job[-1]) in retired:
                continue
            if job and check.get("attempt_evidence") == "rollup":
                known = previous_jobs.get((job[-2], check["name"]), {})
                if known and (job[-1] not in known or known[job[-1]] in ("SUCCESS", "NEUTRAL", "SKIPPED")):
                    # A different job for this same run/name, or a contradiction
                    # about a finished job, needs membership from the Actions API.
                    continue
        checks.append(check)
    result["checks"] = checks
    if len(checks) != len(current["checks"]) and not partial:
        result.update(checks_complete=False, checks_error="Actions returned a previously superseded job for this head")
    return result


class IdentityConflict(str):
    """Both endpoints are reachable, but they do not establish a transition."""


def rest_identity(snapshot, previous_time):
    """Independently corroborate a GraphQL PR identity when timestamps cannot order it."""
    parsed = urlsplit(snapshot["url"])
    owner, repo, _, number = parsed.path.strip("/").split("/")
    try:
        record = ejecutar_gh(["api", "--hostname", parsed.hostname, f"repos/{owner}/{repo}/pulls/{number}"], timeout=20)
        state = record["state"].upper()
        if (record["html_url"].rstrip("/").lower() != snapshot["url"].rstrip("/").lower()
                or type(record["number"]) is not int or record["number"] != snapshot["number"]
                or state not in ("OPEN", "CLOSED") or type(record["merged"]) is not bool):
            raise ValueError("incomplete REST PR identity")
        if record["merged"]:
            if state != "CLOSED":
                raise ValueError("inconsistent REST merge state")
            state = "MERGED"
        head = record["head"]["sha"]
        updated = datetime.fromisoformat(record["updated_at"].replace("Z", "+00:00"))
        if not isinstance(head, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", head) or updated.tzinfo is None:
            raise ValueError("incomplete REST PR identity")
        stamp = updated.timestamp()
        if (head != snapshot["sha"] or state != snapshot["state"]
                or stamp < max(previous_time or 0, snapshot.get("pr_updated_at", 0))):
            return None, IdentityConflict("GitHub REST did not corroborate the PR head and state")
        return stamp, None
    except (GhAusente, GhFalla, KeyError, TypeError, ValueError, AttributeError) as error:
        return None, f"Cannot corroborate the PR head and state through GitHub REST: {error}"


def identity_time(snapshot, compare_heads):
    times = [snapshot.get("pr_updated_at"), snapshot.get("identity_updated_at")]
    if compare_heads and snapshot.get("review_version"):
        # Review pagination verifies the SHA and PR updatedAt on every page. It
        # does not query the open/closed state, nor date the first poll's checks.
        times.append(snapshot["review_version"][0])
    return max((stamp for stamp in times if stamp is not None), default=None)


def current_observation(db, ref, allow_cached, goal=None, lease=None):
    """Return a GitHub observation and its current row inside a write transaction."""
    # GitHub does not supply an ordering token for reads. When overlapping
    # reads disagree, reread after the competing observation has committed.
    where = "number=?" if ref.isdigit() else "lower(url)=lower(?)"
    while True:
        rows = list(db.execute("SELECT url, observed, snapshot, goal FROM follows WHERE " + where, (ref.rstrip("/"),)))
        before = {r["url"]: (r["observed"], r["snapshot"]) for r in rows}
        approval = goal == "approval" if goal else any(r["goal"] == "approval" for r in rows)
        problem = None
        try:
            snap = observe(ref, confirm_approval=True) if approval else observe(ref)
            url = snap["url"]
        except ReviewHeadChanged as exc:
            snap, url, problem = None, exc.url, str(exc)
        except WorkflowError as exc:
            if not allow_cached:
                raise
            snap, url, problem = None, ref, str(exc)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM follows WHERE lower(url)=lower(?)", (url.rstrip("/"),)).fetchone()
        if not row:
            if problem:
                raise WorkflowError(problem)
            return snap, row, problem
        saved = json.loads(row["snapshot"])
        if problem:
            return saved, row, problem
        if before.get(row["url"]) != (row["observed"], row["snapshot"]) and snap != saved:
            db.rollback()
            continue
        if lease is not None and (row["lease_epoch"] != lease[0] or row["owner"] not in (None, lease[1]) or not row["monitor"]):
            return saved, row, "Monitor lease changed"
        changed = (saved["sha"], saved["state"]) != (snap["sha"], snap["state"])
        if saved["state"] == "MERGED" and changed:
            return saved, row, "GitHub returned a conflicting observation for an already merged PR"
        compare_heads = saved["sha"] != snap["sha"]
        old_time = identity_time(saved, compare_heads)
        new_time = identity_time(snap, compare_heads)
        if old_time is not None and new_time is not None and new_time < old_time and (changed or snap.get("identity_only")):
            return saved, row, "GitHub returned an older PR update"
        if changed and (old_time is None or new_time is None or old_time == new_time):
            # Do not hold the shared write lock during the independent request.
            # A changed row or lease invalidates this pair of reads.
            version = (row["observed"], row["snapshot"], row["lease_epoch"], row["owner"], row["monitor"])
            db.rollback()
            minimum = max((t for t in (old_time, new_time) if t is not None), default=None)
            stamp, conflict = rest_identity(snap, minimum)
            db.execute("BEGIN IMMEDIATE")
            row = select(db, url)
            if version != (row["observed"], row["snapshot"], row["lease_epoch"], row["owner"], row["monitor"]):
                db.rollback()
                continue
            if conflict:
                return saved, row, conflict
            snap = {**snap, "identity_updated_at": stamp}
        elif not changed and old_time is not None and (new_time is None or new_time < old_time):
            snap = {**snap, "identity_updated_at": old_time}
        checked = reconcile_action_jobs(saved, snap)
        removed = len(checked["checks"]) != len(snap["checks"])
        snap = reconcile_versions(saved, checked)
        if removed and not supersedes_finished(saved, snap):
            return saved, row, snap.get("checks_error") or "Current Actions job membership could not be confirmed"
        if snap.get("identity_only"):
            if not saved.get("identity_only"):
                previous_goal = row["goal"]
                history = {"sha": saved["sha"], "observed_at": row["observed"], "goal": previous_goal,
                           "decision": decision(saved, previous_goal, json.loads(row["required"]))[0]}
                snap = {**snap, "historical_result": history}
            elif saved.get("historical_result"):
                snap = {**snap, "historical_result": saved["historical_result"]}
        return snap, row, None


def actionable_check_results(snapshot):
    states = FAILED | PENDING
    if snapshot.get("checks_complete", True):
        states.update(("SUCCESS", "SKIPPED", "NEUTRAL"))
    return {(c["name"], c.get("workflow"), c.get("link"), c["state"]) for c in snapshot["checks"]
            if c["state"] in states and not c.get("resolution") and not c.get("attempt_unconfirmed")}


def check_stream(url, check):
    if check.get("status_context"):
        # A commit status context is the same stream even when each build links to a different URL.
        return ("status", check["name"])
    job = action_job(url, check.get("link"))
    if job:
        return ("job", job[-2], job[-1])  # Membership and retirement determine which attempts are current.
    try:
        issuer = urlsplit(check["link"]).netloc.lower()
    except ValueError:
        issuer = check["link"]
    return ("check", issuer, check.get("workflow", ""), check["name"])


def reconcile_check_times(saved, current):
    history = {}
    for check in saved.get("historical_check_times", []) + saved["checks"]:
        if check.get("uncertainty") or check.get("attempt_unconfirmed"):
            continue
        key = check_stream(current["url"], check)
        if "event_time" in check or (key[0] != "job" and (check["state"] in FAILED or check["state"] in PENDING)):
            history.setdefault(key, []).append(check)
    if not history:
        return current
    streams = [check_stream(current["url"], check) for check in current["checks"]]
    duplicate = {key for key, count in Counter(streams).items() if count > 1}
    checks = []
    matched = set()
    for check, key in zip(current["checks"], streams):
        candidates = history.get(key, [])
        if key[0] == "check" and (len(candidates) > 1 or key in duplicate):
            # Simultaneous checks with the same display name can be independent.
            candidates = [item for item in candidates if item["link"] == check["link"]]
        if candidates and not check.get("uncertainty") and not check.get("attempt_unconfirmed"):
            matched.update((key, item["link"]) for item in candidates)
            # Compare executions by start even if they share a dashboard URL.
            # With the same start, later lifecycle events order that execution.
            starts = key[0] == "check" and "started_at" in check and all("started_at" in c for c in candidates)
            first = "started_at" if starts else "event_time"
            old = max(candidates, key=lambda c: (c.get(first, float("-inf")), c.get("event_time", float("-inf")),
                                                  c["state"] in FAILED, c["state"] in PENDING))
            field = first if old.get(first) != check.get(first) else "event_time"
            prior, incoming = old.get(field), check.get(field)
            if prior is not None and incoming is not None and incoming < prior:
                check = old
            elif prior is not None and (incoming is None or incoming == prior):
                # A tie/undated success cannot defeat a known failure. A completed
                # check run can advance from running at the same recorded start time.
                same_run = key[0] != "status" and bool(check["link"]) and old["link"] == check["link"]
                if ((old["state"] in FAILED and check["state"] not in FAILED)
                        or (old["state"] in PENDING and check["state"] == "SUCCESS" and not (same_run and incoming == prior))):
                    check = old
                elif incoming is None:
                    check = {**check, "event_time": old["event_time"]}
        checks.append(check)
    result = {**current, "checks": checks}
    # A missing context has no current verdict. Status contexts on the same
    # commit keep their own event history; Actions retirements are independently
    # checked against the job API and must not be revived.
    partial = not current.get("checks_complete", True)
    omitted = [c for key, items in history.items() for c in items
               if (key, c["link"]) not in matched and (partial or key[0] != "job")]
    if omitted:
        result["historical_check_times"] = omitted
        if not partial and any(c["state"] in FAILED or c["state"] in PENDING for c in omitted):
            result.update(checks_complete=False, checks_error="The rollup omitted a previously unresolved check")
    return result


def reconcile_versions(saved, current):
    if saved["sha"] != current["sha"]:
        return current
    result = dict(reconcile_check_times(saved, current))
    # GitHub's PR and review timestamps belong to their own responses.
    # A slower replica may still supply independent, new check results.
    if current.get("pr_updated_at", 0) and current["pr_updated_at"] < saved.get("pr_updated_at", 0):
        for key in ("state", "draft", "merge", "review", "pr_updated_at"):
            result[key] = saved[key]
    if saved.get("review_version") and current.get("review_version", []) < saved["review_version"]:
        result["review_version"] = saved["review_version"]
        if "head_review" in current:
            result.pop("head_review")
            result.update(reviews_complete=False, reviews_error="Review history predates the last verified observation")
    return result


def supersedes_finished(saved, current):
    if saved["state"] == "MERGED":
        return False
    if current["sha"] != saved["sha"]:
        return True  # Check evidence belongs exclusively to its own head.
    if current["state"] != saved["state"]:
        return True  # The shared read path already validated the transition under the write lock.
    if current["state"] != "OPEN":
        return False
    # A complete review connection can confirm revocation as well as approval.
    blocking_reviews = {"CHANGES_REQUESTED", "REVIEW_REQUIRED"}
    review_changed = (current.get("reviews_complete") is True and current.get("head_review") != saved.get("head_review")
                      or current["review"] is not None and current["review"] != saved["review"]
                      and bool({saved["review"], current["review"]} & blocking_reviews))
    merge_changed = current["merge"] not in (None, "", "UNKNOWN") and current["merge"] != saved["merge"]
    return (review_changed or merge_changed or current["draft"] != saved["draft"]
            or bool(actionable_check_results(current) - actionable_check_results(saved)))


def worker(path, url, owner):
    process_owner = f"{os.getpid()}:{owner}"
    with closing(connect(path)) as db:
        if not db.execute("UPDATE follows SET owner=? WHERE url=? AND owner=?",
                          (process_owner, url, owner)).rowcount:
            return
    owner = process_owner
    while True:
        with closing(connect(path)) as db:
            row = select(db, url)
            if row["owner"] != owner or not row["monitor"]:
                return
            interval = row["interval"]
            epoch = row["lease_epoch"]
            snap, latest, problem = current_observation(db, url, allow_cached=True, lease=(epoch, owner))
            if not latest["monitor"] or latest["lease_epoch"] != epoch or latest["owner"] not in (None, owner):
                return
            saved = json.loads(latest["snapshot"])
            if latest["owner"] is None:
                # Under the write lock, reconcile the post-commit GitHub read
                # only within the lease generation that actually made that read.
                if problem or not supersedes_finished(saved, snap):
                    return
            if not problem:
                payload = json.dumps(snap)
                done = decision(snap, latest["goal"], json.loads(latest["required"]))[2]
                if payload != latest["snapshot"]:
                    db.execute("INSERT INTO transitions(url,observation) VALUES(?,?)", (url, payload))
                    db.execute("""DELETE FROM transitions WHERE url=? AND id NOT IN
                                (SELECT id FROM transitions WHERE url=? ORDER BY id DESC LIMIT 30)""", (url, url))
                db.execute("UPDATE follows SET snapshot=?, observed=?,owner=? WHERE url=?",
                           (payload, time.time(), None if done else owner, url))
                if done:
                    db.commit()
                    return
            # A failed worker retries, but a foreground session with a working
            # GitHub credential can immediately take over its lease.
            if (problem and not isinstance(problem, IdentityConflict)) or unreadable_evidence(snap):
                interval = max(interval, 30)
                expires = 0
            else:
                expires = time.time() + interval + 45
            db.execute("UPDATE follows SET owner=?, expires=? WHERE url=?", (owner, expires, url))
            db.commit()
        time.sleep(interval)


def start_worker(path, url, owner):
    options = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
               if os.name == "nt" else {"start_new_session": True})
    subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), str(path), url, owner],
                     cwd=str(path.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, **options)


def run(command, args):
    path = git_path(repo_root(), "--git-common-dir") / "orquesta" / "follow.sqlite3"
    if command == "resume" and not path.is_file():
        raise WorkflowError("no followed PRs in this repository")
    path.parent.mkdir(parents=True, exist_ok=True)
    owner = None
    problem = None
    with closing(connect(path)) as db:
        ensure_schema(db)
        db.execute("""CREATE TABLE IF NOT EXISTS transitions(
                   id INTEGER PRIMARY KEY, url TEXT NOT NULL, observation TEXT NOT NULL)""")
        ref = args.pr if command == "follow" else select(db, args.pr)["url"]
        snap, row, problem = current_observation(db, ref, allow_cached=command == "resume",
                                                 goal=args.until if command == "follow" else None)
        url = snap["url"]
        seen = row["seen"] if row else None
        current_owner, expires = (row["owner"], row["expires"]) if row else (None, 0)
        epoch = row["lease_epoch"] if row else 0
        if command == "follow" and not problem:
            goal, required, interval = args.until, sorted(set(args.require)), args.interval
            monitor = not args.once
            if row and interval != row["interval"]:
                current_owner = None
        else:
            goal, required, interval = row["goal"], json.loads(row["required"]), row["interval"]
            monitor = row["monitor"] and not (command == "resume" and args.stop)
        if current_owner and ":" in current_owner:
            pid, _, _token = current_owner.partition(":")
            if pid.isdigit() and not pid_alive(int(pid)):
                current_owner = None
        now = time.time()
        state, action, done = decision(snap, goal, required)
        watching = monitor and (not done or problem is not None)
        if watching and not problem and (not current_owner or (expires <= now and not unreadable_evidence(snap))):
            owner = current_owner = uuid.uuid4().hex
            epoch += 1
            expires = now + interval + 45
        if not watching:
            current_owner, expires = None, 0
        payload = json.dumps(snap)
        observed = row["observed"] if problem else now
        history = [json.loads(e[0]) for e in db.execute(
            "SELECT observation FROM transitions WHERE url=? ORDER BY id", (url,))]
        if not problem:
            db.execute("DELETE FROM transitions WHERE url=?", (url,))
        result = {"fresh": problem is None, "observed_at": observed, "goal": goal, "required": required,
                  "monitoring": bool(watching and current_owner and expires > now), "decision": state, "next": action,
                  "history": history,
                  "changes": differences(json.loads(seen) if seen else None, snap), **snap}
        if problem:
            result["error"] = problem
        db.execute("""INSERT OR REPLACE INTO follows
                    (url,number,goal,required,snapshot,seen,observed,selected,monitor,interval,owner,expires,lease_epoch)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (url, snap["number"], goal, json.dumps(required), payload, seen if problem else payload, observed,
                    now, int(monitor), interval, current_owner, expires, epoch))
        db.commit()
    if owner:
        try:
            start_worker(path, url, owner)
        except OSError as exc:
            with closing(connect(path)) as db:
                db.execute("UPDATE follows SET owner=NULL,expires=0 WHERE url=? AND owner=?", (url, owner))
            raise WorkflowError(f"saved PR; cannot start monitor: {exc}") from exc
    return result


def main(command, argv):
    args = parse(command, argv)
    try:
        result = run(command, args)
    except (OSError, sqlite3.Error, WorkflowError) as exc:
        print(f"orquesta {command}: {exc}", file=sys.stderr)
        return 3
    if args.json:
        print(json.dumps(result, ensure_ascii=True))
    else:
        print(f"{result['url']} @ {result['sha'][:12]}")
        if not result["fresh"]:
            stamp = datetime.fromtimestamp(result["observed_at"], timezone.utc).isoformat(timespec="seconds")
            print(f"Last observed {stamp}. GitHub refresh failed: {result['error']}")
        if result.get("historical_result"):
            prior = result["historical_result"]
            stamp = datetime.fromtimestamp(prior["observed_at"], timezone.utc).isoformat(timespec="seconds")
            print(f"Previous observation at {stamp}: {prior['sha'][:12]} · {prior['goal']} · {prior['decision']}")
        for snapshot in result["history"]:
            _, message, _ = decision(snapshot, result["goal"], result["required"])
            print(f"Observed {snapshot['sha'][:12]} · {message}")
        for change in result["changes"]:
            print(change)
        print(result["next"])
        if result.get("identity_only"):
            print(f"PR details unavailable: {result['checks_error']}")
        else:
            if not result.get("checks_complete", True):
                print(f"Check history incomplete: {result['checks_error']}")
            if result.get("reviews_complete") is False:
                print(f"Review history incomplete: {result['reviews_error']}")
        for check in result["checks"]:
            label = (check["workflow"] + " / ") if check["workflow"] else ""
            print(f"  {label}{check['name']} · {check['state']} {check['link']}".rstrip())
    return 0 if result["fresh"] else 3


if __name__ == "__main__":
    worker(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
