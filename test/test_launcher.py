import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest

from support import IS_WINDOWS, PLUGIN, OrquestaTestCase, find_shell, shell_quote, write_file

import orquesta_main

COMMANDS = {
    "prepare": "create the repository verification policy",
    "route": "explain the task's model and verification route",
    "run": "run a task with the selected route",
    "review": "review a change in a separate read-only session",
    "verify": "check a change and its review evidence",
    "metrics": "report task usage and outcomes",
    "benchmark": "compare paired model trials",
    "impact": "inspect references to a symbol",
    "rename": "preview or apply a symbol rename",
    "follow": "track a pull request and its next decision",
    "resume": "reconcile a followed PR with GitHub",
    "task": "start or resume a task in its own worktree",
    "handoff": "continue a task's conversation in another account",
    "tasks": "list open tasks",
    "quota": "show usage per account",
    "formats": "check the internal formats Orquesta reads",
    "clean": "remove merged worktrees and branches",
    "tokens": "token usage by model",
    "memory": "shared project memory across accounts",
    "wait-ci": "wait for a PR's checks",
    "configure": "set up this account",
    "statusline": "Claude Code status line",
    "hook": "hooks called by Claude Code",
}
LEGACY = {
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
ARGUMENTS = ["with space", "café ñ ü", "/health falla", "/tmp/x", "/c/Users/x", "--flag=a b", "-x"]
ECHO_COMMAND = """\
import json
import sys


def main(argv):
    sys.stdout.write(json.dumps(argv, ensure_ascii=False) + "\\n")
    return 3
"""
FAKE_PYTHON = """\
if ARGV[:1] == ["-c"]:
    sys.exit(0)
print("WRONG INTERPRETER")
sys.exit(99)
"""
USAGE_LINE = "usage: orquesta <command> [args...]"
VIAS = (None, "bash")


def listed_commands(output):
    lines = output.splitlines()
    commands = []
    for line in lines[lines.index("commands:") + 1:]:
        if not line.strip():
            break
        name, description = line.split(None, 1)
        commands.append((name, description))
    return commands


class DispatchTableTests(unittest.TestCase):
    def test_the_table_matches_the_contract(self):
        table = {name: description for name, (module, description) in orquesta_main.COMMANDS.items()}
        self.assertEqual(list(table.items()), list(COMMANDS.items()))
        for name, (module, _) in orquesta_main.COMMANDS.items():
            if name in ("impact", "rename"):
                self.assertEqual(module, "cmd_symbols")
            elif name in ("follow", "resume"):
                self.assertEqual(module, "cmd_follow")
            elif name not in orquesta_main.WORKFLOW_COMMANDS:
                self.assertEqual(module, "cmd_" + name.replace("-", "_"))
        self.assertEqual(orquesta_main.LEGACY_NAMES, LEGACY)

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = orquesta_main.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_every_legacy_name_points_to_its_new_command(self):
        for old, new in LEGACY.items():
            with self.subTest(old=old):
                code, out, err = self.run_main([old])
                self.assertEqual(code, 64)
                self.assertEqual(out, "")
                self.assertEqual(
                    err.splitlines()[0], "orquesta: unknown command '%s'; in 2.0 it is 'orquesta %s'" % (old, new)
                )

    def test_a_name_that_is_not_a_command_gets_no_suggestion(self):
        code, out, err = self.run_main(["frobnicate"])
        self.assertEqual(code, 64)
        self.assertEqual(err.splitlines()[0], "orquesta: unknown command 'frobnicate'")


class LauncherTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"

    def plugin_version(self):
        with open(os.path.join(PLUGIN, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            return json.load(handle)["version"]

    def write_command(self, source, name="cmd_task.py"):
        self.copy_plugin()
        write_file(os.path.join(self.plugin_root, "lib", name), source)

    def test_version(self):
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("--version", via=via)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "orquesta %s\n" % self.plugin_version())
                self.assertEqual(result.stderr, "")

    def test_the_version_is_unknown_without_a_usable_manifest(self):
        self.copy_plugin()
        manifest = os.path.join(self.plugin_root, ".claude-plugin", "plugin.json")
        contents = {"missing": None, "malformed": "{not json", "without version": "{}", "not an object": "[1]"}
        for label, text in contents.items():
            for via in VIAS:
                with self.subTest(manifest=label, via=via):
                    if text is None:
                        if os.path.exists(manifest):
                            os.remove(manifest)
                    else:
                        write_file(manifest, text)
                    result = self.run_orquesta("--version", via=via)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "orquesta unknown\n")

    def test_help_lists_every_command_and_exits_with_zero(self):
        for via in VIAS:
            for args in ((), ("-h",), ("--help",)):
                with self.subTest(via=via, args=args):
                    result = self.run_orquesta(*args, via=via)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(result.stdout.splitlines()[0], USAGE_LINE)
                    self.assertEqual(listed_commands(result.stdout), list(COMMANDS.items()))

    def test_an_unknown_command_exits_with_64_and_prints_the_usage(self):
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("frobnicate", via=via)
                self.assertEqual(result.returncode, 64)
                self.assertEqual(result.stdout, "")
                lines = result.stderr.splitlines()
                self.assertEqual(lines[0], "orquesta: unknown command 'frobnicate'")
                self.assertEqual(lines[1], USAGE_LINE)
                self.assertEqual(listed_commands(result.stderr), list(COMMANDS.items()))

    def test_a_1x_name_suggests_the_new_command(self):
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("espera-ci", "12", via=via)
                self.assertEqual(result.returncode, 64)
                expected = "orquesta: unknown command 'espera-ci'; in 2.0 it is 'orquesta wait-ci'"
                self.assertEqual(result.stderr.splitlines()[0], expected)

    def test_a_command_without_its_module_exits_with_70(self):
        self.copy_plugin()
        for name in COMMANDS:
            with self.subTest(command=name):
                result = self.run_orquesta(name, "--help")
                self.assertEqual(result.returncode, 70)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "orquesta: %s is not available in this installation\n" % name)

    def test_a_missing_command_is_not_loaded_from_pythonpath(self):
        self.copy_plugin()
        external = os.path.join(self.tmp, "external lib")
        write_file(os.path.join(external, "cmd_task.py"), "raise AssertionError('external command loaded')\n")
        result = self.run_orquesta("task", env_extra={"PYTHONPATH": external})
        self.assertEqual((result.returncode, result.stdout), (70, ""))
        self.assertEqual(result.stderr, "orquesta: task is not available in this installation\n")

    def test_arguments_arrive_intact_and_the_exit_code_is_the_one_of_the_command(self):
        self.write_command(ECHO_COMMAND)
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("task", *ARGUMENTS, via=via)
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(json.loads(result.stdout), ARGUMENTS)
                self.assertEqual(result.stderr, "")

    def test_the_output_has_no_carriage_returns(self):
        self.write_command(ECHO_COMMAND)
        for via in VIAS:
            for args in (("--help",), ("--version",), ("frobnicate",), ("task", "one", "two")):
                with self.subTest(via=via, args=args):
                    result = self.run_orquesta(*args, via=via)
                    self.assertNotIn("\r", result.stdout)
                    self.assertNotIn("\r", result.stderr)

    def test_a_keyboard_interrupt_exits_with_130_and_no_traceback(self):
        self.write_command("def main(argv):\n    raise KeyboardInterrupt\n")
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("task", via=via)
                self.assertEqual(result.returncode, 130)
                self.assertEqual(result.stderr, "")

    def test_a_command_that_returns_nothing_exits_with_zero(self):
        self.write_command("def main(argv):\n    print('ran')\n")
        result = self.run_orquesta("task")
        self.assertEqual((result.returncode, result.stdout), (0, "ran\n"))

    def test_a_missing_import_inside_a_command_is_a_failure_not_an_unavailable_command(self):
        self.write_command("import module_that_does_not_exist\n")
        result = self.run_orquesta("task")
        self.assertEqual(result.returncode, 1)
        self.assertIn("module_that_does_not_exist", result.stderr)

    def test_orquesta_python_beats_the_search(self):
        self.fake("python3", FAKE_PYTHON)
        name = "preferred_python"
        self.fake(name, "if ARGV[:1] != ['-c']:\n    print('PREFERRED INTERPRETER')\n")
        posix = os.path.join(self.bin, name)
        if IS_WINDOWS:
            script = shell_quote((posix + ".py").replace("\\", "/"))
            interpreter = shell_quote(sys.executable.replace("\\", "/"))
            write_file(posix, f'#!/bin/sh\nexec {interpreter} {script} "$@"\n')
        for via in VIAS:
            with self.subTest(via=via):
                if via and not find_shell(via):
                    continue
                before = len(self.fake_calls(name))
                override = posix + ".cmd" if IS_WINDOWS and via is None else posix
                if IS_WINDOWS and via:
                    override = override.replace("\\", "/")
                result = self.run_orquesta("--version", via=via, env_extra={"ORQUESTA_PYTHON": override})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), ["PREFERRED INTERPRETER"])
                probe, launch = self.fake_calls(name)[before:]
                self.assertEqual(probe["argv"][0], "-c")
                self.assertEqual(launch["argv"][-1], "--version")
        self.assertEqual(self.fake_calls("python3"), [])

    @unittest.skipIf(IS_WINDOWS, "the search order of the cmd launcher is different")
    def test_without_orquesta_python_the_first_python3_in_the_path_is_used(self):
        self.fake("python3", FAKE_PYTHON)
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("--version", via=via)
                self.assertEqual(result.returncode, 99)
                self.assertIn("WRONG INTERPRETER", result.stdout)

    @unittest.skipIf(IS_WINDOWS, "needs a POSIX shell script as the fake interpreter")
    def test_a_python3_from_a_windowsapps_directory_is_skipped(self):
        wrong = "#!/bin/sh\ncase \"$1\" in -c) exit 0 ;; esac\necho WRONG INTERPRETER\nexit 99\n"
        apps = os.path.join(self.tmp, "WindowsApps")
        os.chmod(write_file(os.path.join(apps, "python3"), wrong), 0o755)
        working = "#!/bin/sh\nexec %s \"$@\"\n" % shell_quote(sys.executable)
        os.chmod(write_file(os.path.join(self.bin, "python3"), working), 0o755)
        self.fake("python", FAKE_PYTHON)
        path = os.pathsep.join([apps, self.bin, self.env["PATH"]])
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("--version", via=via, env_extra={"PATH": path})
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stdout, "orquesta %s\n" % self.plugin_version())
        self.assertEqual(self.fake_calls("python"), [])

    def test_bash_finds_the_launcher_by_name_from_another_directory(self):
        bash = find_shell("bash")
        if not bash:
            self.skipTest("bash not found")
        bin_dir = os.path.join(PLUGIN, "bin").replace("\\", "/")
        env = {**self.env, "BASH_ENV": "", "PATH": bin_dir + os.pathsep + self.env["PATH"]}
        result = subprocess.run(
            [bash, "orquesta", "--version"], cwd=self.tmp, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "orquesta %s\n" % self.plugin_version())

    @unittest.skipIf(IS_WINDOWS, "the cmd launcher needs where.exe and cmd.exe in the path")
    def test_without_any_python_it_exits_with_127(self):
        bare = os.path.join(self.tmp, "bare")
        os.makedirs(bare)
        for tool in ("uname", "dirname"):
            os.symlink(shutil.which(tool), os.path.join(bare, tool))
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("--version", via=via, env_extra={"PATH": bare})
                self.assertEqual(result.returncode, 127)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "orquesta: Python 3.8+ not found (set ORQUESTA_PYTHON)\n")

    @unittest.skipIf(IS_WINDOWS, "symlinks need privileges on Windows")
    def test_the_launcher_finds_its_files_through_symlinks_and_from_any_directory(self):
        launcher = os.path.join(PLUGIN, "bin", "orquesta")
        links = os.path.join(self.tmp, "links")
        os.makedirs(links)
        absolute = os.path.join(links, "absolute")
        os.symlink(launcher, absolute)
        relative = os.path.join(links, "relative")
        os.symlink(os.path.relpath(launcher, links), relative)
        chained = os.path.join(links, "chained")
        os.symlink("absolute", chained)
        invocations = (
            ([absolute, "--version"], self.tmp),
            ([relative, "--version"], self.tmp),
            ([chained, "--version"], self.tmp),
            (["sh", "orquesta", "--version"], os.path.join(PLUGIN, "bin")),
            (["./orquesta", "--version"], os.path.join(PLUGIN, "bin")),
        )
        for command, cwd in invocations:
            with self.subTest(command=command):
                result = subprocess.run(
                    command, cwd=cwd, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "orquesta %s\n" % self.plugin_version())

    @unittest.skipIf(IS_WINDOWS, "a batch file is not called with spaces in its path and in its arguments")
    def test_the_plugin_can_live_in_a_directory_with_spaces(self):
        self.copy_plugin()
        spaced = os.path.join(self.tmp, "a directory", "with spaces")
        os.makedirs(os.path.dirname(spaced))
        shutil.move(self.plugin_root, spaced)
        self.plugin_root = spaced
        write_file(os.path.join(spaced, "lib", "cmd_task.py"), ECHO_COMMAND)
        for via in VIAS:
            with self.subTest(via=via):
                result = self.run_orquesta("task", "one two", via=via)
                self.assertEqual((result.returncode, json.loads(result.stdout)), (3, ["one two"]))

    def test_the_launcher_files_have_the_right_line_endings(self):
        with open(os.path.join(PLUGIN, "bin", "orquesta"), "rb") as handle:
            posix = handle.read()
        self.assertTrue(posix.startswith(b"#!/bin/sh\n"))
        self.assertNotIn(b"\r", posix)
        with open(os.path.join(PLUGIN, "bin", "orquesta.cmd"), "rb") as handle:
            batch = handle.read()
        self.assertTrue(batch.startswith(b"@echo off\r\n"))
        self.assertEqual(batch.replace(b"\r\n", b"").count(b"\n"), 0)
        self.assertEqual(batch.count(b"\r"), batch.count(b"\r\n"))
        batch.decode("ascii")

    def test_there_is_no_powershell_launcher(self):
        # PowerShell would pick it over the .cmd and the default execution policy would refuse it
        self.assertEqual([name for name in os.listdir(os.path.join(PLUGIN, "bin")) if name.endswith(".ps1")], [])

    @unittest.skipIf(IS_WINDOWS, "the executable bit does not exist on Windows")
    def test_the_posix_launcher_is_executable(self):
        self.assertTrue(os.access(os.path.join(PLUGIN, "bin", "orquesta"), os.X_OK))


if __name__ == "__main__":
    unittest.main()
