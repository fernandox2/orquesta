import json
import math
import os
import sqlite3
import statistics
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

import orquesta_policy as policy
from orquesta_policy import RISKS, WorkflowError
from orquesta_registro import directorio_de_datos, resolve_data_dir

UNKNOWN = {"input": None, "cached": None, "output": None, "cache_write": None}
ATTEMPT_COLUMNS = {
    "requested_model": "TEXT", "observed_model": "TEXT", "observed_effort": "TEXT", "rounds": "INTEGER",
    "native_turns": "INTEGER", "review": "TEXT", "blocking": "INTEGER",
}
REVIEW_MODES = ("compact", "full", "full-fallback")
FINAL_STATES = ("accepted", "answered", "failed", "unverified", "abandoned")
DB_NAME = "workflows.sqlite3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, provider TEXT NOT NULL, repo TEXT NOT NULL,
    session TEXT, kind TEXT NOT NULL, route TEXT, variant TEXT NOT NULL,
    root TEXT NOT NULL, started REAL NOT NULL, ended REAL, status TEXT NOT NULL,
    checks INTEGER NOT NULL DEFAULT 0, first_pass INTEGER,
    fingerprint TEXT, transcript TEXT, cursor INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tasks_repo ON tasks (provider, repo, started);
CREATE UNIQUE INDEX IF NOT EXISTS tasks_active_session
    ON tasks (provider, session) WHERE status = 'open' AND session IS NOT NULL;
CREATE TABLE IF NOT EXISTS task_verifications (
    task TEXT PRIMARY KEY REFERENCES tasks(id), head TEXT NOT NULL, generations TEXT NOT NULL, risk TEXT
);
CREATE TABLE IF NOT EXISTS attempts (
    id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id), role TEXT NOT NULL,
    started REAL NOT NULL, duration REAL, status TEXT NOT NULL,
    session TEXT, model TEXT, effort TEXT, usage TEXT,
    api_usd REAL, billed_usd REAL,
    requested_model TEXT, observed_model TEXT, observed_effort TEXT, rounds INTEGER, native_turns INTEGER,
    review TEXT, blocking INTEGER
);
CREATE INDEX IF NOT EXISTS attempts_task ON attempts (task);
CREATE UNIQUE INDEX IF NOT EXISTS attempts_session
    ON attempts (task, session, role) WHERE session IS NOT NULL AND role != 'session';
CREATE TABLE IF NOT EXISTS leases (
    id TEXT PRIMARY KEY, account TEXT NOT NULL, slots INTEGER NOT NULL, expires REAL NOT NULL,
    worktree TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS lease_worktree ON leases (worktree) WHERE worktree IS NOT NULL;
-- Older builds sharing this database insert into leases by position, so it cannot gain columns.
CREATE TABLE IF NOT EXISTS lease_tasks (
    lease TEXT PRIMARY KEY REFERENCES leases(id) ON DELETE CASCADE, task TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quota_samples (
    provider TEXT NOT NULL, account TEXT NOT NULL, window TEXT NOT NULL,
    observed REAL NOT NULL, resets REAL NOT NULL, used REAL NOT NULL,
    PRIMARY KEY (provider, account, window, observed, resets)
);
CREATE TABLE IF NOT EXISTS blocked_reviews (
    task TEXT NOT NULL REFERENCES tasks(id), observed REAL NOT NULL, state TEXT NOT NULL,
    languages TEXT NOT NULL, causes TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS blocked_reviews_time ON blocked_reviews (observed);
CREATE TABLE IF NOT EXISTS review_blocks (
    task TEXT NOT NULL REFERENCES tasks(id), repo TEXT NOT NULL, root TEXT NOT NULL,
    blocked REAL NOT NULL, cleared REAL, PRIMARY KEY (task, repo, root)
);
CREATE TABLE IF NOT EXISTS checkout_claims (
    repo TEXT NOT NULL, root TEXT NOT NULL, provider TEXT NOT NULL, session TEXT NOT NULL,
    claimed REAL NOT NULL, PRIMARY KEY (repo, root)
);
CREATE TABLE IF NOT EXISTS qualifications (
    provider TEXT NOT NULL, kind TEXT NOT NULL, policy_version INTEGER NOT NULL,
    measured REAL NOT NULL, pairs INTEGER NOT NULL, PRIMARY KEY (provider, kind, policy_version)
);
"""


@contextmanager
def connect():
    path = Path(directorio_de_datos()) / DB_NAME
    fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(str(path), timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        for table, columns in (("attempts", ATTEMPT_COLUMNS), ("task_verifications", {"risk": "TEXT"})):
            if columns.keys() - {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                    for name, sql_type in columns.items():
                        if name not in existing:
                            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
        yield db


def repository_key(root, git_common):
    # All linked worktrees of one checkout share calibration observations.
    return os.path.normcase(str(git_common if git_common else root))


def repositories():
    path = Path(resolve_data_dir()) / DB_NAME
    if not path.is_file():
        return []
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=15)) as db:
        keys = [row[0] for row in db.execute("SELECT DISTINCT repo FROM tasks ORDER BY repo")]
    return [os.path.dirname(key) if os.path.basename(key) == ".git" else key for key in keys]


def start_task(provider, repo, root, kind, variant="workflow", session=None, transcript=None, cursor=0):
    task = str(uuid.uuid4())
    with connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        if session:
            db.execute(
                "UPDATE tasks SET status='abandoned', ended=? WHERE provider=? AND session=? AND status='open'",
                (time.time(), provider, session),
            )
        db.execute(
            """INSERT INTO tasks (id, provider, repo, session, kind, variant, root, started, status, transcript, cursor)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)""",
            (task, provider, repo, session, kind, variant, str(root), time.time(), transcript, cursor),
        )
    return task


def active_task(provider, session):
    with connect() as db:
        row = db.execute("""SELECT tasks.*, proof.head AS checked_head, proof.generations AS checked_generations,
                                   proof.risk AS checked_risk
                            FROM tasks LEFT JOIN task_verifications AS proof ON proof.task=tasks.id
                            WHERE provider=? AND session=? AND status='open'""",
                         (provider, session)).fetchone()
    return dict(row) if row else None


def latest_routed_root(provider, session):
    if not (Path(resolve_data_dir()) / DB_NAME).is_file():
        return None
    with connect() as db:
        row = db.execute("""SELECT root FROM tasks WHERE provider=? AND session=? AND route IS NOT NULL
                            ORDER BY started DESC, rowid DESC""",
                         (provider, session)).fetchone()
    return row["root"] if row else None


def isolation_reason(provider, session, repo, root, claim=False):
    current = active_task(provider, session) if session else None
    if current and "critical" in (current["kind"], json.loads(current["route"] or "{}").get("kind")):
        return "the current task is critical"
    with connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        holder = db.execute("SELECT provider, session FROM checkout_claims WHERE repo=? AND root=?",
                            (repo, str(root))).fetchone()
        if holder and tuple(holder) != (provider, session):
            now = time.time()
            active = db.execute(
                """SELECT 1 FROM tasks WHERE repo=? AND provider=? AND session=?
                   AND ((status IN ('open', 'stopping') AND started>=?) OR ended>=?)""",
                (repo, *holder, now - 12 * 3600, now - 30 * 60),
            ).fetchone()
            if active or policy.git(root, "status", "--porcelain", "--untracked-files=no"):
                return "another session is editing this main checkout"
        if claim and session:
            db.execute("INSERT OR REPLACE INTO checkout_claims VALUES (?, ?, ?, ?, ?)",
                       (repo, str(root), provider, session, time.time()))
    return None


def get_task(task, provider, repo=None):
    with connect() as db:
        row = db.execute("SELECT * FROM tasks WHERE id=? AND provider=?", (task, provider)).fetchone()
    if row is None or (repo is not None and row["repo"] != repo):
        raise WorkflowError("Unknown task for this plugin and repository")
    record = dict(row)
    record["route"] = json.loads(record["route"]) if record["route"] else None
    return record


def decide_task(task, provider, repo, root, kind, route):
    with connect() as db, db:
        row = db.execute(
            """UPDATE tasks SET kind=?, root=?, route=?
               WHERE id=? AND provider=? AND repo=? AND status IN ('open', 'stopping')""",
            (kind, str(root), json.dumps(route), task, provider, repo),
        )
        if row.rowcount != 1:
            raise WorkflowError("Cannot assign a route to an inactive task")


def start_attempt(task, role, model=None, effort=None):
    identifier = str(uuid.uuid4())
    with connect() as db, db:
        db.execute(
            """INSERT INTO attempts (id, task, role, model, requested_model, effort, started, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'open')""",
            (identifier, task, role, model, model, effort, time.time()),
        )
    return identifier


def discard_unlaunched_attempt(identifier):
    with connect() as db, db:
        db.execute("DELETE FROM attempts WHERE id=? AND status='open' AND session IS NULL", (identifier,))


def end_attempt(identifier, result, seconds, status):
    with connect() as db, db:
        db.execute(
            """UPDATE attempts SET session=?, model=coalesce(?, model), usage=?, duration=?,
                   api_usd=?, billed_usd=?, status=?, observed_model=?, observed_effort=?, rounds=?, native_turns=?
               WHERE id=? AND status='open'""",
            (result.get("session"), result.get("model"), json.dumps(result.get("usage", UNKNOWN)),
             seconds, result.get("api_usd"), result.get("billed_usd"), status,
             result.get("observed_model"), result.get("observed_effort"), result.get("rounds"),
             result.get("native_turns"), identifier),
        )


def label_review(attempts, outcome):
    with connect() as db, db:
        db.executemany("UPDATE attempts SET review=? WHERE id=?", ((outcome, attempt) for attempt in attempts))


def record_review_outcome(attempt, blocking):
    with connect() as db, db:
        db.execute("UPDATE attempts SET blocking=? WHERE id=?", (blocking, attempt))


def editor_sessions(task):
    with connect() as db:
        return {row["session"] for row in db.execute(
            """SELECT session FROM tasks WHERE id=?
               UNION SELECT session FROM attempts WHERE task=? AND role IN ('implement', 'retry')""",
            (task, task),
        ) if row["session"]}


def record_blocked_review(task, report):
    suffixes = {Path(p).suffix.lower() for p in report["paths"]}
    languages = []
    if ".py" in suffixes:
        languages.append("python")
    if suffixes & {".ts", ".tsx", ".mts", ".cts"}:
        languages.append("typescript")
    causes = set()
    for check in report["checks"]:
        if check["status"] == "pass":
            continue
        detail = check.get("detail") or ""
        if check["id"] in ("check-coverage", "performance-coverage", "snapshot", "change", "git-diff"):
            causes.add(check["id"])
        elif detail.endswith(" is missing"):
            causes.add("missing-tool")
        elif detail == "check timed out":
            causes.add("timeout")
        else:
            causes.add("check-" + check["status"])
    with connect() as db, db:
        db.execute("INSERT INTO blocked_reviews (task,observed,state,languages,causes) VALUES(?,?,?,?,?)",
                   (task, time.time(), report["status"], ",".join(languages) or "other", ",".join(sorted(causes))))


def record_findings(task, repo, root):
    with connect() as db, db:
        db.execute(
            """INSERT INTO review_blocks (task, repo, root, blocked, cleared) VALUES (?, ?, ?, ?, NULL)
               ON CONFLICT (task, repo, root) DO UPDATE SET blocked=excluded.blocked, cleared=NULL""",
            (task, repo, str(root), time.time()),
        )


def has_findings(task):
    with connect() as db:
        return db.execute("SELECT 1 FROM review_blocks WHERE task=?", (task,)).fetchone() is not None


def has_open_findings(repo, root):
    if not (Path(resolve_data_dir()) / DB_NAME).is_file():
        return False
    with connect() as db:
        return db.execute(
            "SELECT 1 FROM review_blocks WHERE repo=? AND root=? AND cleared IS NULL", (repo, str(root)),
        ).fetchone() is not None


def clear_findings(repo, root):
    with connect() as db, db:
        db.execute("UPDATE review_blocks SET cleared=? WHERE repo=? AND root=? AND cleared IS NULL",
                   (time.time(), repo, str(root)))


def blocked_review_totals(provider, since):
    with connect() as db:
        rows = db.execute("""SELECT b.state,b.languages,b.causes,count(*) AS calls
                          FROM blocked_reviews b JOIN tasks t ON b.task=t.id
                          WHERE t.provider=? AND b.observed>=?
                          GROUP BY b.state,b.languages,b.causes ORDER BY b.state,b.languages,b.causes""", (provider, since))
        groups = [{"state": row["state"], "languages": row["languages"].split(","),
                   "causes": row["causes"].split(","), "calls": row["calls"]} for row in rows]
    return {"calls": sum(row["calls"] for row in groups), "groups": groups}


def stale_part(row, proof):
    """Validate the checked revision and all required gate generations while holding the writer."""
    root = Path(row["root"])
    base = proof["base"]
    try:
        route = json.loads(row["route"] or "{}")
        if route and route.get("base") != base:
            return "base"
        if policy.git_text(root, "rev-parse", "HEAD") != proof.get("head"):
            return "HEAD"
        data = policy.read_policy(root, base)
        current = policy.snapshot(root, base, data)
        if current["fingerprint"] != proof["fingerprint"]:
            return "change"
        risk =policy.risk_for(current["paths"], data, row["kind"] if row["kind"] in RISKS else "mechanical")
        checks = policy.selected(data.get("checks", []), current["paths"], risk)
        benchmarks = policy.selected(data.get("benchmarks", []), current["paths"], risk)
        extra = policy.extra_gate_keys(benchmarks, row["id"] if risk != "mechanical" else None, proof["fingerprint"])
        required = {check["id"] for check in checks} | set(extra.values())
        saved = proof.get("check_generations")
        valid = (proof.get("risk") in RISKS and RISKS.index(proof["risk"]) >= RISKS.index(risk)
                 and isinstance(saved, dict) and required.issubset(saved)
                 and not policy.invalidated_checks(root, saved))
        return None if valid else "required gates"
    except (OSError, TypeError, ValueError, WorkflowError):
        return "change"


def publish_verification(task, provider, result, count_check, finish_as=None, on_pass=None):
    with connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT id, kind, root, route, session FROM tasks
                            WHERE id=? AND provider=? AND status IN ('open', 'stopping')""",
                         (task, provider)).fetchone()
        if row is None:
            raise WorkflowError("Cannot record verification for an inactive task")
        part = stale_part(row, result) if result["status"] == "pass" else None
        if part:
            stale = {"id": "snapshot", "status": "pending",
                     "detail": f"A verification input changed before publication: {part}."}
            result = {**result, "status": "pending", "checks": [*result["checks"], stale]}
            result.pop("review", None)
        passed = result["status"] == "pass"
        if passed and on_pass is not None:
            on_pass()
        if count_check:
            db.execute("UPDATE tasks SET checks=checks+1, first_pass=coalesce(first_pass, ?), fingerprint=? WHERE id=?",
                       (int(passed), result["fingerprint"] if passed else None, task))
            if passed and row["session"]:
                db.execute("INSERT OR REPLACE INTO task_verifications(task, head, generations, risk) VALUES (?, ?, ?, ?)",
                           (task, result["head"], json.dumps(result["check_generations"], sort_keys=True), result["risk"]))
            else:
                db.execute("DELETE FROM task_verifications WHERE task=?", (task,))
        if finish_as:
            db.execute("UPDATE tasks SET status=?, ended=? WHERE id=?",
                       (finish_as if passed else "unverified", time.time(), task))
    return result


def record_check(task, provider, result, finish=False, on_pass=None):
    return publish_verification(task, provider, result, count_check=True,
                                finish_as="accepted" if finish else None, on_pass=on_pass)


def finish_task(task, provider, status, verification=None, on_pass=None):
    if status not in FINAL_STATES:
        raise ValueError(status)
    if status == "accepted":
        if verification is None:
            raise WorkflowError("An accepted task requires a current verification report")
        return record_check(task, provider, verification, finish=True, on_pass=on_pass)
    with connect() as db, db:
        db.execute("UPDATE tasks SET status=?, ended=? WHERE id=? AND provider=? AND status='open'",
                   (status, time.time(), task, provider))


def busy(db, task):
    return db.execute("""SELECT 1 FROM lease_tasks JOIN leases ON leases.id=lease_tasks.lease
                         WHERE lease_tasks.task=? AND leases.expires>?""", (task, time.time())).fetchone() is not None


def confirmed(db, row, status):
    if status != "accepted":
        return status
    latest = db.execute("SELECT kind, root, route, checks FROM tasks WHERE id=? AND status IN ('open', 'stopping')",
                        (row["id"],)).fetchone()
    base = json.loads(row["route"] or "{}").get("base")
    try:
        generations = json.loads(row["checked_generations"])
    except (TypeError, ValueError):
        generations = None
    proof = {"base": base, "fingerprint": row["fingerprint"], "head": row["checked_head"],
             "risk": row["checked_risk"], "check_generations": generations}
    if (not latest or not base or latest["checks"] != row["checks"] or latest["kind"] != row["kind"]
            or latest["root"] != row["root"] or json.loads(latest["route"] or "{}").get("base") != base
            or stale_part(row, proof)):
        return "unverified"
    return status


def finish_session(row, status, event, result):
    now = time.time()
    with connect() as db, db:
        # While the hook waits for the writer, the worktree, the saved verification and the leases can change.
        db.execute("BEGIN IMMEDIATE")
        if busy(db, row["id"]):
            status, ended = "stopping", None
        else:
            status, ended = confirmed(db, row, status), now
        updated = db.execute("UPDATE tasks SET status=?, ended=? WHERE id=? AND status='open'",
                             (status, ended, row["id"]))
        if updated.rowcount == 1:
            db.execute(
                """INSERT INTO attempts (id, task, role, started, duration, status, session, model, usage,
                                         observed_model, observed_effort, rounds)
                   VALUES (?, ?, 'session', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(uuid.uuid4()), row["id"], row["started"], round(now - row["started"], 3), event,
                 row["session"], result.get("model"), json.dumps(result.get("usage", UNKNOWN)),
                 result.get("model"), result.get("observed_effort"), result.get("rounds")),
            )


def stopped_tasks(provider, task=None):
    if not (Path(resolve_data_dir()) / DB_NAME).is_file():
        return []
    with connect() as db:
        rows = db.execute(
            """SELECT tasks.*, proof.head AS checked_head, proof.generations AS checked_generations,
                      proof.risk AS checked_risk, attempts.status AS event
               FROM tasks JOIN attempts ON attempts.task=tasks.id AND attempts.role='session'
               LEFT JOIN task_verifications AS proof ON proof.task=tasks.id
               WHERE tasks.provider=? AND tasks.status='stopping' AND (? IS NULL OR tasks.id=?)""",
            (provider, task, task),
        ).fetchall()
        return [dict(row) for row in rows if not busy(db, row["id"])]


def finish_stopped(row, status):
    with connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not busy(db, row["id"]):
            db.execute("UPDATE tasks SET status=?, ended=? WHERE id=? AND status='stopping'",
                       (confirmed(db, row, status), time.time(), row["id"]))


def active_slots(account):
    if not (Path(resolve_data_dir()) / DB_NAME).is_file():
        return 0
    with connect() as db:
        return db.execute("SELECT coalesce(sum(slots), 0) FROM leases WHERE account=? AND expires>?",
                          (account, time.time())).fetchone()[0]


def capacity_error(db, account, capacity, used):
    prefix = "No capacity left for this account"
    if capacity <= 0:
        return WorkflowError(f"{prefix}. A quota window reached 95%, so launches are paused. Wait for a quota reset")
    rows = db.execute(
        """SELECT tasks.id, tasks.root, leases.worktree, leases.expires FROM leases
           LEFT JOIN lease_tasks ON lease_tasks.lease=leases.id
           LEFT JOIN tasks ON tasks.id=lease_tasks.task
           WHERE leases.account=? AND leases.slots>0 ORDER BY leases.expires""",
        (account,),
    ).fetchall()
    holders = []
    for task, root, worktree, expires in rows:
        who = (f"task {task} in {root}" if task else f"a run in {worktree}" if worktree
               else "another Orquesta process")
        holders.append(f"{who} (until {time.strftime('%H:%M', time.localtime(expires))} at the latest)")
    return WorkflowError(f"{prefix} ({used} of {capacity} slots in use): {'; '.join(holders)}. "
                         "Wait for a task to finish or for a quota reset")


@contextmanager
def reserve(account, capacity, requested, ttl, worktree=None, allow_serial=False, task=None):
    identifier = str(uuid.uuid4())
    with connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        if task and db.execute("SELECT 1 FROM tasks WHERE id=? AND status IN ('open', 'stopping')",
                               (task,)).fetchone() is None:
            raise WorkflowError("The task has ended")
        now = time.time()
        db.execute("DELETE FROM leases WHERE expires<=?", (now,))
        used = db.execute("SELECT coalesce(sum(slots), 0) FROM leases WHERE account=?",
                          (account,)).fetchone()[0]
        available = capacity - used
        slots = min(available, requested) if allow_serial else requested
        if requested and not 1 <= slots <= available:
            raise capacity_error(db, account, capacity, used)
        try:
            db.execute("INSERT INTO leases VALUES (?, ?, ?, ?, ?)",
                       (identifier, account, slots, now + ttl, str(worktree) if worktree else None))
        except sqlite3.IntegrityError as error:
            raise WorkflowError("Another Orquesta run is using this worktree") from error
        if task:
            db.execute("INSERT INTO lease_tasks VALUES (?, ?)", (identifier, task))
    try:
        yield slots
    finally:
        with connect() as db, db:
            db.execute("DELETE FROM leases WHERE id=?", (identifier,))


def record_quota(provider, account, windows):
    if not windows:
        return
    with connect() as db, db:
        db.executemany("INSERT OR IGNORE INTO quota_samples VALUES (?, ?, ?, ?, ?, ?)", (
            (provider, account, window["window"], window["observed_at"], window["resets_at"], window["used"])
            for window in windows
        ))


def quota_deltas(provider, since):
    if not (Path(resolve_data_dir()) / DB_NAME).is_file():
        return []
    with connect() as db:
        rows = db.execute(
            """SELECT account, window, resets, count(*) AS n, max(used)-min(used) AS points
               FROM quota_samples WHERE provider=? AND observed>=?
               GROUP BY account, window, resets HAVING count(*)>1 ORDER BY resets, window""",
            (provider, since),
        ).fetchall()
    return [dict(row) for row in rows]


def qualified(provider, kind):
    if not (Path(resolve_data_dir()) / DB_NAME).is_file():
        return False
    with connect() as db:
        return db.execute(
            "SELECT 1 FROM qualifications WHERE provider=? AND kind=? AND policy_version=1 AND measured>=?",
            (provider, kind, time.time() - 90 * 86400),
        ).fetchone() is not None


def qualify(provider, kind, pairs):
    with connect() as db, db:
        db.execute("INSERT OR REPLACE INTO qualifications VALUES (?, ?, 1, ?, ?)",
                   (provider, kind, time.time(), pairs))


def task_rows(provider, since=0, repo=None):
    if not (Path(resolve_data_dir()) / DB_NAME).is_file():
        return []
    with connect() as db:
        where = "provider=? AND started>=?"
        args = [provider, since]
        if repo is not None:
            where += " AND repo=?"
            args.append(repo)
        attempts = {}
        for row in db.execute(f"""
            SELECT id, task, role, duration, status, session, model, effort, usage, api_usd, billed_usd,
                   requested_model, observed_model, observed_effort, rounds, native_turns, review, blocking
            FROM attempts WHERE task IN (SELECT id FROM tasks WHERE {where}) ORDER BY started
        """, args):
            attempt = dict(row)
            attempt["usage"] = json.loads(attempt["usage"]) if attempt["usage"] else UNKNOWN
            attempts.setdefault(row["task"], []).append(attempt)
        rows = []
        for row in db.execute(f"""
            SELECT id, kind, route, variant, started, ended, status, checks, first_pass
            FROM tasks WHERE {where} ORDER BY started
        """, args):
            task = dict(row)
            task["route"] = json.loads(task["route"]) if task["route"] else None
            task["attempts"] = attempts.get(row["id"], [])
            rows.append(task)
        return rows


def accounted(usage):
    return all(type(usage.get(key)) is int and usage[key] >= 0 for key in UNKNOWN)


def total_tokens(task):
    attempts = task["attempts"]
    if attempts and all(accounted(attempt["usage"]) for attempt in attempts):
        return sum(sum(attempt["usage"][key] for key in UNKNOWN) for attempt in attempts)
    return None


def elapsed(task):
    return round(task["ended"] - task["started"], 3) if task["ended"] is not None else None


def p95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1] if values else None


def review_totals(rows):
    groups = {mode: {"attempts": 0, "tokens": 0, "reasons": {}} for mode in REVIEW_MODES}
    for task in rows:
        for attempt in task["attempts"]:
            mode, _, reason = (attempt.get("review") or "").partition(":")
            if mode == "delta" and mode not in groups:
                groups[mode] = {"attempts": 0, "tokens": 0, "reasons": {}}
            if mode not in groups:
                continue
            group = groups[mode]
            group["attempts"] += 1
            if group["tokens"] is not None:
                group["tokens"] = (group["tokens"] + sum(attempt["usage"][key] for key in UNKNOWN)
                                   if accounted(attempt["usage"]) else None)
            if reason and attempt["role"] == "review":
                group["reasons"][reason] = group["reasons"].get(reason, 0) + 1
    return groups


def totals(rows):
    completed = [task for task in rows if task["ended"] is not None]
    accepted = [task for task in completed if task["status"] == "accepted"]
    changes = [task for task in completed if task["kind"] not in ("query", "unclassified")]
    times = [elapsed(task) for task in accepted]
    known = [total_tokens(task) for task in changes]
    attempts = [attempt for task in completed for attempt in task["attempts"]]
    sums = {
        key: round(sum(attempt[key] for attempt in attempts if attempt[key] is not None), 6)
        if any(attempt[key] is not None for attempt in attempts) else None
        for key in ("api_usd", "billed_usd")
    }
    return {
        "tasks": len(rows), "completed": len(completed), "change_tasks": len(changes), "accepted": len(accepted),
        "answered": sum(task["status"] == "answered" for task in completed),
        "abandoned": sum(task["status"] == "abandoned" for task in completed),
        "failed": sum(task["status"] == "failed" for task in completed),
        "unverified": sum(task["status"] == "unverified" for task in completed),
        "open": len(rows) - len(completed),
        "attempts": len(attempts), "complete_token_tasks": sum(tokens is not None for tokens in known),
        "tokens_per_accepted": round(sum(known) / len(accepted), 1)
        if accepted and all(tokens is not None for tokens in known) else None,
        "tokens_known": sum(tokens for tokens in known if tokens is not None),
        "elapsed_p50_seconds": statistics.median(times) if times else None, "elapsed_p95_seconds": p95(times),
        "agent_seconds": round(sum(attempt["duration"] or 0 for attempt in attempts), 3),
        "first_pass": sum(task["status"] == "accepted" and task["first_pass"] == 1 for task in changes),
        "cost_samples": {key: sum(attempt[key] is not None for attempt in attempts) for key in sums},
        **sums,
    }
