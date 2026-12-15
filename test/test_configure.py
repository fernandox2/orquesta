import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from unittest import skipIf, skipUnless

from support import IS_WINDOWS, PLUGIN, OrquestaTestCase, write_file


class ConfigureTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.account = Path(self.home) / ".claude-spaced account"
        self.stable = self.account / "orquesta"
        self.account.mkdir()
        self.rc = Path(self.home) / "test.zshrc"
        self.env["CLAUDE_CONFIG_DIR"] = str(self.account)
        self.env["ORQUESTA_SHELL_RC"] = str(self.rc)
        self.env["ORQUESTA_PYTHON"] = sys.executable
        self.settings = self.account / "settings.json"
        self.backup = self.account / "settings.json.orquesta.bak"
        self.explore = self.account / "agents" / "Explore.md"
        self.source_explore = Path(PLUGIN) / "extras" / "Explore.md"
        self.statusline = f'"{(self.stable / "bin" / "orquesta").as_posix()}" statusline'
        if IS_WINDOWS:
            import winreg

            self.registry_key = "Software\\OrquestaTests-" + Path(self.tmp).name
            self.env["ORQUESTA_TEST_REGISTRY_KEY"] = self.registry_key

            def remove_test_key():
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.registry_key)
                except FileNotFoundError:
                    pass

            self.addCleanup(remove_test_key)

    def configure(self, *args):
        result = self.run_orquesta("configure", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def config(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def snapshot(self):
        return {
            path: path.read_bytes()
            for path in list(self.account.rglob("*")) + [self.rc, Path(self.env["GIT_CONFIG_GLOBAL"])]
            if path.is_file()
        }

    def changed_parts(self, before):
        parts = {
            self.settings: "settings",
            self.explore: "explore",
            self.rc: "rc",
            Path(self.env["GIT_CONFIG_GLOBAL"]): "git",
            self.account / "orquesta-levels": "level",
        }
        after = self.snapshot()
        return {
            parts.get(path, "stable" if self.stable in path.parents else str(path))
            for path in set(before) | set(after)
            if before.get(path) != after.get(path)
        }

    def test_without_a_selection_nothing_changes_and_the_options_are_listed(self):
        write_file(self.settings, json.dumps({"language": "spanish"}))
        before = self.snapshot()
        for args in ((), ("--dry-run",), ("--no-explore",)):
            with self.subTest(args=args):
                output = self.configure(*args)
                self.assertIn("No changes selected", output)
                for option in ("--statusline", "--explore", "--subagent-model", "--terminal", "--all",
                               "--auto-cleanup"):
                    self.assertIn(f"\n{option}: ", output)
                self.assertIn("Claude Code language: spanish", output)
                self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.stable.exists())

    def test_each_option_changes_only_its_own_part(self):
        for option, expected in (
            ("--statusline", {"settings", "stable", "level"}),
            ("--explore", {"explore", "stable", "level"}),
            ("--subagent-model", {"settings", "stable", "level"}),
            ("--terminal", {"stable", "level"} | (set() if IS_WINDOWS else {"rc"})),
            ("--auto-cleanup", {"git"}),
        ):
            with self.subTest(option=option):
                self.account = Path(self.home) / f".claude{option}"
                self.account.mkdir()
                self.env["CLAUDE_CONFIG_DIR"] = str(self.account)
                self.stable = self.account / "orquesta"
                self.settings = self.account / "settings.json"
                self.explore = self.account / "agents" / "Explore.md"
                if self.rc.exists():
                    self.rc.unlink()
                before = self.snapshot()
                self.configure(option)
                self.assertEqual(self.changed_parts(before), expected)
                if option == "--statusline":
                    self.assertEqual(list(self.config()), ["statusLine"])
                if option == "--subagent-model":
                    self.assertEqual(list(self.config()), ["env"])
                    self.assertEqual([path.name for path in self.stable.iterdir()], ["estado.json"])
                if "level" in expected:
                    self.assertEqual((self.account / "orquesta-levels").read_text(encoding="utf-8"), "default\n")

    def test_no_explore_is_deprecated(self):
        notice = "Notice: --no-explore is deprecated; Explore is only installed with --explore or --all"
        for args in (("--no-explore",), ("--all", "--no-explore")):
            with self.subTest(args=args):
                self.assertIn(notice, self.configure(*args))
        self.assertFalse(self.explore.exists())
        self.assertEqual(self.config()["statusLine"]["command"], self.statusline)

    def test_install_dry_run_idempotence_and_version(self):
        before = self.snapshot()
        output = self.configure("--all", "--dry-run", "--auto-cleanup")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.settings.exists())
        for expected in ("Dry run", "Would apply: Stable copy created", "Would apply: Explore copied",
                         "Would apply: settings.json: Orquesta status line",
                         "Would apply: settings.json: subagents without a model use Sonnet (CLAUDE_CODE_SUBAGENT_MODEL)",
                         "orquesta.cleanup true"):
            self.assertIn(expected, output)

        output = self.configure("--all")
        self.assertIn("language: not set", output)
        self.assertIn("/config", output)
        self.assertIn('"language": "spanish"', output)
        self.assertEqual(self.config(), {
            "statusLine": {"type": "command", "command": self.statusline},
            "env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"},
        })
        self.assertEqual(list(self.config()), ["statusLine", "env"])
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.explore.read_bytes(), self.source_explore.read_bytes())
        self.assertFalse(self.explore.is_symlink())
        state = json.loads((self.stable / "estado.json").read_text(encoding="utf-8"))
        self.assertEqual(state["explore_sha256"], hashlib.sha256(self.source_explore.read_bytes()).hexdigest())
        self.assertEqual(state["subagent_model"], "sonnet")
        shipped = {
            "bin": {"orquesta", "orquesta.cmd", "orquesta-barra"},
            "lib": {path.name for path in (Path(PLUGIN) / "lib").glob("*.py")},
            "shell": {path.name for path in (Path(PLUGIN) / "shell").iterdir()},
            ".claude-plugin": {"plugin.json"},
        }
        for directory, names in shipped.items():
            self.assertTrue(names <= {path.name for path in (self.stable / directory).iterdir()})
            if directory == "bin":
                self.assertEqual(names, {path.name for path in (self.stable / directory).iterdir()})
            for name in names:
                source = Path(PLUGIN) / directory / name
                if source.is_file():
                    self.assertEqual((self.stable / directory / name).read_bytes(), source.read_bytes())
        if not IS_WINDOWS:
            for launcher in ("orquesta", "orquesta-barra"):
                self.assertTrue(os.access(self.stable / "bin" / launcher, os.X_OK))
        launcher = "orquesta.cmd" if IS_WINDOWS else "orquesta"
        result = subprocess.run(
            [str(self.stable / "bin" / launcher), "--version"],
            env=self.env, capture_output=True, encoding="utf-8", timeout=15,
        )
        version = json.loads((Path(PLUGIN) / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"orquesta {version}\n")
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.cleanup", check=False), "")
        first = self.snapshot()
        self.assertIn("No changes", self.configure("--all"))
        self.assertEqual(first, self.snapshot())

    def test_auto_cleanup_and_legacy_git_config(self):
        self.git("config", "--global", "orquesta.limpieza", "true")
        self.assertNotIn("set global orquesta.cleanup", self.configure("--auto-cleanup"))
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.cleanup", check=False), "")
        self.git("config", "--global", "--unset", "orquesta.limpieza")
        self.assertIn("orquesta.cleanup true", self.configure("--auto-cleanup"))
        self.assertEqual(self.git("config", "--global", "--type=bool", "--get", "orquesta.cleanup"), "true")
        self.assertIn("No changes", self.configure("--auto-cleanup"))

    def test_configure_runs_from_the_stable_copy(self):
        self.configure("--all", "--no-explore")
        self.plugin_root = self.stable
        before = self.snapshot()
        self.assertIn("Explore copied", self.configure("--all", "--dry-run"))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("Explore copied", self.configure("--all"))
        self.assertEqual(self.explore.read_bytes(), self.source_explore.read_bytes())
        self.assertIn("No changes", self.configure("--all"))

    def test_settings_with_bom_are_read_and_backed_up(self):
        original = b'\xef\xbb\xbf{"language":"spanish"}'
        self.settings.write_bytes(original)
        self.assertIn("Claude Code language: spanish", self.configure("--all", "--dry-run"))
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertIn("Claude Code language: spanish", self.configure("--all"))
        self.assertEqual(self.config()["language"], "spanish")
        self.assertEqual(self.backup.read_bytes(), original)

    def test_language_hint_is_printed_only_when_no_language_is_set(self):
        self.settings.write_text(json.dumps({"language": "Español"}), encoding="utf-8")
        output = self.configure("--dry-run")
        self.assertIn("Claude Code language: Español", output)
        self.assertNotIn("Set it with /config", output)
        self.settings.write_text(json.dumps({}), encoding="utf-8")
        output = self.configure("--dry-run")
        self.assertIn("Claude Code language: not set", output)
        self.assertIn("Set it with /config", output)

    def test_removing_warns_about_custom_statusline_wrappers(self):
        self.configure("--all")
        for command in (
            'wrapper orquesta-barra --custom',
            f'wrapper "{(self.stable / "bin" / "orquesta").as_posix()}" statusline',
        ):
            with self.subTest(command=command):
                settings = {"statusLine": {"type": "command", "command": command}}
                write_file(self.settings, json.dumps(settings))
                self.assertIn("Notice: The custom status line command will stop working",
                              self.configure("--remove", "--dry-run"))
                self.assertEqual(self.config(), settings)
        self.assertIn("Notice: The custom status line command will stop working", self.configure("--remove"))
        self.assertEqual(self.config(), settings)

    def test_statusline_default_label_weekday_and_v1_history(self):
        del self.env["CLAUDE_CONFIG_DIR"]
        account = Path(self.home) / ".claude"
        account.mkdir()
        windows = {
            "five_hour": {"used_percentage": 10},
            "seven_day": {"used_percentage": 30, "resets_at": datetime(2030, 1, 5, 23).timestamp()},
        }
        result = self.run_orquesta("statusline", input=json.dumps({"rate_limits": windows}))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, "default │ 5h 10% · 7d 30% ↻Sat 23:00\n")
        history = Path(self.env["ORQUESTA_DATA"]) / "cuota.jsonl"
        self.assertEqual(json.loads(history.read_text(encoding="utf-8"))["cuenta"], "cuenta1")
        result = self.run_orquesta("statusline", input='{"rate_limits":{}}')
        self.assertEqual(result.stdout, "default │ quota ?\n")

    def test_custom_settings_language_explore_and_explicit_statusline(self):
        original = {
            "permissions": {"allow": ["Bash(ls:*)"]},
            "model": "sonnet",
            "statusLine": {"type": "command", "command": "ccusage statusline"},
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo done"}]}]},
            "env": {"GREETING": "canción", "CLAUDE_CODE_SUBAGENT_MODEL": "inherit"},
            "language": "spanish",
        }
        write_file(self.settings, json.dumps(original, ensure_ascii=False) + "\n")
        before = self.settings.read_bytes()
        write_file(self.explore, "user's Explore\n")
        output = self.configure("--all")
        for expected in ("custom status line", "custom Explore", "language: spanish"):
            self.assertIn(expected, output)
        self.assertEqual(self.explore.read_text(encoding="utf-8"), "user's Explore\n")
        self.assertEqual(list(self.config())[:len(original)], list(original))
        self.assertEqual(self.config(), original)
        self.assertIn("canción", self.settings.read_text(encoding="utf-8"))
        self.assertFalse(self.backup.exists())
        self.configure("--all")
        self.assertEqual(self.settings.read_bytes(), before)

        replacement = "settings.json: Orquesta status line, replacing the custom one"
        self.assertIn(f"Would apply: {replacement}", self.configure("--statusline", "--dry-run"))
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertIn(replacement, self.configure("--statusline"))
        self.assertEqual(self.config()["statusLine"]["command"], self.statusline)
        self.assertEqual(self.backup.read_bytes(), before)
        self.configure("--remove")
        self.assertEqual(self.explore.read_text(encoding="utf-8"), "user's Explore\n")
        del original["statusLine"]
        self.assertEqual(self.config(), original)

    def state(self):
        return json.loads((self.stable / "estado.json").read_text(encoding="utf-8"))

    def test_existing_subagent_model_is_neither_changed_nor_removed(self):
        write_file(self.settings, json.dumps({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "opus"}}))
        self.assertNotIn("subagents without a model", self.configure("--all"))
        self.assertEqual(self.config()["env"], {"CLAUDE_CODE_SUBAGENT_MODEL": "opus"})
        self.assertNotIn("subagent_model", self.state())
        self.configure("--remove")
        self.assertEqual(self.config(), {"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "opus"}})

    def test_subagent_model_is_removed_with_other_env_keys_kept(self):
        write_file(self.settings, json.dumps({"env": {"GREETING": "hola"}}))
        self.configure("--all")
        self.assertEqual(self.config()["env"], {"GREETING": "hola","CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"})
        output = self.configure("--remove")
        self.assertIn("settings.json: CLAUDE_CODE_SUBAGENT_MODEL removed", output)
        self.assertEqual(self.config(), {"env": {"GREETING": "hola"}})

    def test_edited_subagent_model_survives_remove(self):
        self.configure("--all")
        settings = self.config()
        settings["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] = "haiku"
        write_file(self.settings, json.dumps(settings))
        self.configure("--remove")
        self.assertEqual(self.config(), {"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "haiku"}})

    def test_subagent_model_in_the_process_environment_prevents_the_change(self):
        result = self.run_orquesta("configure", "--all", env_extra={"CLAUDE_CODE_SUBAGENT_MODEL": "haiku"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("env", self.config())
        self.assertNotIn("subagent_model", self.state())

    def test_subagent_model_remove_dry_run_changes_nothing(self):
        self.configure("--all")
        before = self.snapshot()
        output = self.configure("--remove", "--dry-run")
        self.assertIn("Would apply: settings.json: CLAUDE_CODE_SUBAGENT_MODEL removed", output)
        self.assertEqual(self.snapshot(), before)

    def test_subagent_model_with_unexpected_env_structure_is_reported(self):
        write_file(self.settings, json.dumps({"env": ["not", "an", "object"]}))
        output = self.configure("--all")
        self.assertIn("has an unexpected structure", output)
        self.assertEqual(self.config()["env"], ["not", "an", "object"])

    def test_compact_window_is_written_and_removed_only_when_configure_set_it(self):
        write_file(self.settings, json.dumps({"language": "spanish"}))
        before = self.snapshot()
        preview = self.configure("--compact-window", "200000", "--dry-run")
        self.assertIn("Would apply: settings.json: autoCompactWindow set to 200000", preview)
        self.assertEqual(self.snapshot(), before)
        self.configure("--compact-window", "100000")
        self.assertEqual(self.config(), {"language": "spanish", "autoCompactWindow": 100000})
        self.assertEqual(self.state()["compact_window"], 100000)
        self.configure("--subagent-model")
        self.assertEqual(self.config()["autoCompactWindow"], 100000)
        self.configure("--remove")
        self.assertEqual(self.config(), {"language": "spanish"})

    def test_compact_window_names_models_whose_own_window_takes_precedence(self):
        models = {"claude-opus-5-5": {"effortLevel": "xhigh", "autoCompactWindow": "auto"},
                  "claude-sonnet-5-5": {"autoCompactWindow": 200000}, "claude-haiku-5-5": {"effortLevel": "low"}}
        write_file(self.settings, json.dumps({"modelSettings": models}))
        for _ in range(2):
            output = self.configure("--compact-window", "200000")
            self.assertIn("takes precedence: claude-opus-5-5 (auto).", output)
            self.assertNotIn("claude-sonnet-5-5", output)
            self.assertNotIn("claude-haiku-5-5", output)
        self.assertEqual(self.config(), {"modelSettings": models, "autoCompactWindow": 200000})
        self.assertNotIn("claude-opus-5-5", self.configure("--compact-window", "off"))

    def test_compact_window_is_written_beside_model_settings_that_are_not_an_object(self):
        for models in (["claude-opus-5-5"], "auto"):
            with self.subTest(models=models):
                write_file(self.settings, json.dumps({"modelSettings": models}))
                output = self.configure("--compact-window", "200000")
                self.assertNotIn("unexpected structure", output)
                self.assertNotIn("takes precedence", output)
                self.assertEqual(self.config(), {"modelSettings": models, "autoCompactWindow": 200000})

    def test_compact_window_off_removes_the_key(self):
        write_file(self.settings, json.dumps({"autoCompactWindow": 300000}))
        self.assertIn("autoCompactWindow removed", self.configure("--compact-window", "off"))
        self.assertEqual(self.config(), {})
        self.assertIn("No changes", self.configure("--compact-window", "off"))

    def test_compact_window_set_by_the_user_survives_remove(self):
        write_file(self.settings, json.dumps({"autoCompactWindow": 200000}))
        self.assertIn("No changes", self.configure("--compact-window", "200000"))
        self.configure("--remove")
        self.assertEqual(self.config(), {"autoCompactWindow": 200000})
        self.configure("--compact-window", "150000")
        write_file(self.settings, json.dumps({"autoCompactWindow": 250000}))
        self.configure("--remove")
        self.assertEqual(self.config(), {"autoCompactWindow": 250000})

    def test_compact_window_rejects_invalid_values(self):
        before = self.snapshot()
        for args in (("--compact-window",), ("--compact-window", "99999"), ("--compact-window", "1e6"),
                     ("--compact-window", "--dry-run"), ("--remove", "--compact-window", "off")):
            with self.subTest(args=args):
                result = self.run_orquesta("configure", *args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("orquesta configure:", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_remove_dry_run_then_remove(self):
        self.configure("--all", "--auto-cleanup")
        before = self.snapshot()
        self.assertIn("Would apply: Stable copy removed", self.configure("--remove", "--dry-run"))
        self.assertEqual(self.snapshot(), before)
        output = self.configure("--remove")
        self.assertFalse(self.stable.exists())
        self.assertFalse(self.explore.exists())
        self.assertEqual(self.config(), {})
        self.assertIn("git config --global --unset orquesta.cleanup", output)
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.cleanup"), "true")
        self.assertIn("No changes", self.configure("--remove"))

    def test_skip_explore_and_usage_errors(self):
        self.configure("--all", "--no-explore")
        self.assertFalse(self.explore.exists())
        for args in (("--invalid",), ("--remove", "--statusline")):
            result = self.run_orquesta("configure", *args)
            self.assertEqual(result.returncode, 2)
            self.assertIn("orquesta configure:", result.stderr)

    @skipIf(IS_WINDOWS, "POSIX shell startup files")
    def test_shell_rc_adds_new_line_idempotently_and_removes_both_forms(self):
        original = "# My shell\nexport FOO=1\n"
        script = self.stable / "shell" / "orquesta.sh"
        old = self.stable / "shell" / "orquesta.zsh"
        legacy = f'[ -f "{old}" ] && source "{old}"'
        new = f'[ -f "{script}" ] && . "{script}"'
        write_file(self.rc, original)
        self.configure("--all")
        self.assertEqual(self.rc.read_text(encoding="utf-8"), f"{original}\n{new}\n")
        self.configure("--all")
        self.assertEqual(self.rc.read_text(encoding="utf-8"), f"{original}\n{new}\n")
        write_file(self.rc, f"{original}\n{legacy}\n{new}\n")
        self.configure("--remove")
        self.assertEqual(self.rc.read_text(encoding="utf-8"), original)
        write_file(self.rc, f"{original}\n{legacy}\n")
        self.configure("--all")
        self.assertEqual(self.rc.read_text(encoding="utf-8"), f"{original}\n{legacy}\n")

    @skipIf(IS_WINDOWS, "POSIX shell startup files and file symlinks")
    def test_legacy_explore_link_barra_estado_and_stale_shell_rc(self):
        old_explore = Path(write_file(Path(self.tmp) / "old" / "orquesta" / "agents" / "Explore.md", "old copy\n"))
        self.explore.parent.mkdir()
        self.explore.symlink_to(old_explore)
        write_file(self.settings, json.dumps({"statusLine": {
            "type": "command", "command": '"$HOME/claude/orquesta/bin/barra-estado"'
        }}))
        write_file(self.rc, '# Old shell\n[ -f "$HOME/claude/orquesta/shell/orquesta.zsh" ] && '
                            'source "$HOME/claude/orquesta/shell/orquesta.zsh"\nexport FOO=1\n')
        self.configure("--all")
        self.assertFalse(self.explore.is_symlink())
        self.assertEqual(self.explore.read_bytes(), self.source_explore.read_bytes())
        self.assertEqual(old_explore.read_text(encoding="utf-8"), "old copy\n")
        self.assertEqual(self.config()["statusLine"]["command"], self.statusline)
        script = self.stable / "shell" / "orquesta.sh"
        self.assertEqual(self.rc.read_text(encoding="utf-8"),
                         f'# Old shell\n[ -f "{script}" ] && . "{script}"\nexport FOO=1\n')
        self.configure("--remove")
        self.assertFalse(self.explore.exists())

    @skipIf(IS_WINDOWS, "POSIX shell startup files")
    def test_shell_defaults_override_alias_and_other_live_source(self):
        legacy = Path(write_file(Path(self.tmp) / "other" / "orquesta" / "shell" / "orquesta.zsh", "# existing\n"))
        line = f'source "{legacy}"\n'
        write_file(self.rc, line)
        self.env["ORQUESTA_ZSHRC"] = str(Path(self.home) / "alias.zshrc")
        self.configure("--all")
        self.assertEqual(self.rc.read_text(encoding="utf-8"), line)
        self.assertFalse(Path(self.env["ORQUESTA_ZSHRC"]).exists())

        del self.env["ORQUESTA_SHELL_RC"]
        self.configure("--all")
        rc = Path(self.env.pop("ORQUESTA_ZSHRC"))
        self.assertIn("/orquesta/shell/orquesta.sh", rc.read_text(encoding="utf-8"))

        for shell, startup in (("zsh", ".zshrc"), ("bash", ".bash_profile" if sys.platform == "darwin" else ".bashrc")):
            with self.subTest(shell=shell):
                self.env["SHELL"] = "/bin/" + shell
                self.configure("--all")
                self.assertIn("/orquesta/shell/orquesta.sh", (Path(self.home) / startup).read_text(encoding="utf-8"))

    @skipUnless(IS_WINDOWS, "Windows user PATH registry")
    def test_windows_path_and_git_bash_statusline(self):
        import winreg

        write_file(self.rc, "# untouched\n")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.registry_key) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, r"C:\existing")

        def user_path():
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.registry_key) as key:
                return winreg.QueryValueEx(key, "Path")

        original = user_path()
        preview = self.configure("--all", "--dry-run")
        self.assertIn("User PATH: add", preview)
        self.assertNotIn("New terminals can run orquesta", preview)
        self.assertNotIn("User PATH: remove", self.configure("--remove", "--dry-run"))
        self.assertEqual(user_path(), original)
        self.assertIn("New terminals can run orquesta", self.configure("--all"))
        self.assertEqual(user_path(), (original[0] + ";" + str(self.stable / "bin"), original[1]))
        self.assertEqual(self.config()["statusLine"]["command"], self.statusline)
        self.assertNotIn("\\", self.config()["statusLine"]["command"])
        self.assertNotIn("New terminals can run orquesta", self.configure("--all"))
        self.assertNotIn("User PATH: add", self.configure("--all", "--dry-run"))
        self.assertEqual(user_path(), (original[0] + ";" + str(self.stable / "bin"), original[1]))
        self.assertIn("User PATH: remove", self.configure("--remove", "--dry-run"))
        self.assertNotEqual(user_path(), original)
        self.configure("--remove")
        self.assertEqual(user_path(), original)
        self.assertEqual(self.rc.read_text(encoding="utf-8"), "# untouched\n")
