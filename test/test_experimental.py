import json
import os
import subprocess
import sys
from pathlib import Path

from support import ROOT, OrquestaTestCase

COMMANDS = ("impact", "rename", "follow", "resume")
OPTIONS = (("review", "--incremental"), ("run", "--incremental-review"))


class ExperimentalTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = self.git_repo(os.path.join(self.tmp, "repo"), remote=False)

    def notice(self, feature):
        return (f"{feature} is experimental. Turn it on with git config --global orquesta.experimental true"
                " or ORQUESTA_EXPERIMENTAL=1.")

    def listed(self, run):
        lines = run("--help").stdout.splitlines()
        return [command for command in COMMANDS if any(line.split()[:1] == [command] for line in lines)]

    def check_gate(self, run):
        for command in COMMANDS:
            for args in ((command,), (command, "--help")):
                with self.subTest(args=args):
                    result = run(*args)
                    self.assertEqual((result.returncode, result.stdout), (64, ""))
                    self.assertEqual(result.stderr, self.notice(f"orquesta {command}") + "\n")
        for command, flag in OPTIONS:
            with self.subTest(flag=flag):
                result = run(command, flag)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertEqual(result.stderr, f"orquesta {command}: {self.notice(flag)}\n")
                result = run(command, flag, "--json")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(json.loads(result.stdout), {"error": self.notice(flag)})
        self.assertFalse(Path(self.env["ORQUESTA_DATA"]).exists())
        self.assertEqual(self.listed(run), [])
        self.assertEqual(self.listed(lambda *args: run(*args, env={"ORQUESTA_EXPERIMENTAL": "0"})), [])
        self.assert_on(lambda *args: run(*args, env={"ORQUESTA_EXPERIMENTAL": "1"}))
        for scope in ("--global", "--local"):
            with self.subTest(scope=scope):
                self.git("config", scope, "orquesta.experimental", "yes", cwd=self.repo)
                self.assert_on(run)
                self.git("config", scope, "--unset", "orquesta.experimental", cwd=self.repo)

    def assert_on(self, run):
        self.assertEqual(self.listed(run), list(COMMANDS))
        for command in COMMANDS:
            self.assertEqual(run(command, "--help").returncode, 0)
        for command, flag in OPTIONS:
            self.assertNotIn("is experimental", run(command, flag, "--base", "missing-revision").stderr)

    def test_claude_package(self):
        self.check_gate(lambda *args, env=None: self.run_orquesta(*args, cwd=self.repo, env_extra=env))

    def test_codex_package(self):
        package = Path(self.tmp, "marketplace")
        subprocess.run([sys.executable, str(Path(ROOT, "scripts", "build_codex.py")), "--output", str(package)],
                       check=True, capture_output=True)
        self.plugin_root = str(package / "orquesta-codex")
        self.check_gate(lambda *args, env=None: self.run_orquesta(*args, cwd=self.repo, env_extra=env))
