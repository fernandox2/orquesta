import os
import re
import subprocess
import time
from datetime import datetime
from functools import lru_cache
from itertools import islice
from pathlib import Path

from orquesta_platform import exec_child, native_path, which
from orquesta_policy import WorkflowError
from orquesta_registro import config_value
from orquesta_usage import account_key, events, json_object, lines_from_end, object_or_empty, process_output, token, valid_window

NAME = "codex"
PIN_KEY = "orquesta.codexModel"
REVIEW_VARIANTS = ("full",)
# Defaults for an installation where the CLI has yet to populate its catalog.
INITIAL_MODELS = {
    "astra": "gpt-6.2-astra", "sol": "gpt-6.2-sol", "luna": "gpt-6-luna", "terra": "gpt-6.1-terra",
}


def home():
    return Path(native_path(os.environ.get("CODEX_HOME") or str(Path.home() / ".codex"))).resolve()


def valid_model(model):
    return bool(re.fullmatch(r"(?:gpt-[a-zA-Z0-9][a-zA-Z0-9_.-]*|o[134](?:-[a-zA-Z0-9_.-]+)?)", model))


@lru_cache(maxsize=1)
def catalog():
    path = home() / "models_cache.json"
    data = {}
    fresh = False
    try:
        data = json_object(path.read_bytes())
        fresh = time.time() - path.stat().st_mtime <= 300
    except OSError:
        pass
    if not fresh:
        executable = which("codex")
        if executable:
            try:
                result = subprocess.run([executable, "debug", "models"], capture_output=True, check=True,
                                        stdin=subprocess.DEVNULL, timeout=8)
                data = json_object(result.stdout) or data
            except (OSError, subprocess.SubprocessError):
                pass
    cached = data.get("models")
    return [item for item in cached if isinstance(item, dict) and item.get("visibility") == "list"
            and isinstance(item.get("slug"), str) and valid_model(item["slug"])] if isinstance(cached, list) else []


def model_for(root, kind, role, visual=False):
    tier = (
        "astra" if role in ("director", "review") else
        ("terra" if visual else "luna") if role == "explore" or kind == "query" else "sol"
    )
    configured = config_value("orquesta.codexModels", root)
    if configured:
        available = configured.split()
        if not all(valid_model(model) for model in available):
            raise WorkflowError("orquesta.codexModels must list enabled Codex models")
    else:
        available = [item["slug"] for item in catalog()] or list(INITIAL_MODELS.values())
    versions = []
    for model in available:
        match = re.fullmatch(rf"gpt-(\d+(?:\.\d+)*)-{tier}", model)
        if match:
            versions.append((tuple(map(int, match[1].split("."))), model))
    if not versions:
        raise WorkflowError(f"Enable a Codex {tier} model for {role} or use a model pin")
    return max(versions)[1]


def effort(kind, role):
    if role in ("director", "review"):
        return "high"
    if role == "explore" or kind in ("query", "mechanical"):
        return "low"
    return "high" if kind == "critical" else "medium"


def supported_effort(model, requested):
    for entry in catalog():
        if model != entry["slug"]:
            continue
        options = entry.get("supported_reasoning_levels")
        known = [item.get("effort") for item in options if isinstance(item, dict)] if isinstance(options, list) else []
        if known and requested not in known:
            default = entry.get("default_reasoning_level")
            if default in ("minimal", "low", "medium", "high", "xhigh"):
                return default
        break
    return requested


def start_director(root, prompt):
    executable = which("codex")
    if not executable:
        raise WorkflowError("Codex CLI is not installed")
    model = model_for(root, "logic", "director")
    level = supported_effort(model, effort("logic", "director"))
    command = [executable, "--model", model, "-c", f'model_reasoning_effort="{level}"']
    return exec_child(command + (["--", prompt] if prompt else []), cwd=root)


def account():
    return account_key(NAME, home())


def account_labels():
    return {account(): "default"}


def recent_sessions(root):
    try:
        years = sorted((root / "sessions").iterdir(), reverse=True)
        for year in years:
            if not year.is_dir():
                continue
            for month in sorted(year.iterdir(), reverse=True):
                if not month.is_dir():
                    continue
                for day in sorted(month.iterdir(), reverse=True):
                    if day.is_dir():
                        yield from sorted(day.glob("rollout-*.jsonl"), reverse=True)
    except OSError:
        return


def quota():
    now = time.time()
    latest = []
    candidates = []
    for path in islice(recent_sessions(home()), 8):
        try:
            if now - path.stat().st_mtime <= 900:
                candidates.append(path)
        except OSError:
            continue
    for path in candidates:
        try:
            for line in lines_from_end(path):
                if b'"token_count"' not in line:
                    continue
                event = json_object(line)
                payload = object_or_empty(event.get("payload"))
                raw = payload.get("rate_limits")
                if payload.get("type") != "token_count" or not isinstance(raw, dict):
                    continue
                # Per-model and per-feature windows may appear in the same session.
                if raw.get("limit_id") not in (None, "codex"):
                    continue
                try:
                    observed = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).timestamp()
                except (AttributeError, KeyError, ValueError):
                    break
                windows = []
                for key in ("primary", "secondary"):
                    value = raw.get(key)
                    if value is None:
                        continue
                    value = object_or_empty(value)
                    interval = value.get("window_minutes")
                    if not token(interval) or interval == 0:
                        continue
                    name = {300: "5h", 10080: "7d"}.get(interval, f"{interval}m")
                    windows.append(valid_window(name, value.get("used_percent"), value.get("resets_at"), observed, now))
                candidates_newer = not latest or observed > latest[0]
                if candidates_newer:
                    latest = (observed, [window for window in windows if window is not None])
                break
        except OSError:
            continue
    return latest[1] if latest else []


def codex_usage(value):
    raw = object_or_empty(value)
    input_ = raw.get("input_tokens")
    cached = raw.get("cached_input_tokens")
    output = raw.get("output_tokens")
    if all(token(value) for value in (input_, cached, output)) and cached <= input_:
        return {"input": input_ - cached, "cached": cached, "cache_write": 0, "output": output}
    return {}


def event_usage(event):
    payload = object_or_empty(event.get("payload"))
    if payload.get("type") == "token_count":
        return codex_usage(object_or_empty(payload.get("info")).get("total_token_usage"))
    return {}


def session_usage(path, cursor, started):
    if not path:
        return {}
    before = None
    if cursor:
        try:
            for line in lines_from_end(path, end=cursor):
                if b'"token_count"' in line:
                    before = event_usage(json_object(line))
                    if before:
                        break
        except OSError:
            return {}
    latest = {}
    model = effort_level = None
    rounds = 0
    for event in events(path, cursor):
        payload = object_or_empty(event.get("payload"))
        if payload.get("type") == "function_call" and str(payload.get("name", "")).endswith("spawn_agent"):
            # Managed invocations report separately. A root rollout cannot account for an unmanaged child.
            return {}
        if event.get("type") == "turn_context":
            model = payload.get("model") or model
            effort_level = payload.get("effort") or effort_level
            rounds += 1
        latest = event_usage(event) or latest
    if latest and before:
        latest = {key: latest[key] - before[key] for key in latest}
        if not all(token(value) for value in latest.values()):
            latest = {}
    return {"usage": latest, "model": model, "observed_effort": effort_level, "rounds": rounds or None}


def run(root, role, assignment, instructions, brief, timeout):
    executable = which("codex")
    if not executable:
        raise WorkflowError("Codex CLI is not installed")
    readonly = role in ("query", "explore", "review")
    model = assignment["model"]
    requested = supported_effort(model, assignment["effort"]) if assignment["effort"] else None
    mode = "read-only" if readonly else "workspace-write"
    argv = [executable, "--ask-for-approval", "never", "exec", "--json", "--color", "never",
            "--sandbox", mode, "-c", 'model_provider="openai"', "-c", "features.apps=false",
            "-c", "features.plugins=false", "-c", "mcp_servers={}"]
    if requested:
        argv.extend(["-c", f'model_reasoning_effort="{requested}"', "-c", "skills.include_instructions=false",
                     "-c", "skills.bundled.enabled=false", "-c", "features.memories=false"])
    if model:
        argv.extend(["--model", model])
    argv.append("-")
    code, output, errors = process_output(argv, root, instructions + "\n\n" + brief, timeout,
                                           {**os.environ, "ORQUESTA_MANAGED": "1"})
    session = None
    usage = {}
    answer = ""
    error = ""
    completed = False
    for line in output.splitlines():
        event = json_object(line)
        event_type = event.get("type")
        if event_type == "thread.started":
            session = event.get("thread_id")
        elif event_type == "turn.completed":
            completed = True
            usage = codex_usage(event.get("usage"))
        elif event_type == "item.completed":
            item = object_or_empty(event.get("item"))
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                answer = item["text"]
        elif event_type in ("error", "turn.failed"):
            error = event.get("message") or object_or_empty(event.get("error")).get("message") or error
    message = str(error or (errors if code else "")).strip()[-700:]
    rollout = next((path for path in islice(recent_sessions(home()), 64)
                    if session and path.stem.endswith("-" + session)), None) if isinstance(session, str) else None
    observed = session_usage(rollout, 0, 0)
    return {"code": code or (0 if completed else 1), "session": session, "usage": usage or observed.get("usage", {}),
            "model": observed.get("model") or model, "observed_model": observed.get("model"),
            "observed_effort": observed.get("observed_effort"), "rounds": None,
            "native_turns": observed.get("rounds") or (1 if completed else None), "text": answer, "error": message}
