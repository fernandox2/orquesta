import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import skipUnless

from support import IS_WINDOWS, PLUGIN, OrquestaTestCase, find_shell, wait_until, write_file

from orquesta_cuenta import instalar_explore, sincronizar_copia_estable


class SessionStartTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.copy_plugin(commands=True)
        self.source = Path(self.plugin_root)
        plugin = Path(PLUGIN)
        for part in ("agents", "extras", "shell"):
            shutil.copytree(plugin / part, self.source / part)
        self.rules = plugin / "rules.md"
        self.codex_rules = plugin / "rules-codex.md"
        for rules in (self.rules, self.codex_rules):
            shutil.copy2(rules, self.source / rules.name)
        self.account = Path(self.home) / ".claude-test account"
        self.account.mkdir()
        self.env["CLAUDE_CONFIG_DIR"] = str(self.account)
        self.env["ORQUESTA_SHELL_RC"] = str(Path(self.home) / ".zshrc")
        self.cwd = Path(self.tmp) / "project with spaces"
        self.cwd.mkdir()
        self.fake(
            "session_probe",
            '''
            import time
            time.sleep(2.5)
            with open(LOG + ".finished", "a", encoding="utf-8") as handle:
                handle.write(ARGV[0] + "\\n")
            ''',
        )
        suffix = ".cmd" if IS_WINDOWS else ""
        for command in ("clean", "memory"):
            write_file(
                self.source / "lib" / ("cmd_" + command + ".py"),
                "import subprocess\n"
                "def main(argv):\n"
                f"    return subprocess.call([{str(Path(self.bin) / ('session_probe' + suffix))!r}, {command!r}, *argv])\n",
            )
        self.finished = Path(self.calls_dir) / "session_probe.jsonl.finished"

    def start(self, source="startup", cwd=None, **options):
        cwd = self.cwd if cwd is None else cwd
        result = self.run_orquesta("hook", "session-start", input=json.dumps({"source": source, "cwd": str(cwd)}), **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def context(self, result):
        context = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(context["hookEventName"], "SessionStart")
        self.assertTrue(0 < len(context["additionalContext"]) < 10000)
        return context["additionalContext"]

    def test_non_startup_sources(self):
        rules = self.rules.read_text(encoding="utf-8")
        for source in ("clear", "compact"):
            with self.subTest(source=source):
                self.assertEqual(self.context(self.start(source)), rules)
        for source in ("resume", "unknown"):
            with self.subTest(source=source):
                self.assertEqual(self.start(source).stdout, "")
        self.assertFalse(self.fake_calls("session_probe"))

    def test_rules_and_mixed_mode(self):
        self.git("init", "-q", cwd=self.cwd)
        base = self.rules.read_text(encoding="utf-8")
        codex = self.codex_rules.read_text(encoding="utf-8")
        for key, value in (("mode", "mixed"), ("mode", "Mixed"), ("modo", "Mixto"), ("modo", "mixto"), ("mode", "claude")):
            with self.subTest(key=key, value=value):
                self.git("config", "--unset-all", "orquesta.mode", cwd=self.cwd, check=False)
                self.git("config", "--unset-all", "orquesta.modo", cwd=self.cwd, check=False)
                self.git("config", "orquesta." + key, value, cwd=self.cwd)
                expected = base if value == "claude" else base + "\n" + codex
                self.assertEqual(self.context(self.start("clear")), expected)
        self.assertEqual(self.context(self.start("clear", cwd=self.tmp)), base)
        self.assertEqual(self.context(self.start("clear", cwd=self.cwd / "missing")), base)
        self.git("config", "orquesta.mode", "mixed", cwd=self.cwd)
        (self.source / self.codex_rules.name).unlink()
        self.assertEqual(self.context(self.start("clear")), base)
        write_file(self.source / "rules.md", "new rules")
        write_file(self.source / "rules-codex.md", "new Codex rules")
        self.assertEqual(self.context(self.start("clear")), "new rules\nnew Codex rules")

    def wait_for_probes(self, count):
        self.assertTrue(wait_until(lambda: len(self.fake_calls("session_probe")) == count))
        self.assertTrue(wait_until(
            lambda: self.finished.exists() and len(self.finished.read_text(encoding="utf-8").splitlines()) == count
        ))

    def test_startup_launches_detached_cleanup_and_links_only_configured_memory(self):
        def run_detached(probes, completed):
            self.assertEqual(self.context(self.start()), self.rules.read_text(encoding="utf-8"))
            self.assertTrue(wait_until(lambda: len(self.fake_calls("session_probe")) == probes))
            finished = self.finished.read_text(encoding="utf-8").splitlines() if self.finished.exists() else []
            self.assertEqual(len(finished), completed)
            self.wait_for_probes(probes)

        run_detached(1, 0)
        self.assertEqual(list(self.account.iterdir()), [])
        write_file(self.account / "orquesta" / "memoria-central", "central")
        for source in ("clear", "compact"):
            self.start(source)
        self.assertEqual(len(self.fake_calls("session_probe")), 1)
        run_detached(3, 1)
        calls = self.fake_calls("session_probe")
        self.assertCountEqual([call["argv"] for call in calls], [
            ["clean", "--quiet", "--every", "10"],
            ["clean", "--quiet", "--every", "10"],
            ["memory", "link", "--quiet"],
        ])
        self.assertTrue(all(Path(call["cwd"]).samefile(self.cwd) for call in calls))

    def test_startup_mirrors_commands_and_refreshes_only_untouched_explore(self):
        sincronizar_copia_estable(self.source, self.account, True)
        instalar_explore(self.source, self.account)
        stable = self.account / "orquesta"
        probe = self.source / "lib" / "cmd_mirror_probe.py"
        write_file(probe, "# updated command\n")
        write_file(self.source / "shell" / "nested" / "probe", "probe")
        for file in ("bin/orquesta-gone", "lib/gone.py", "shell/stale"):
            write_file(stable / file, "stale")
        explore = self.account / "agents" / "Explore.md"
        original = explore.read_bytes()
        new = original + b"\nUpdated Explore\n"
        (self.source / "extras" / "Explore.md").write_bytes(new)

        self.start("clear")
        self.assertFalse((stable / "lib" / probe.name).exists())
        self.assertEqual(explore.read_bytes(), original)

        self.start()
        self.wait_for_probes(1)
        self.assertEqual((stable / "lib" / probe.name).read_bytes(), probe.read_bytes())
        self.assertEqual((stable / "shell" / "nested" / "probe").read_text(encoding="utf-8"), "probe")
        self.assertEqual((stable / "shell" / "orquesta.zsh").read_bytes(), (self.source / "shell" / "orquesta.zsh").read_bytes())
        for file in ("bin/orquesta-gone", "lib/gone.py", "shell/stale"):
            self.assertFalse((stable / file).exists())
        self.assertTrue(os.access(stable / "bin" / "orquesta", os.X_OK))
        self.assertEqual(explore.read_bytes(), new)
        state = json.loads((stable / "estado.json").read_text(encoding="utf-8"))
        self.assertEqual(state["explore_sha256"], hashlib.sha256(new).hexdigest())
        self.assertEqual(list(stable.rglob(".orquesta-*")), [])
        self.assertEqual(list(explore.parent.rglob(".orquesta-*")), [])

        explore.write_bytes(b"User's Explore\n")
        (self.source / "extras" / "Explore.md").write_bytes(new + b"Another update\n")
        self.start()
        self.wait_for_probes(2)
        self.assertEqual(explore.read_bytes(), b"User's Explore\n")

    def test_startup_refreshes_the_stable_rules_and_implementer(self):
        sincronizar_copia_estable(self.source, self.account, True)
        stable = self.account / "orquesta"
        self.git("init", "-q", cwd=self.cwd)
        self.git("config", "orquesta.mode", "mixed", cwd=self.cwd)
        files = ("rules.md", "rules-codex.md", "agents/implementer.md")
        for relative in files:
            write_file(self.source / relative, relative + "\n")
        expected = "rules.md\n\nrules-codex.md\n"
        self.assertEqual(self.context(self.start()), expected)
        self.wait_for_probes(1)
        for relative in files:
            self.assertEqual((stable / relative).read_bytes(), (self.source / relative).read_bytes())
        self.plugin_root = stable
        self.assertEqual(self.context(self.start("clear")), expected)

    def test_mirror_skips_missing_optional_rules_and_agent(self):
        for relative in ("rules.md", "rules-codex.md", "agents/implementer.md"):
            (self.source / relative).unlink()
        sincronizar_copia_estable(self.source, self.account, True)
        stable = self.account / "orquesta"
        self.assertTrue((stable / "bin" / "orquesta").is_file())
        self.assertEqual((stable / "extras" / "Explore.md").read_bytes(),
                         (self.source / "extras" / "Explore.md").read_bytes())

    def test_invalid_input_missing_cwd_and_missing_rules_are_tolerated(self):
        for data in ('{"source":', "", "[]"):
            with self.subTest(data=data):
                result = self.run_orquesta("hook", "session-start", input=data)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        if not IS_WINDOWS:
            if not find_shell("sh"):
                self.skipTest("sh not found")
            closed = subprocess.run(
                [find_shell("sh"), "-c", 'exec "$1" hook session-start <&-', "sh", str(self.source / "bin" / "orquesta")],
                env=self.env, capture_output=True, timeout=10,
            )
            self.assertEqual((closed.returncode, closed.stdout, closed.stderr), (0, b"", b""))
        self.start(cwd=self.cwd / "missing")
        self.wait_for_probes(1)
        (self.source / self.rules.name).unlink()
        self.assertEqual(self.start().stdout, "")
        self.wait_for_probes(2)

    @skipUnless(IS_WINDOWS, "Windows Git Bash hook invocation")
    def test_windows_git_bash_quoted_hook_path(self):
        bash = find_shell("bash")
        if not bash:
            self.skipTest("Git Bash not found")
        hooks = json.loads((Path(PLUGIN) / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        template = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("\\", str(self.source))
        command = template.replace("${CLAUDE_PLUGIN_ROOT}", str(self.source))
        result = subprocess.run(
            [bash, "-c", command],
            input=json.dumps({"source": "startup", "cwd": str(self.cwd)}).encode("utf-8"),
            env=dict(self.env, ORQUESTA_PYTHON=sys.executable.replace("\\", "/")), capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.context(result), self.rules.read_text(encoding="utf-8"))
        self.wait_for_probes(1)


class GuardTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "main checkout"), remote=False))
        write_file(self.repo / ".gitignore", "ignored.txt\n")
        write_file(self.repo / "tracked.txt", "tracked\n")
        self.git("add", ".gitignore", "tracked.txt", cwd=self.repo)
        self.git("commit", "-qm", "add tracked file", cwd=self.repo)
        self.git("remote", "add", "origin", "unused-local-origin", cwd=self.repo)
        self.worktree = Path(self.tmp) / "task checkout"
        self.git("worktree", "add", "-qb", "task", str(self.worktree), cwd=self.repo)

    def guard(self, file=None, cwd=None, key="file_path"):
        return self.run_orquesta("hook", "guard", input=json.dumps({
            "tool_name": "NotebookEdit" if key == "notebook_path" else "Edit",
            "tool_input": {} if file is None else {key: str(file)},
            "cwd": str(cwd or self.tmp),
        }))

    def test_blocks_paths_in_main_checkout(self):
        for file, cwd, key in (
            (self.repo / "tracked.txt", None, "file_path"),
            (self.repo / "new.txt", None, "file_path"),
            (self.repo / "nested" / "missing" / "new.txt", None, "file_path"),
            ("tracked.txt", self.repo, "file_path"),
            (self.repo / "notebook.ipynb", None, "notebook_path"),
        ):
            with self.subTest(file=file, key=key):
                result = self.guard(file, cwd, key)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("main checkout", result.stderr)
                self.assertIn("EnterWorktree", result.stderr)
                self.assertIn("git config orquesta.direct true", result.stderr)

    def test_allows_worktrees_ignored_paths_and_paths_outside_git(self):
        other = Path(self.git_repo(os.path.join(self.tmp, "no remote"), remote=False))
        for file in (self.worktree / "tracked.txt", self.worktree / "new.txt", self.repo / "ignored.txt",
                     other / "file.txt", Path(self.tmp) / "outside.txt", None):
            with self.subTest(file=file):
                result = self.guard(file)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

        for data in ('{"tool_name":"Edit"}', '{"tool_name": ', ""):
            with self.subTest(data=data):
                result = self.run_orquesta("hook", "guard", input=data)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_allows_direct_config_and_legacy_alias(self):
        self.git("config", "orquesta.directo", "true", cwd=self.repo)
        self.assertEqual(self.guard(self.repo / "tracked.txt").returncode, 0)
        self.git("config", "orquesta.direct", "false", cwd=self.repo)
        self.assertEqual(self.guard(self.repo / "tracked.txt").returncode, 2)
        self.git("config", "orquesta.direct", "true", cwd=self.repo)
        self.assertEqual(self.guard(self.repo / "tracked.txt").returncode, 0)

    @skipUnless(IS_WINDOWS, "Windows drive-letter and separator comparison")
    def test_windows_accepts_mixed_case_and_separators(self):
        for base, expected in ((self.repo, 2), (self.worktree, 0)):
            path = str(base / "tracked.txt")
            for variant in (path[0].upper() + path[1:], path[0].lower() + path[1:].replace("\\", "/")):
                with self.subTest(variant=variant):
                    self.assertEqual(self.guard(variant).returncode, expected)
