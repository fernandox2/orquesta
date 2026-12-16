import ast
import json
import os
import re
import tempfile
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

import orquesta_policy as policy
from orquesta_cuenta import cuenta_actual, etiqueta_de, leer_cuota, ventanas_de_claude
from orquesta_platform import which
from orquesta_policy import WorkflowError, number
from orquesta_registro import config_value
from orquesta_transcripciones import cuentas_claude, marca_de_tiempo, project_directory
from orquesta_usage import (
    account_key, events, json_object, object_or_empty, process_output, tail_lines, token, valid_window,
)

NAME = "claude"
PIN_KEY = "orquesta.claudeModel"
REVIEW_VARIANTS = ("full", "compact", "focused")
DEFAULT_COMPACT_WINDOW = 400000
USAGE_KEYS = {
    "input": "input_tokens",
    "cached": "cache_read_input_tokens",
    "cache_write": "cache_creation_input_tokens",
    "output": "output_tokens",
}


def valid_model(model):
    return bool(re.fullmatch(r"(?:haiku|sonnet|opus|fable|claude-[A-Za-z0-9._-]+)(?:\[1m\])?", model))


def model_for(root, kind, role, visual=False):
    preferred = (
        "opus" if role in ("director", "review") else
        "haiku" if role == "explore" or kind == "query" else "sonnet"
    )
    configured = config_value("orquesta.claudeModels", root)
    if not configured:
        return preferred
    enabled = configured.split()
    if not all(valid_model(model) for model in enabled):
        raise WorkflowError("orquesta.claudeModels must list enabled Claude models")
    if preferred in enabled:
        return preferred
    versions = [model for model in enabled if model.startswith(f"claude-{preferred}-")]
    if not versions:
        raise WorkflowError(f"orquesta.claudeModels must enable a {preferred} model for {role}")
    return max(versions, key=lambda model: (
        tuple(int(part) for part in re.findall(r"\d+", model.partition("[")[0]) if len(part) < 8), model,
    ))


def effort(kind, role):
    if role in ("director", "review"):
        return "high"
    if role == "explore" or kind in ("query", "mechanical"):
        return "low"
    return "high" if kind == "critical" else "medium"


def implementation_context(root, brief, data):
    explicit = set(re.findall(r"[\w./-]+\.py\b", brief))
    if not explicit:
        return ""
    paths = [Path(path) for path in policy.split_paths(policy.git(root, "ls-files", "-z", "--", "*.py"))]
    sources = {path for path in paths if path.as_posix() in explicit}
    for name in explicit:
        matches = [path for path in paths if path.name == name]
        if len(matches) == 1:
            sources.add(matches[0])
    if not 1 <= len(sources) <= 4:
        return ""
    test_names = {name for path in sources for name in (f"test_{path.stem}.py", f"{path.stem}_test.py")}
    related = {path for path in paths if path.name in test_names}
    if len(related) > 6:
        related = set()
    relevant = sorted(sources | related)
    files = []
    for path in relevant:
        file = root / path
        symbols = []
        try:
            if file.is_file() and not file.is_symlink() and file.stat().st_size < 64 * 1024:
                tree = ast.parse(file.read_bytes(), filename=str(path))
                symbols = [f"{item.name}:{item.lineno}" for item in ast.walk(tree)
                           if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))][:8]
        except (SyntaxError, OSError, ValueError, RecursionError):
            pass
        files.append({"path": path.as_posix(), "symbols": symbols})
    checks = [{"id": item["id"], "command": item["command"], "cwd": item.get("cwd", ".")}
              for item in policy.selected(data.get("checks", []), [p.as_posix() for p in relevant], "logic")]
    return (
        "\n\nStart with these files. Read the relevant files together and expand only if the change needs it. "
        "Orquesta will run the listed project checks after the edit.\n"
        + json.dumps({"files": files, "checks": checks}, ensure_ascii=True)
    )


def account():
    return account_key(NAME, cuenta_actual())


def account_labels():
    return {account_key(NAME, path): etiqueta_de(path) for path in (*cuentas_claude(), cuenta_actual())}


def quota():
    values = leer_cuota(cuenta_actual())
    if values is None:
        return []
    parsed = ventanas_de_claude(values)["ventanas"]
    now = time.time()
    windows = []
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        raw = parsed.get(key)
        if raw is not None:
            window = valid_window(label, raw.get("used_percentage"), raw.get("resets_at"),
                                  values.get("actualizado"), now)
            if window is not None:
                windows.append(window)
    return windows


def claude_usage(value, keys=USAGE_KEYS):
    if not isinstance(value, dict):
        return {}
    result = {key: value.get(field) for key, field in keys.items()}
    return result if all(token(value) for value in result.values()) else {}


def last_request(transcript):
    for line in reversed(tail_lines(transcript)):
        if b'"assistant"' not in line and b'"compact_boundary"' not in line:
            continue
        event = json_object(line)
        if event.get("type") == "system" and event.get("subtype") == "compact_boundary":
            return None
        if event.get("type") != "assistant":
            continue
        message = object_or_empty(event.get("message"))
        usage = claude_usage(message.get("usage"))
        if message.get("model") != "<synthetic>" and usage:
            return usage["input"] + usage["cached"] + usage["cache_write"], message.get("model")
    return None


def positive_window(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def compact_window(model):
    value = os.environ.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "").strip()
    if re.fullmatch(r"[0-9]+", value) and int(value) > 0:
        return int(value)
    try:
        with open(os.path.join(cuenta_actual(), "settings.json"), encoding="utf-8") as stream:
            settings = object_or_empty(json.load(stream))
    except (OSError, ValueError):
        return DEFAULT_COMPACT_WINDOW
    models = object_or_empty(settings.get("modelSettings"))
    entry = object_or_empty(models.get(model)) if isinstance(model, str) else {}
    return (positive_window(entry.get("autoCompactWindow"))
            or positive_window(settings.get("autoCompactWindow"))
            or DEFAULT_COMPACT_WINDOW)


def context_notice(transcript, root):
    if not transcript:
        return ""
    try:
        request = last_request(transcript)
        if request is None:
            return ""
        tokens, model = request
        budget = int(config_value("orquesta.contextBudget", root, "150000", ("--type=int",)))
    except (OSError, ValueError):
        return ""
    if budget <= 0 or tokens < budget:
        return ""
    notice = (
        f" This conversation's context is {tokens:,} tokens. Delegate broad reading to Explore and"
        " multi-file implementation to orquesta run; suggest /clear or a new orquesta task only if"
        " this prompt starts unrelated work."
    )
    window = compact_window(model)
    if tokens > window // 2:
        notice += (
            f" Auto-compaction at about {window:,} tokens would interrupt new work. When this prompt"
            " starts unrelated work, suggest /clear to the user at the end of the turn, or /compact"
            " with a focus on what continues when the new work builds on this conversation."
        )
    return notice


def summarize_usage(rows):
    if not rows or not all(rows):
        return {}
    return {key: sum(row[key] for row in rows) for key in USAGE_KEYS}


def session_usage(path, cursor, started):
    seen = {}
    models_seen = set()
    effort_seen = set()
    if not path:
        return {}
    transcript = Path(path)
    children = (transcript.with_suffix("") / "subagents").glob("agent-*.jsonl")
    for file, offset in [(transcript, cursor), *((child, 0) for child in children)]:
        for event in events(file, offset):
            if event.get("type") != "assistant":
                continue
            message = object_or_empty(event.get("message"))
            model = message.get("model")
            if model == "<synthetic>":
                continue
            stamp = marca_de_tiempo(event.get("timestamp"))
            if file != transcript and (stamp is None or stamp < started):
                continue
            identity = event.get("requestId") or message.get("id")
            usage = claude_usage(message.get("usage"))
            if not isinstance(identity, str) or not isinstance(model, str) or not usage:
                return {}
            models_seen.add(model)
            level = event.get("perTurnEffort") or event.get("effort")
            if isinstance(level, str) and level:
                effort_seen.add(level)
            previous = seen.get(identity, usage)
            seen[identity] = {key: max(previous[key], value) for key, value in usage.items()}
    return {"usage": summarize_usage(seen.values()), "model": ", ".join(sorted(models_seen)) or None,
            "rounds": len(seen) or None, "observed_effort": ", ".join(sorted(effort_seen)) or None}


def run(root, role, assignment, instructions, brief, timeout):
    executable = which("claude")
    if not executable:
        raise WorkflowError("Claude Code is not installed")
    compact = role == "review-compact"
    readonly = compact or role in ("query", "explore", "review")
    tools = "" if compact else ("Read,Glob,Grep" if readonly else "Read,Glob,Grep,Edit,Write")
    session = str(uuid.uuid4())
    prompt_flag = "--system-prompt" if compact else "--append-system-prompt"
    argv = [executable, "-p", "--output-format", "json", "--strict-mcp-config", "--mcp-config",
            '{"mcpServers":{}}', "--tools", tools, "--permission-mode", "plan" if readonly else "acceptEdits",
            "--session-id", session]
    if assignment["model"]:
        argv.extend(["--model", assignment["model"]])
    env = {**os.environ, "ORQUESTA_MANAGED": "1"}
    if assignment["effort"]:
        env["CLAUDE_CODE_EFFORT_LEVEL"] = assignment["effort"]
        argv.extend(["--effort", assignment["effort"], "--disable-slash-commands"])
    env.pop("CLAUDECODE", None)
    started = time.time()
    with ExitStack() as resources:
        if os.name == "nt" and Path(executable).suffix.lower() in (".cmd", ".bat"):
            # cmd.exe reparses a batch launcher's arguments, including pipes in quoted JSON examples.
            directory = resources.enter_context(tempfile.TemporaryDirectory(prefix="orquesta-prompt-"))
            prompt_path = Path(directory) / "instructions.txt"
            prompt_path.write_text(instructions, encoding="utf-8")
            argv.extend([prompt_flag + "-file", str(prompt_path)])
        else:
            argv.extend([prompt_flag, instructions])
        code, output, errors = process_output(argv, root, brief, timeout, env)
    data = json_object(output)
    usage = claude_usage(data.get("usage"))
    models_used = object_or_empty(data.get("modelUsage"))
    try:
        transcript = Path(project_directory(cuenta_actual(), root)) / f"{session}.jsonl"
        observed = session_usage(transcript, 0, started)
    except OSError:
        observed = {}
    observed_model = ", ".join(sorted(models_used)) or observed.get("model")
    native_turns = data.get("num_turns")
    cost = data.get("total_cost_usd")
    result = data.get("result") if isinstance(data.get("result"), str) else ""
    return {
        "code": code or (1 if not data or data.get("is_error") or data.get("subtype") != "success" else 0),
        "text": result,
        "error": (errors or output).strip()[-700:] if not data and code else "",
        "usage": usage, "model": observed_model, "observed_model": observed_model,
        "rounds": observed.get("rounds"), "native_turns": native_turns if token(native_turns) else None,
        "observed_effort": observed.get("observed_effort"),
        "session": data.get("session_id") or (session if observed.get("rounds") else None),
        "api_usd": cost if number(cost) and cost >= 0 else None,
    }
