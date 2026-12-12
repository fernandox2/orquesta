import json
from datetime import datetime
import math
import re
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
    if resultado.returncode and not (argumentos[:2] == ["pr", "checks"] and isinstance(contenido, list)
                                     and resultado.returncode in (1, 8)):
        raise GhFalla(resultado.stderr.strip() or f"gh exited with code {resultado.returncode}")
    return contenido


def head_del_pr(pr):
    contenido = ejecutar_gh(["pr", "view", pr, "--json", "headRefOid"])
    head = contenido.get("headRefOid") if isinstance(contenido, dict) else None
    if not isinstance(head, str):
        raise GhFalla("unexpected output from gh pr view")
    return head


def checks_del_pr(pr):
    try:
        contenido = ejecutar_gh(["pr", "checks", pr, "--json", "name,state,bucket,link"])
    except GhFalla as error:
        head_del_pr(pr)
        if "no checks reported" in str(error).lower():
            return []
        raise
    if not isinstance(contenido, list) or not all(isinstance(check, dict) for check in contenido):
        raise GhFalla("unexpected output from gh pr checks")
    return contenido


def rollup_check(item):
    if not isinstance(item, dict):
        raise GhFalla("unexpected check in PR rollup")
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


def snapshot_checks(pr):
    value = ejecutar_gh(["pr", "view", pr, "--json", "headRefOid,statusCheckRollup,url"])
    if (not isinstance(value, dict) or not isinstance(value.get("headRefOid"), str)
            or "statusCheckRollup" not in value or not isinstance(value.get("statusCheckRollup"), (type(None), list))
            or not isinstance(value.get("url"), str)):
        raise GhFalla("unexpected output from gh pr view")
    head, url = value["headRefOid"], value["url"]
    raw = value["statusCheckRollup"] or []
    return head, url, [rollup_check(item) for item in complete_rollup(raw, head, url)]


def current_job_ids(host, repo, run, head):
    pages = ejecutar_gh(["api", "--hostname", host, "--paginate", "--slurp",
                         f"repos/{repo}/actions/runs/{run}/jobs?filter=latest&per_page=100"])
    try:
        jobs = [job for page in pages for job in page["jobs"]]
        if not pages or len(jobs) != pages[0]["total_count"]:
            raise ValueError
        by_name = {}
        for job in jobs:
            check_id = re.fullmatch(r".*/check-runs/([0-9]+)", job["check_run_url"])
            if not check_id or job["run_id"] != run or job["head_sha"] != head:
                raise ValueError
            by_name.setdefault(job["name"], set()).add(int(check_id[1]))
        return by_name
    except (KeyError, TypeError, ValueError, IndexError):
        raise GhFalla("incomplete list of current jobs for the PR head") from None


def latest_check_attempts(raw, url=None, head=None):
    groups = {}
    for index, item in enumerate(raw):
        run = (item.get("checkSuite") or {}).get("workflowRun") or {}
        workflow = run.get("workflow") or {}
        if workflow.get("name"):
            item = {**item, "workflowName": workflow["name"]}
        if item.get("context"):
            key = ("status", item["context"])
        elif url and run.get("databaseId") and item.get("databaseId") and item.get("name"):
            key = ("rerun", run["databaseId"], item["name"])
        else:
            key = ("individual", index)
        groups.setdefault(key, []).append(item)
    current, jobs = [], {}
    for key, items in groups.items():
        if (len(items) > 1 and key[0] == "rerun" and
                any((item["checkSuite"]["workflowRun"].get("runAttempt") or 0) > 1 for item in items)):
            # Distinct jobs may have identical display names. Only GitHub's
            # list of current check IDs establishes which attempts it replaced.
            parsed = urlsplit(url)
            repo = "/".join(parsed.path.split("/")[1:3])
            run, name = key[1:]
            if run not in jobs:
                jobs[run] = current_job_ids(parsed.hostname, repo, run, head)
            active = jobs[run].get(name, set())
            available = {item["databaseId"] for item in items}
            if active - available:
                raise GhFalla("check runs changed while reading the PR head")
            if active:
                items = [item for item in items if item["databaseId"] in active]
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
    labels = [(item.get("name"), item.get("workflowName")) for item in raw
              if item.get("name") and ("__typename" in item or "startedAt" in item or item.get("workflowName"))]
    # The short gh view omits workflow IDs and events. Resolve duplicate job
    # names against the same immutable head before discarding a superseded run.
    paginated = len(raw) >= 100
    if paginated or len(labels) != len(set(labels)):
        parsed = urlsplit(url)
        project = re.fullmatch(r"/([\w.-]+)/([\w.-]+)/pull/\d+/?", parsed.path)
        if not parsed.hostname or not project:
            raise GhFalla("cannot resolve the repository of the PR")
        query = """query($owner:String!, $repo:String!, $oid:GitObjectID!, $endCursor:String) {
          repository(owner:$owner,name:$repo) { object(oid:$oid) { ... on Commit {
            statusCheckRollup { contexts(first:100,after:$endCursor) { pageInfo {hasNextPage endCursor}
              nodes { ... on CheckRun {databaseId name status conclusion detailsUrl startedAt
                checkSuite {workflowRun {databaseId runAttempt event workflow {id name}}}}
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
        if (paginated and len(raw) < 100) or any(not isinstance(item, dict) for item in raw):
            raise GhFalla("incomplete check rollup for the PR head")
    return latest_check_attempts(raw, url, head)


def evaluar(opciones):
    if opciones["sha"] or opciones.get("diagnose"):
        head, pr_url, checks = snapshot_checks(opciones["pr"])
        if opciones["sha"] and not head.startswith(opciones["sha"]):
            return None, f"PR head is {head[:9]}, waiting for {opciones['sha'][:9]}"
        opciones["snapshot"] = head, pr_url
    else:
        checks = checks_del_pr(opciones["pr"])
    if not checks:
        return None, "PR has no checks yet"
    failures = [c for c in checks if c.get("bucket") in BUCKETS_FALLIDOS]
    if failures and opciones.get("diagnose"):
        return checks, None
    pendientes = [c for c in checks if c.get("bucket") not in ("pass", "skipping", *BUCKETS_FALLIDOS)]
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
    try:
        link = urlsplit(check.get("link") or "")
        pr = urlsplit(pr_url)
    except ValueError:
        return
    project = re.fullmatch(r"/([\w.-]+)/([\w.-]+)/pull/\d+/?", pr.path)
    job = re.fullmatch(r"/([\w.-]+)/([\w.-]+)/actions/runs/(\d+)/job/(\d+)/?", link.path)
    if (not project or not job or not pr.hostname or link.scheme != "https" or link.netloc != pr.netloc
            or project.groups() != job.groups()[:2]):
        return
    owner, repository, run, job_id = job.groups()
    try:
        details = ejecutar_gh(["api", "--hostname", pr.hostname, f"repos/{owner}/{repository}/actions/jobs/{job_id}"], timeout=12)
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
            location = link._replace(query="", fragment=f"step:{number}:1").geturl() if type(number) is int else check["link"]
            print(f"  {name} · {location}")
    for line in log_evidence(f"{pr.hostname}/{owner}/{repository}", run, job_id):
        print(f"  {line}")


def informar(checks, snapshot=None):
    fallidos = [c for c in checks if c.get("bucket") in BUCKETS_FALLIDOS]
    if not fallidos:
        print(f"Green: {len(checks)} checks")
        return 0
    print(f"{len(fallidos)} of {len(checks)} checks failed:")
    if snapshot:
        print(f"PR head: {snapshot[0]}")
    for index, check in enumerate(fallidos):
        print(f"- {check.get('name')}: {check.get('link') or 'no link'}")
        if snapshot and index < 3:
            diagnose(check, *snapshot)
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
