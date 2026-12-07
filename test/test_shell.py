import os
import subprocess
from pathlib import Path
from unittest import skipIf

from support import IS_WINDOWS, PLUGIN, OrquestaTestCase, find_shell


@skipIf(IS_WINDOWS, "bash and zsh terminal setup on POSIX")
class ShellTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        account = Path(self.home) / ".claude-test account"
        self.stable = account / "orquesta"
        self.env.update(CLAUDE_CONFIG_DIR=str(account), ORQUESTA_SHELL_RC=str(Path(self.home) / ".zshrc"))
        result = self.run_orquesta("configure", "--no-explore")
        self.assertEqual(result.returncode, 0, result.stderr)

    def shell(self, name, command, *args, **options):
        executable = find_shell(name)
        if not executable:
            self.skipTest(name + " not found")
        return subprocess.run(
            [executable, "-c", command, name, *map(str, args)], cwd=self.tmp,
            env={**self.env, **options}, capture_output=True, encoding="utf-8", timeout=15,
        )

    def test_sh_sets_directory_and_prepends_bin_once_in_bash_and_zsh(self):
        script = self.stable / "shell" / "orquesta.sh"
        for shell in ("bash", "zsh"):
            with self.subTest(shell=shell):
                result = self.shell(
                    shell, '. "$1"; . "$1"; command -v orquesta; printf "%s\\n" "$ORQUESTA_DIR" "$PATH"; '
                    'type tarea >/dev/null 2>&1; test $? -ne 0', script,
                    CDPATH=str(Path(PLUGIN).parent),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                command, directory, path = result.stdout.splitlines()
                self.assertEqual(directory, str(self.stable))
                self.assertEqual(command, str(self.stable / "bin" / "orquesta"))
                self.assertEqual(path.split(os.pathsep).count(str(self.stable / "bin")), 1)
                self.assertEqual(path.split(os.pathsep)[0], str(self.stable / "bin"))

    def test_sh_respects_predefined_orquesta_dir(self):
        override = Path(self.tmp) / "override path"
        result = self.shell("bash", '. "$1"; printf "%s\\n" "$PATH"',
                            self.stable / "shell" / "orquesta.sh", ORQUESTA_DIR=str(override))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(os.pathsep)[0], str(override / "bin"))

    def test_sh_moves_an_existing_bin_to_the_front(self):
        bin_dir = str(self.stable / "bin")
        original = self.env["PATH"] + os.pathsep + bin_dir
        for shell in ("bash", "zsh"):
            with self.subTest(shell=shell):
                result = self.shell(shell, '. "$1"; printf "%s\\n" "$PATH"',
                                    self.stable / "shell" / "orquesta.sh", PATH=original)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.rstrip("\n"), bin_dir + os.pathsep + self.env["PATH"])

    def test_legacy_zsh_loads_shell_and_all_old_names_explain_replacement(self):
        script = self.stable / "shell" / "orquesta.zsh"
        result = self.shell("zsh", '. "$1"; command -v orquesta', script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.stable / "bin" / "orquesta"))
        for old, new in (
            ("tarea", "task"), ("tareas", "tasks"), ("cuota", "quota"), ("formatos", "formats"),
            ("limpiar", "clean"), ("gasto", "tokens"), ("memoria", "memory"), ("metricas", "metrics"),
            ("espera_ci", "wait-ci"),
        ):
            with self.subTest(old=old):
                result = self.shell("zsh", 'set -e; . "$1"; "$2" x', script, old)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn(f"'{old}' is now 'orquesta {new}'", result.stderr)
                if old == "tarea":
                    self.assertIn("--account instead of -c", result.stderr)
                    self.assertIn("'orquesta handoff' instead of --traspasar", result.stderr)

    def test_legacy_handoff_forms_show_the_migration_notice_without_launching_claude(self):
        self.fake("claude")
        script = self.stable / "shell" / "orquesta.zsh"
        for args in ((), ("task-one",), ("task-one", "-c", "second"),
                     ("task-one", "extra"), ("task-one", "-c")):
            with self.subTest(args=args):
                result = self.shell("zsh", '. "$1"; shift; tarea --traspasar "$@"', script, *args)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("'orquesta handoff' instead of --traspasar", result.stderr)
        self.assertEqual(self.fake_calls("claude"), [])
