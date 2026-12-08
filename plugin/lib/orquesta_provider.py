import os
import re
import time
from pathlib import Path

from orquesta_cuenta import cuenta_actual, leer_cuota, ventanas_de_claude
from orquesta_platform import which
from orquesta_policy import WorkflowError, number
from orquesta_registro import config_value
from orquesta_transcripciones import marca_de_tiempo
from orquesta_usage import account_key, events, json_object, object_or_empty, process_output, token, valid_window

NAME = "claude"
PIN_KEY = "orquesta.claudeModel"
USAGE_KEYS = {
    "input": "input_tokens",
    "cached": "cache_read_input_tokens",
    "cache_write": "cache_creation_input_tokens",
    "output": "output_tokens",
}


def valid_model(model):
    return bool(re.fullmatch(r"(?:haiku|sonnet|opus|fable|claude-[A-Za-z0-9._-]+)(?:\[1m\])?", model))


def models(root, kind, role):
    if role == "explore" or kind in ("query", "mechanical"):
        preferred = "haiku"
    else:
        preferred = "opus" if kind == "critical" else "sonnet"
    configured = config_value("orquesta.claudeModels", root)
    enabled = configured.split() if configured else ["haiku", "sonnet", "opus"]
    if not enabled or not all(valid_model(model) for model in enabled):
        raise WorkflowError("orquesta.claudeModels must list enabled Claude models")
    ordered = sorted(set(enabled), key=lambda model: (not (model == preferred or f"-{preferred}-" in model), model))
    if role == "review" or kind in ("logic", "critical") and role != "explore":
        ordered = [model for model in ordered if "haiku" not in model]
    return ordered


def effort(kind, role):
    if role == "explore" or kind in ("query", "mechanical"):
        return "low"
    return "high" if role == "review" or kind == "critical" else "medium"


def account():
    return account_key(NAME, cuenta_actual())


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


def summarize_usage(rows):
    if not rows or not all(rows):
        return {}
    return {key: sum(row[key] for row in rows) for key in USAGE_KEYS}


def session_usage(path, cursor, started):
    seen = {}
    models_seen = set()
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
            previous = seen.get(identity, usage)
            seen[identity] = {key: max(previous[key], value) for key, value in usage.items()}
    return {"usage": summarize_usage(seen.values()), "model": ", ".join(sorted(models_seen)) or None}


def run(root, role, assignment, instructions, brief, timeout):
    executable = which("claude")
    if not executable:
        raise WorkflowError("Claude Code is not installed")
    readonly = role in ("query", "explore", "review")
    tools = "Read,Glob,Grep" if readonly else "Read,Glob,Grep,Edit,Write"
    argv = [executable, "-p", "--output-format", "json", "--strict-mcp-config", "--mcp-config",
            '{"mcpServers":{}}', "--tools", tools, "--permission-mode", "plan" if readonly else "acceptEdits",
            "--append-system-prompt", instructions]
    if assignment["model"]:
        argv.extend(["--model", assignment["model"]])
    env = {**os.environ, "ORQUESTA_MANAGED": "1"}
    if assignment["effort"]:
        env["CLAUDE_CODE_EFFORT_LEVEL"] = assignment["effort"]
        argv.append("--disable-slash-commands")
    env.pop("CLAUDECODE", None)
    code, output, errors = process_output(argv, root, brief, timeout, env)
    data = json_object(output)
    usage = claude_usage(data.get("usage"))
    models_used = object_or_empty(data.get("modelUsage"))
    cost = data.get("total_cost_usd")
    result = data.get("result") if isinstance(data.get("result"), str) else ""
    error_text = (result + "\n" + errors).lower()
    return {
        "code": code or (1 if not data or data.get("is_error") or data.get("subtype") != "success" else 0),
        "text": result,
        "error": (errors or output).strip()[-700:] if not data and code else "",
        "usage": usage, "model": ", ".join(sorted(models_used)) or None,
        "session": data.get("session_id"), "api_usd": cost if number(cost) and cost >= 0 else None,
        "model_unavailable": bool((code or data.get("is_error")) and "not_found_error" in error_text and "model" in error_text),
    }
