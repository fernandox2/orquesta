import importlib.util
import json
import os
import sys

sys.dont_write_bytecode = True

LIB_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(LIB_DIR)
CODEX_PACKAGE = os.path.isfile(os.path.join(PLUGIN_DIR, ".codex-plugin", "plugin.json"))

EXIT_USAGE = 64
EXIT_UNAVAILABLE = 70
EXIT_INTERRUPTED = 130

WORKFLOW_COMMANDS = {
    "prepare": "create the repository verification policy",
    "route": "explain the task's model and verification route",
    "run": "run a task with the selected route",
    "review": "review a change in a separate read-only session",
    "verify": "check a change and its review evidence",
    "metrics": "report task usage and outcomes",
    "benchmark": "compare paired model trials",
}

SHARED_COMMANDS = {
    "impact": ("cmd_symbols", "inspect references to a symbol"),
    "rename": ("cmd_symbols", "preview or apply a symbol rename"),
    "follow": ("cmd_follow", "track a pull request and its next decision"),
    "resume": ("cmd_follow", "reconcile a followed PR with GitHub"),
}

CLAUDE_COMMANDS = {
    "task": ("cmd_task", "start or resume a task in its own worktree"),
    "handoff": ("cmd_handoff", "continue a task's conversation in another account"),
    "tasks": ("cmd_tasks", "list open tasks"),
    "quota": ("cmd_quota", "show usage per account"),
    "formats": ("cmd_formats", "check the internal formats Orquesta reads"),
    "clean": ("cmd_clean", "remove merged worktrees and branches"),
    "tokens": ("cmd_tokens", "token usage by model"),
    "memory": ("cmd_memory", "shared project memory across accounts"),
    "wait-ci": ("cmd_wait_ci", "wait for a PR's checks"),
    "configure": ("cmd_configure", "set up this account"),
    "statusline": ("cmd_statusline", "Claude Code status line"),
    "hook": ("cmd_hook", "hooks called by Claude Code"),
}
CODEX_COMMANDS = {
    "quota": (None, "show Codex quota measurements"), "start": (None, "start an Astra director session"),
    **{name: CLAUDE_COMMANDS[name] for name in ("tasks", "clean", "wait-ci")},
}
COMMANDS = {name: (None, description) for name, description in WORKFLOW_COMMANDS.items()}
COMMANDS.update(SHARED_COMMANDS)
COMMANDS.update(CODEX_COMMANDS if CODEX_PACKAGE else CLAUDE_COMMANDS)

LEGACY_NAMES = {
    "tarea": "task",
    "traspasar": "handoff",
    "tareas": "tasks",
    "cuota": "quota",
    "formatos": "formats",
    "limpiar": "clean",
    "gasto": "tokens",
    "memoria": "memory",
    "metricas": "metrics",
    "espera-ci": "wait-ci",
    "espera_ci": "wait-ci",
    "configurar": "configure",
    "barra": "statusline",
    "inicio": "hook session-start",
    "guardia": "hook guard",
}


def usage():
    from orquesta_registro import experimental_enabled
    hidden = () if experimental_enabled() else SHARED_COMMANDS
    width = max(len(name) for name in COMMANDS)
    lines = ["usage: orquesta <command> [args...]", "", "commands:"]
    lines += ["  %-*s  %s" % (width, name, description)
              for name, (_, description) in COMMANDS.items() if name not in hidden]
    lines += ["", "options:", "  -h, --help  show this help", "  --version   show the version"]
    return "\n".join(lines) + "\n"


def plugin_version():
    path = os.path.join(PLUGIN_DIR, ".codex-plugin" if CODEX_PACKAGE else ".claude-plugin", "plugin.json")
    try:
        with open(path, encoding="utf-8") as handle:
            version = json.load(handle).get("version")
    except (OSError, ValueError, AttributeError):
        return "unknown"
    return version if isinstance(version, str) and version else "unknown"


def unknown_command(name):
    hint = "; in 2.0 it is 'orquesta %s'" % LEGACY_NAMES[name] if name in LEGACY_NAMES else ""
    if name == "codex":
        hint = ". Use the standalone Orquesta for Codex plugin"
    sys.stderr.write("orquesta: unknown command '%s'%s\n" % (name, hint))
    sys.stderr.write(usage())
    return EXIT_USAGE


def dispatch(name, args):
    if name in SHARED_COMMANDS:
        from orquesta_registro import experimental_enabled, experimental_notice
        if not experimental_enabled():
            sys.stderr.write(experimental_notice("orquesta %s" % name) + "\n")
            return EXIT_USAGE
    module_name = COMMANDS[name][0]
    path = os.path.join(LIB_DIR, (module_name or "cmd_workflow") + ".py")
    if not os.path.isfile(path):
        sys.stderr.write("orquesta: %s is not available in this installation\n" % name)
        return EXIT_UNAVAILABLE
    if module_name is None:
        from cmd_workflow import main as workflow_main
        return workflow_main(name, args)
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    code = module.main(name, args) if name in SHARED_COMMANDS else module.main(args)
    return 0 if code is None else code


def main(argv):
    if sys.path[:1] != [LIB_DIR]:
        sys.path.insert(0, LIB_DIR)
    try:
        if not argv or argv[0] in ("-h", "--help"):
            sys.stdout.write(usage())
            return 0
        if argv[0] == "--version":
            sys.stdout.write("orquesta %s\n" % plugin_version())
            return 0
        if argv[0] == "track":
            from cmd_workflow import main as workflow_main
            return workflow_main("track", argv[1:])
        if argv[0] not in COMMANDS:
            return unknown_command(argv[0])
        return dispatch(argv[0], argv[1:])
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED


def configure_streams():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace", newline="\n")


if __name__ == "__main__":
    configure_streams()
    sys.exit(main(sys.argv[1:]))
