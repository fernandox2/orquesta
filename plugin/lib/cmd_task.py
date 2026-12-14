import os
import re
import subprocess
import sys

import cmd_quota as cuota
import orquesta_platform as platform
from orquesta_cuenta import cuenta_actual
from orquesta_registro import config_value, env_value, list_worktrees

USO = 'usage: orquesta task <name> ["<request>"] [-a | --account <label>|auto]'
ACCOUNT_HELP = (
    "Runs in the current account. --account auto, or git config orquesta.accountPick auto, "
    "picks the account with the most remaining quota."
)
WINDOWS_HELP = (
    'On Windows, use claude.exe for requests containing &, % or ". '
    'cmd.exe interprets these characters when Claude is a .cmd or .bat file.'
)
NOMBRE_VALIDO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
INVALID_NAME = "the name must start with a letter or digit and can only contain letters, digits, . _ -"


def main_checkout():
    git = platform.which("git")
    if git is None:
        return None
    try:
        checkout = subprocess.run(
            [git, "rev-parse", "--show-toplevel"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None
    if checkout.returncode:
        return None
    worktrees = list_worktrees(git)
    return os.path.realpath(worktrees[0]["worktree"]) if worktrees else None


def model_args(default=None):
    override = env_value("ORQUESTA_MODEL")
    model = override or default
    args = ["--model", model] if model else []
    if default and not override:
        args.extend(["--effort", "high"])
    permission = env_value("ORQUESTA_PERMISSION_MODE")
    if permission:
        args.extend(["--permission-mode", permission])
    return args


def read_args(argv):
    args = iter(argv)
    label = None
    positionals = []
    for arg in args:
        if arg in ("-a", "--account"):
            label = next(args, None)
            if not label or label.startswith("-"):
                return None
        elif arg == "--":
            positionals.extend(args)
        else:
            positionals.append(arg)
    if positionals:
        return positionals[0], " ".join(positionals[1:]), label
    return None


def task_error(message, code=1):
    print(f"orquesta task: {message}", file=sys.stderr)
    return code


def main(argv) -> int:
    argumentos = list(argv)
    if argumentos in (["-h"], ["--help"]):
        print(f"{USO}\n{ACCOUNT_HELP}\n{WINDOWS_HELP}")
        return 0
    options = read_args(argumentos)
    if options is None:
        return task_error(USO, 2)
    name, request, label = options
    if not NOMBRE_VALIDO.fullmatch(name):
        return task_error(f"{USO}\n{INVALID_NAME}", 2)
    principal = main_checkout()
    if principal is None:
        return task_error("run this command inside a Git repository")
    try:
        if label == "auto" or (label is None and config_value("orquesta.accountPick") == "auto"):
            cuenta = cuota.pick_account()
        else:
            cuenta = cuota.account_path(label) if label else cuenta_actual()
    except cuota.NoAccount as error:
        return task_error(error)
    if cuenta is None:
        return task_error(f"no account with label {label}")
    claude = platform.which("claude")
    if claude is None:
        return task_error("claude not found")
    print(f"task {name} in {cuota.etiqueta_de(cuenta)}")
    argumentos = [claude, "-w", name, "-n", name, *model_args("opus")]
    if os.path.isdir(os.path.join(principal, ".claude", "worktrees", name)):
        argumentos.append("--continue")
        if request:
            argumentos.append(request)
    elif request:
        argumentos.append(f"/orquesta:task {request}")
    try:
        return platform.exec_child(argumentos, cwd=principal, env=cuota.entorno_de_cuenta(cuenta))
    except OSError as error:
        return task_error(str(error))
