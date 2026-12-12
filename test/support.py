import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "plugin")
LIB = os.path.join(PLUGIN, "lib")
IS_WINDOWS = os.name == "nt"

sys.dont_write_bytecode = True
if LIB not in sys.path:
    sys.path.insert(0, LIB)

SCRUBBED_PREFIXES = ("ORQUESTA_", "CLAUDE", "CODEX_", "GIT_")
FAKE_HEADER = """\
import json
import os
import sys

ARGV = sys.argv[1:]
LOG = %(log)r
_LINE = json.dumps(
    {
        "argv": ARGV,
        "cwd": os.getcwd(),
        "env": {k: v for k, v in os.environ.items() if k.startswith(("CLAUDE_", "ORQUESTA_", "CODEX_"))},
    },
    ensure_ascii=False,
) + "\\n"
with open(LOG, "a", encoding="utf-8") as _handle:
    if os.name == "nt":
        # appends from concurrent processes are not atomic on Windows
        import msvcrt
        import time

        _handle.seek(0)
        for _attempt in range(1000):
            try:
                msvcrt.locking(_handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(0.01)
    _handle.write(_LINE)
"""


def write_file(path, text, newline="\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline=newline) as handle:
        handle.write(text)
    return path


def shell_quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def wait_until(condition, timeout=10.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if result or time.monotonic() >= deadline:
            return result
        time.sleep(interval)


def _make_writable_and_retry(function, path, _error):
    # git writes read-only object files, which Windows refuses to delete
    for target in (path, os.path.dirname(path)):
        try:
            os.chmod(target, stat.S_IRWXU)
        except OSError:
            pass
    function(path)


def _rmtree(path):
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=_make_writable_and_retry)


def remove_tree(path):
    attempts = 2 if IS_WINDOWS else 1
    for attempt in range(attempts):
        try:
            _rmtree(path)
            return
        except OSError:
            if attempt + 1 == attempts:
                raise
            time.sleep(1)


def find_shell(name):
    if not (IS_WINDOWS and name == "bash"):
        return shutil.which(name)
    # System32\bash.exe is the WSL launcher, not Git Bash
    candidates = []
    for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(variable)
        if base:
            candidates.append(os.path.join(base, "Git", "bin", "bash.exe"))
            candidates.append(os.path.join(base, "Git", "usr", "bin", "bash.exe"))
    found = shutil.which("bash")
    if found and not any(part in found.lower() for part in ("system32", "windowsapps")):
        candidates.append(found)
    return next((candidate for candidate in candidates if os.path.isfile(candidate)), None)


class OrquestaTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="orquesta-test-"))
        self.addCleanup(remove_tree, self.tmp)
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        self.calls_dir = os.path.join(self.tmp, "calls")
        self.plugin_root = PLUGIN
        for directory in (self.home, self.bin, self.calls_dir):
            os.makedirs(directory)
        gitconfig = write_file(
            os.path.join(self.tmp, "gitconfig"),
            "[user]\n\tname = Orquesta Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n",
        )
        locale = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(SCRUBBED_PREFIXES)}
        env.pop("XDG_CONFIG_HOME", None)
        env.update(
            {
                "HOME": self.home,
                "USERPROFILE": self.home,
                "LOCALAPPDATA": os.path.join(self.tmp, "AppData", "Local"),
                "ORQUESTA_DATA": os.path.join(self.tmp, "data"),
                "GIT_CONFIG_GLOBAL": gitconfig,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "LANG": locale,
                "LC_ALL": locale,
                "PYTHONUTF8": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
            }
        )
        self.env = env

    def patched_environ(self):
        return mock.patch.dict(os.environ, self.env, clear=True)

    def fake(self, name, source=""):
        log = os.path.join(self.calls_dir, name + ".jsonl")
        script = write_file(
            os.path.join(self.bin, name + ".py"), FAKE_HEADER % {"log": log} + textwrap.dedent(source)
        )
        if IS_WINDOWS:
            command = '@"%s" "%%~dp0%s.py" %%*\n' % (sys.executable, name)
            write_file(os.path.join(self.bin, name + ".cmd"), command, newline="\r\n")
        else:
            # a shebang breaks when the interpreter path has spaces or is too long
            command = "#!/bin/sh\nexec %s %s \"$@\"\n" % (shell_quote(sys.executable), shell_quote(script))
            launcher = write_file(os.path.join(self.bin, name), command)
            os.chmod(launcher, 0o755)
        return log

    def fake_calls(self, name):
        path = os.path.join(self.calls_dir, name + ".jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def copy_plugin(self, commands=False):
        destination = os.path.join(self.tmp, "plugin-copy")
        for part in ("bin", "lib", ".claude-plugin"):
            shutil.copytree(
                os.path.join(PLUGIN, part),
                os.path.join(destination, part),
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        if not commands:
            lib = os.path.join(destination, "lib")
            for name in os.listdir(lib):
                if name.startswith("cmd_"):
                    os.remove(os.path.join(lib, name))
        self.plugin_root = destination
        return destination

    def run_orquesta(self, *args, input=None, cwd=None, env_extra=None, via=None):
        bin_dir = os.path.join(self.plugin_root, "bin")
        if via is None:
            command = [os.path.join(bin_dir, "orquesta.cmd" if IS_WINDOWS else "orquesta")]
        else:
            shell = find_shell(via)
            if shell is None:
                self.skipTest("%s not found" % via)
            script = os.path.join(bin_dir, "orquesta")
            command = [shell, script.replace("\\", "/") if IS_WINDOWS else script]
        env = dict(self.env)
        env.update(env_extra or {})
        # bytes in and out: text mode would translate line endings and hide a stray \r\n
        completed = subprocess.run(
            command + list(args),
            input=input.encode("utf-8") if isinstance(input, str) else input,
            stdin=subprocess.DEVNULL if input is None else None,
            cwd=cwd or self.tmp,
            env=env,
            capture_output=True,
            timeout=60,
        )
        return subprocess.CompletedProcess(
            completed.args,
            completed.returncode,
            completed.stdout.decode("utf-8"),
            completed.stderr.decode("utf-8"),
        )

    def git(self, *args, cwd=None, check=True):
        completed = subprocess.run(
            ["git"] + list(args),
            cwd=cwd or self.tmp,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        if check and completed.returncode != 0:
            raise AssertionError(
                "git %s failed (%d): %s" % (" ".join(args), completed.returncode, completed.stderr.strip())
            )
        return completed.stdout.strip()

    def rename_fixture_checks(self, repo):
        # These fixtures exercise the language/publication boundary. Other
        # tests configure and run actual Python and Node project suites.
        directory = repo / ".git" / "orquesta"
        directory.mkdir(exist_ok=True)
        (directory / "policy.json").write_text(json.dumps({"version": 1, "checks": [
            {"id": "patch", "paths": ["**"], "command": ["git", "diff", "--check", "--no-ext-diff"]}]}))

    def git_repo(self, path, remote=True):
        os.makedirs(path, exist_ok=True)
        self.git("init", "-q", cwd=path)
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=path)
        self.git("commit", "-q", "--allow-empty", "-m", "initial", cwd=path)
        if remote:
            bare = path.rstrip("/\\") + ".origin.git"
            self.git("init", "-q", "--bare", bare)
            self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=bare)
            self.git("remote", "add", "origin", bare, cwd=path)
            self.git("push", "-q", "origin", "main", cwd=path)
            self.git("fetch", "-q", "origin", cwd=path)
        return path
