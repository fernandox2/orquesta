import json
from datetime import datetime
import math
import re
from collections import Counter
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from orquesta_platform import which

USO = """usage: orquesta wait-ci <pr> [--sha <sha>] [--require <check>] [--diagnose] [--interval <s>] [--max-minutes <m>]

exit codes:
  0   the checks pass
  1   a check fails
  2   timed out while waiting
  3   gh cannot read the PR or its checks
  64  invalid arguments"""
SALIDA_USO = 64
SALIDA_GH = 3
FALLAS_SEGUIDAS = 3
BUCKETS_FALLIDOS = ("fail", "cancel")


def leer_argumentos(argumentos):
    if not argumentos or argumentos[0].startswith("-"):
        return None
    opciones = {"pr": argumentos[0], "sha": None, "intervalo": 30.0, "max_min": 60.0, "required": [], "diagnose": False}
    resto = argumentos[1:]
    conversores = {"--sha": str, "--interval": float, "--max-minutes": float}
    claves = {"--sha": "sha", "--interval": "intervalo", "--max-minutes": "max_min"}
    while resto:
        if resto[0] == "--diagnose" and not opciones["diagnose"]:
            opciones["diagnose"] = True
            resto = resto[1:]
            continue
        if len(resto) >= 2 and resto[0] == "--require" and resto[1].strip():
            opciones["required"].append(resto[1])
            resto = resto[2:]
            continue
        if len(resto) < 2 or resto[0] not in conversores:
            return None
        try:
            opciones[claves[resto[0]]] = conversores[resto[0]](resto[1])
        except ValueError:
            return None
        resto = resto[2:]
    if not math.isfinite(opciones["intervalo"]) or not opciones["intervalo"] >= 0 or not opciones["max_min"] >= 0:
        return None
    return opciones


class GhAusente(Exception):
    pass


class GhFalla(Exception):
    pass


class JobsUnavailable(GhFalla):
    """The Actions endpoint could not be read. A conflicting response is a separate error."""


def ejecutar_gh(argumentos, timeout=30):
    gh = which("gh")
    if not gh:
        raise GhAusente("gh is not installed or not on PATH")
    try:
        resultado = subprocess.run(
            [gh, *argumentos], capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except OSError as error:
        raise GhAusente(f"cannot run gh: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise GhFalla("gh request timed out") from error
    try:
        contenido = json.loads(resultado.stdout)
    except ValueError:
        detalle = resultado.stderr.strip() or resultado.stdout.strip()
        raise GhFalla(detalle or f"gh exited with code {resultado.returncode}") from None
    if resultado.returncode:
        raise GhFalla(resultado.stderr.strip() or f"gh exited with code {resultado.returncode}")
    return contenido


def rollup_check(item):
    if not isinstance(item, dict):
        raise GhFalla("unexpected check in PR rollup")
    if "uncertainty" in item:
        return {"name": item["name"], "bucket": item["resolution"], "link": item["detailsUrl"], "detail": item["uncertainty"]}
    state = item.get("conclusion") or item.get("state") or item.get("status")
    if state == "SUCCESS":
        bucket = "pass"
    elif state in ("SKIPPED", "NEUTRAL"):
        bucket = "skipping"
    elif state in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"):
        bucket = "fail"
    else:
        bucket = "pending"
    return {"name": item.get("name") or item.get("context"), "bucket": bucket,
            "link": item.get("detailsUrl") or item.get("targetUrl")}


def snapshot_checks(pr, expected_head=None):
    try:
        value = ejecutar_gh(["pr", "view", pr, "--json", "headRefOid,statusCheckRollup,url"])
    except GhFalla as error:
        if not expected_head:
            raise
        # A token can read the PR head even when it cannot read the old checks.
        value = ejecutar_gh(["pr", "view", pr, "--json", "headRefOid,url"])
        head = value.get("headRefOid") if isinstance(value, dict) else None
        if isinstance(head, str) and head and not head.startswith(expected_head):
            return head, value.get("url"), []
        raise error
    if not isinstance(value, dict) or not isinstance(value.get("headRefOid"), str) or not value["headRefOid"]:
        raise GhFalla("unexpected head from gh pr view")
    head, url = value["headRefOid"], value.get("url")
    if expected_head and not head.startswith(expected_head):
        return head, url, []
    if not isinstance(url, str) or "statusCheckRollup" not in value or not isinstance(value["statusCheckRollup"], (type(None), list)):
        raise GhFalla("unexpected output from gh pr view")
    raw = value["statusCheckRollup"] or []
    return head, url, [rollup_check(item) for item in complete_rollup(raw, head, url)]


def action_job(pr_url, link_url):
    try:
        link = urlsplit(link_url or "")
        pr = urlsplit(pr_url)
    except ValueError:
        return
    project = re.fullmatch(r"/([\w.-]+)/([\w.-]+)/pull/\d+/?", pr.path)
    job = re.fullmatch(r"/([\w.-]+)/([\w.-]+)/actions/runs/(\d+)/job/(\d+)/?", link.path)
    if (not project or not job or not pr.hostname or link.scheme != "https" or link.netloc != pr.netloc
            or project.groups() != job.groups()[:2]):
        return
    return pr.hostname, *job.groups()


def jobs_for_run(host, repo, run, head, scope):
    try:
        pages = ejecutar_gh(["api", "--hostname", host, "--paginate", "--slurp",
                             f"repos/{repo}/actions/runs/{run}/jobs?filter={scope}&per_page=100"])
    except (GhAusente, GhFalla) as error:
        raise JobsUnavailable(str(error)) from error
    try:
        if not isinstance(pages, list) or not pages or any(not isinstance(page["jobs"], list) for page in pages):
            raise ValueError
        jobs = [job for page in pages for job in page["jobs"]]
        if any(type(page["total_count"]) is not int or page["total_count"] != len(jobs) for page in pages):
            raise ValueError
        members = {}
        for job in jobs:
            if (type(job["id"]) is not int or job["id"] < 1 or job["run_id"] != run or job["head_sha"] != head
                    or not isinstance(job["name"], str) or not job["name"]):
                raise ValueError
            attempt = job.get("run_attempt")
            if attempt is not None and (type(attempt) is not int or attempt < 1):
                raise ValueError
            members[job["name"], job["id"]] = attempt
        if len({job_id for _, job_id in members}) != len(jobs):
            raise ValueError
        return members
    except (KeyError, TypeError, ValueError, IndexError):
        raise GhFalla("incomplete list of current jobs for the PR head") from None


def retired_jobs_confirmed(active, observed, history):
    if (not (observed.keys() | active.keys()) <= history.keys()
            or any(attempt is not None and history[key] is not None and attempt != history[key]
                   for key, attempt in active.items())):
        return False
    if active.keys() == history.keys():
        return True
    if not all(history.values()):
        return False
    newest = max(history.values())
    earliest_active = {}
    for key in active:
        name = key[0]
        earliest_active[name] = min(earliest_active.get(name, newest), history[key])
    # GitHub may keep an older successful job in a partial rerun. A newer attempt
    # of that same name cannot be retired using the attempt of an unrelated job.
    return all(key in active or attempt < earliest_active.get(key[0], newest) for key, attempt in history.items())


def jobs_by_name(jobs):
    groups = {}
    for key, value in jobs.items():
        groups.setdefault(key[0], {})[key] = value
    return groups


def actions_attempts(items, job_ids, url, head, run):
    parsed = urlsplit(url)
    repo = "/".join(parsed.path.split("/")[1:3])
    observed = {(item["name"], job_ids[item["detailsUrl"]]): item for item in items}
    reason = "Actions has not published the current jobs for this head"
    resolution = "unconfirmed"
    active = None
    history = None
    unavailable = False
    names = Counter(item["name"] for item in items)
    try:
        active = jobs_for_run(parsed.hostname, repo, run, head, "latest")
        if active.keys() & observed.keys():
            # The rollup and latest list can agree while both omit a rerun.
            # Only the full history can confirm membership, even without run_attempt.
            history = jobs_for_run(parsed.hostname, repo, run, head, "all")
            if active.keys() <= observed.keys() and len(observed) == len(items) and retired_jobs_confirmed(active, observed, history):
                current = [{**item, "attempt_evidence": "history"} for key, item in observed.items() if key in active]
                # An older execution of the same job cannot become a new failure for this SHA.
                if active.keys() != history.keys():
                    earliest = {name: min(history[key] for key in group) for name, group in jobs_by_name(active).items()}
                    retired = [job_id for (name, job_id), attempt in history.items() if attempt < earliest.get(name, 0)]
                    if retired:
                        current[0]["retired_job_ids"] = sorted(retired)
                return current
        if active:
            reason = "The PR rollup and Actions disagree about the current attempt"
    except GhFalla as error:
        reason = str(error)
        resolution = "unreadable"
        unavailable = isinstance(error, JobsUnavailable)
    # A sibling with missing history prevents green. Per-name evidence can still
    # establish a failure or a current pending job on this head.
    unresolved = []
    active_names = jobs_by_name(active or {})
    observed_names = jobs_by_name(observed)
    historical_names = jobs_by_name(history or {})
    for item in items:
        bucket = rollup_check(item)["bucket"]
        if bucket not in ("fail", "pending"):
            continue
        name = item["name"]
        key = name, job_ids[item["detailsUrl"]]
        if names[name] != len(observed_names[name]):
            confirmed = False
        elif active is None:
            confirmed = bucket == "fail" and unavailable and names[name] == 1
        elif key not in active:
            confirmed = False
        elif history is None:
            confirmed = bucket == "fail" and names[name] == 1 and len(active_names[name]) == 1
        else:
            confirmed = retired_jobs_confirmed(active_names[name], observed_names[name], historical_names.get(name, {}))
        if confirmed:
            source = "rollup" if active is None else "latest"
            if history is not None:
                source = "history"
            unresolved.append({**item, "attempt_evidence": source})
        elif bucket == "pending":
            # Wait for this job, but do not use it as proof of a rerun.
            unresolved.append({**item, "attempt_unconfirmed": True})
    marker = {"name": f"Actions run {run}", "status": "PENDING" if resolution == "unconfirmed" else "UNKNOWN",
              "uncertainty": reason, "resolution": resolution,
              "detailsUrl": f"https://{parsed.netloc}/{repo}/actions/runs/{run}"}
    return [*unresolved, marker]


def latest_check_attempts(raw, url=None, head=None):
    groups, job_ids = {}, {}
    for index, item in enumerate(raw):
        run = (item.get("checkSuite") or {}).get("workflowRun") or {}
        workflow = run.get("workflow") or {}
        if workflow.get("name"):
            item = {**item, "workflowName": workflow["name"]}
        job = action_job(url, item.get("detailsUrl")) if url else None
        if item.get("context"):
            key = ("status", item["context"])
        elif job and item.get("name"):
            job_ids[item["detailsUrl"]] = int(job[4])
            key = ("actions", int(job[3]))
        else:
            key = ("individual", index)
        groups.setdefault(key, []).append(item)
    current = []
    for key, items in groups.items():
        if key[0] == "actions":
            items = actions_attempts(items, job_ids, url, head, key[1])
        elif len(items) > 1 and key[0] == "status":
            dates = []
            for item in items:
                try:
                    stamp = datetime.fromisoformat((item.get("createdAt") or item.get("startedAt")).replace("Z", "+00:00"))
                    dates.append(stamp if stamp.tzinfo and stamp.year > 1 else None)
                except (AttributeError, TypeError, ValueError):
                    dates.append(None)
            latest = max((date for date in dates if date is not None), default=None)
            items = [item for item, date in zip(items, dates) if date is None or date == latest]
        current.extend(items)
    return current


def complete_rollup(raw, head, url):
    # gh pr view requests only the first 100 contexts. Fetch later pages on the immutable commit.
    if any(not isinstance(item, dict) for item in raw):
        raise GhFalla("unexpected check in PR rollup")
    if len(raw) >= 100:
        parsed = urlsplit(url)
        project = re.fullmatch(r"/([\w.-]+)/([\w.-]+)/pull/\d+/?", parsed.path)
        if not parsed.hostname or not project:
            raise GhFalla("cannot resolve the repository of the PR")
        query = """query($owner:String!, $repo:String!, $oid:GitObjectID!, $endCursor:String) {
          repository(owner:$owner,name:$repo) { object(oid:$oid) { ... on Commit {
            statusCheckRollup { contexts(first:100,after:$endCursor) { pageInfo {hasNextPage endCursor}
              nodes { ... on CheckRun {name status conclusion detailsUrl startedAt
                checkSuite {workflowRun {workflow {name}}}}
                ... on StatusContext {context state targetUrl createdAt} }
            } }
          } } }
        }"""
        pages = ejecutar_gh(["api", "graphql", "--hostname", parsed.hostname, "--paginate", "--slurp", "-f",
                             "query=" + query, "-f", "owner=" + project[1], "-f", "repo=" + project[2], "-f", "oid=" + head])
        try:
            raw = [check for page in pages for check in
                   page["data"]["repository"]["object"]["statusCheckRollup"]["contexts"]["nodes"]]
        except (TypeError, KeyError):
            raise GhFalla("incomplete check rollup for the PR head") from None
        if len(raw) < 100 or any(not isinstance(item, dict) for item in raw):
            raise GhFalla("incomplete check rollup for the PR head")
    return latest_check_attempts(raw, url, head)


def evaluar(opciones):
    head, pr_url, checks = snapshot_checks(opciones["pr"], opciones["sha"])
    if opciones["sha"] and not head.startswith(opciones["sha"]):
        return None, f"PR head is {head[:9]}, waiting for {opciones['sha'][:9]}"
    opciones["snapshot"] = head, pr_url
    if not checks:
        return None, "PR has no checks yet"
    failures = [c for c in checks if c.get("bucket") in BUCKETS_FALLIDOS]
    unreadable = [c for c in checks if c.get("bucket") == "unreadable"]
    if failures and (opciones.get("diagnose") or unreadable):
        return checks, None
    if unreadable:
        raise GhFalla("; ".join(f"{c['name']}: {c['detail']}" for c in unreadable))
    pendientes = [c for c in checks if c.get("bucket") not in ("pass", "skipping", "unconfirmed", *BUCKETS_FALLIDOS)]
    if pendientes:
        announced = opciones.setdefault("announced_failures", set())
        for check in failures:
            key = (check.get("name"), check.get("link"))
            if key not in announced:
                print(f"Failed while other checks run: {key[0]} · {key[1] or 'no link'}", file=sys.stderr, flush=True)
                announced.add(key)
        return None, f"{len(pendientes)} of {len(checks)} checks pending"
    if failures:
        return checks, None
    uncertain = [c for c in checks if c.get("bucket") == "unconfirmed"]
    if uncertain:
        return None, "; ".join(f"{c['name']}: {c['detail']}" for c in uncertain)
    incomplete = [name for name in opciones.get("required", []) if not any(check.get("name") == name for check in checks)
                  or any(check.get("bucket") != "pass" for check in checks if check.get("name") == name)]
    if incomplete:
        return None, "required checks without success: " + ", ".join(incomplete)
    if all(check.get("bucket") not in ("pass", *BUCKETS_FALLIDOS) for check in checks):
        return None, "no checks ran successfully"
    return checks, None


LOG_EVIDENCE = re.compile(
    r"(?:FAILED\s+[\w./\\:-]+\.py(?:::[\w.-]+)*|(?:FAIL|ERROR): test\w* \([\w.]+\)"
    r"|(?:FAIL|Error:)\s+[\w./\\:-]+\.(?:test|spec)\.[cm]?[jt]sx?"
    r"|(?<![\w./\\:-])[\w./\\:-]+\.[cm]?tsx?(?:\(\d+,\d+\)|:\d+(?::\d+)?)[ :-]+(?:error )?TS\d+"
    r"|(?:Assertion|Type|Import|ModuleNotFound)Error\b)"
)


def log_evidence(repo, run, job):
    # Restrict output to test identifiers, compiler diagnostics and exception types.
    gh = which("gh")
    if not gh:
        return []
    with tempfile.TemporaryFile() as log:
        try:
            result = subprocess.run([gh, "run", "view", run, "--repo", repo, "--job", job, "--log-failed"],
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.DEVNULL, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode:
            return []
        log.seek(max(0, log.tell() - 256 * 1024))
        content = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", log.read().decode("utf-8", "replace"))
        return list(dict.fromkeys(match.group()[:240] for match in LOG_EVIDENCE.finditer(content)))[:3]


def diagnose(check, head, pr_url):
    job = action_job(pr_url, check.get("link"))
    if not job:
        return
    host, owner, repository, run, job_id = job
    try:
        details = ejecutar_gh(["api", "--hostname", host, f"repos/{owner}/{repository}/actions/jobs/{job_id}"], timeout=12)
    except (GhFalla, GhAusente):
        return
    if not isinstance(details, dict) or details.get("head_sha") != head or str(details.get("run_id")) != run:
        return
    if not isinstance(details.get("steps"), list):
        return
    for step in details["steps"]:
        if isinstance(step, dict) and step.get("conclusion") in ("failure", "timed_out", "cancelled"):
            number = step.get("number")
            name = " ".join(str(step.get("name") or "unknown step").split())[:180]
            location = urlsplit(check["link"])._replace(query="", fragment=f"step:{number}:1").geturl() if type(number) is int else check["link"]
            print(f"  {name} · {location}")
    for line in log_evidence(f"{host}/{owner}/{repository}", run, job_id):
        print(f"  {line}")


def informar(checks, snapshot=None):
    fallidos = [c for c in checks if c.get("bucket") in BUCKETS_FALLIDOS]
    if not fallidos:
        print(f"Green: {len(checks)} checks")
        return 0
    confirmed = [check for check in checks if check.get("bucket") not in ("unconfirmed", "unreadable")]
    print(f"{len(fallidos)} of {len(confirmed)} checks failed:")
    if snapshot:
        print(f"PR head: {snapshot[0]}")
    for index, check in enumerate(fallidos):
        print(f"- {check.get('name')}: {check.get('link') or 'no link'}")
        if snapshot and index < 3:
            diagnose(check, *snapshot)
    for check in checks:
        if check.get("bucket") in ("unconfirmed", "unreadable"):
            print(f"{check['name']}: {check['detail']}", file=sys.stderr)
    return 1


def main(argumentos):
    if argumentos in (["--help"], ["-h"]):
        print(USO)
        return 0
    opciones = leer_argumentos(argumentos)
    if opciones is None:
        print(f"orquesta wait-ci: invalid arguments\n{USO}", file=sys.stderr)
        return SALIDA_USO
    limite = time.monotonic() + opciones["max_min"] * 60
    fallas = 0
    while True:
        try:
            checks, motivo = evaluar(opciones)
            fallas = 0
        except GhAusente as error:
            print(f"orquesta wait-ci: {error}", file=sys.stderr)
            return SALIDA_GH
        except GhFalla as error:
            fallas += 1
            if fallas >= FALLAS_SEGUIDAS:
                print(f"orquesta wait-ci: gh cannot read the PR or its checks: {error}", file=sys.stderr)
                return SALIDA_GH
            checks, motivo = None, f"gh failed: {error}"
        if checks is not None:
            return informar(checks, opciones.get("snapshot") if opciones["diagnose"] else None)
        remaining = limite - time.monotonic()
        if remaining <= 0:
            print(f"orquesta wait-ci: timed out after {opciones['max_min']:g} min: {motivo}", file=sys.stderr)
            return 2
        time.sleep(min(opciones["intervalo"], remaining))
