import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from unittest import skipUnless

from support import PLUGIN, ROOT, OrquestaTestCase, find_shell, write_file

TAG = "orquesta--v1.0.0"


@skipUnless(sys.platform == "darwin" or sys.platform.startswith("linux"), "POSIX migration from Orquesta 1.x")
class MigrationTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        ref = f"refs/tags/{TAG}"
        if not self.git("rev-parse", "--verify", ref, cwd=ROOT, check=False):
            self.skipTest(f"{TAG} unavailable")
        archive = subprocess.run(
            ["git", "archive", ref, "plugin"], cwd=ROOT, env=self.env,
            capture_output=True, check=True, timeout=30,
        )
        old = Path(self.tmp) / "v1"
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as plugin:
            plugin.extractall(old, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        self.account = Path(self.home) / ".claude-prueba"
        self.rc = Path(self.home) / ".zshrc"
        self.settings = self.account / "settings.json"
        self.stable = self.account / "orquesta"
        self.explore = self.account / "agents" / "Explore.md"
        self.repo = self.git_repo(os.path.join(self.tmp, "repo"), remote=False)
        self.env.update(CLAUDE_CONFIG_DIR=str(self.account), ORQUESTA_ZSHRC=str(self.rc))
        result = subprocess.run(
            [str(old / "plugin" / "bin" / "orquesta-configurar"), "--barra"], cwd=self.repo, env=self.env,
            capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.legacy = self.read_settings()["statusLine"]["command"]
        self.assertTrue((self.stable / "bin" / "orquesta-cuota").is_file())
        self.assertEqual(self.legacy, f'"{self.stable}/bin/orquesta-barra"')

    def read_settings(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def start(self):
        result = self.run_orquesta(
            "hook", "session-start", input=json.dumps({"source": "startup", "cwd": self.repo}), cwd=self.repo,
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return json.loads(result.stdout or "{}").get("hookSpecificOutput", {}).get("additionalContext", "")

    def snapshot(self):
        return {
            path: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in list(self.account.rglob("*")) + [self.rc]
            if path.is_file()
        }

    def test_migrates_v1_copy_settings_explore_and_shell_once(self):
        original_rc = self.rc.read_bytes()
        settings = self.read_settings()
        settings["statusLine"]["padding"] = 2
        settings["language"] = "spanish"
        write_file(self.settings, json.dumps(settings, ensure_ascii=False) + "\n")
        state_file = self.stable / "estado.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["fixture"] = "preserved"
        write_file(state_file, json.dumps(state) + "\n")
        write_file(self.stable / "memoria-central", "fixture\n")
        write_file(self.stable / "respaldo-memoria" / "fixture", "preserved\n")
        update = self.start()
        self.assertEqual(sum("updated this account to 2.0" in line for line in update.splitlines()), 1)
        self.assertIn("# Orquesta", update)
        self.assertEqual((self.account / "orquesta-levels").read_text(encoding="utf-8"), "legacy\n")

        settings["statusLine"]["command"] = f'"{self.stable}/bin/orquesta" statusline'
        self.assertEqual(self.read_settings(), settings)
        self.assertTrue((self.stable / "bin" / "orquesta").is_file())
        self.assertTrue((self.stable / "bin" / "orquesta-barra").is_file())
        self.assertFalse((self.stable / "bin" / "orquesta-cuota").exists())
        self.assertEqual((self.stable / "memoria-central").read_text(encoding="utf-8"), "fixture\n")
        self.assertEqual((self.stable / "respaldo-memoria" / "fixture").read_text(encoding="utf-8"), "preserved\n")
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(state["fixture"], "preserved")
        self.assertEqual(self.explore.read_bytes(), (Path(PLUGIN) / "extras" / "Explore.md").read_bytes())
        self.assertEqual(state["explore_sha256"], hashlib.sha256(self.explore.read_bytes()).hexdigest())
        self.assertEqual(self.rc.read_bytes(), original_rc)
        result = subprocess.run(
            [str(self.stable / "bin" / "orquesta"), "statusline"],
            input=b'{"model":{"display_name":"Sonnet"}}', cwd=self.repo, env=self.env,
            capture_output=True, timeout=15,
        )
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(result.stdout.decode("utf-8").strip(), "prueba │ Sonnet")

        shell = find_shell("zsh")
        if not shell:
            self.skipTest("zsh not found")
        result = subprocess.run(
            [shell, "-c", '. "$1"; command -v orquesta; tarea x', "zsh", str(self.rc)], cwd=self.repo,
            env=self.env, capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout.strip(), str(self.stable / "bin" / "orquesta"))
        self.assertIn("'tarea' is now 'orquesta task'", result.stderr)
        self.assertIn("--account", result.stderr)
        self.assertIn("orquesta handoff", result.stderr)

        before = self.snapshot()
        self.assertNotIn("updated this account to 2.0", self.start())
        self.assertEqual(self.snapshot(), before)

    def test_failed_mirror_keeps_legacy_statusline_and_next_startup_retries(self):
        libraries = self.stable / "lib"
        mode = libraries.stat().st_mode & 0o777
        libraries.chmod(0o555)
        try:
            if os.access(libraries, os.W_OK):
                self.skipTest("cannot make lib unwritable for this user")
            before = self.settings.read_bytes()
            self.assertNotIn("updated this account to 2.0", self.start())
            result = self.run_orquesta("configure", "--all", cwd=self.repo)
            self.assertEqual(result.returncode, 1,result.stdout + result.stderr)
            self.assertEqual(self.settings.read_bytes(), before)
            self.assertFalse((self.stable / "bin" / "orquesta").exists())
            self.assertFalse(self.settings.with_suffix(".json.orquesta.bak").exists())
            self.assertFalse((self.account / "orquesta-levels").exists())
        finally:
            libraries.chmod(mode)
        self.assertIn("updated this account to 2.0", self.start())
        self.assertEqual((self.account / "orquesta-levels").read_text(encoding="utf-8"), "legacy\n")
        self.assertEqual(self.read_settings()["statusLine"]["command"], f'"{self.stable}/bin/orquesta" statusline')

    def test_hook_migrates_bom_settings_through_symlink_and_keeps_original_backup(self):
        target = Path(self.tmp) / "shared settings.json"
        settings = self.read_settings()
        original = "\ufeff" + json.dumps(settings) + "\n"
        write_file(target, original)
        self.settings.unlink()
        self.settings.symlink_to(target)
        self.assertIn("updated this account to 2.0", self.start())
        self.assertTrue(self.settings.is_symlink())
        settings["statusLine"]["command"] = f'"{self.stable}/bin/orquesta" statusline'
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), settings)
        backup = self.settings.with_suffix(".json.orquesta.bak")
        self.assertEqual(backup.read_bytes(), original.encode("utf-8"))
        self.assertNotIn("updated this account to 2.0", self.start())
        self.assertEqual(backup.read_bytes(), original.encode("utf-8"))

    def test_keeps_custom_statusline_wrapper_working(self):
        wrapper = Path(write_file(Path(self.tmp) / "status wrapper", '#!/bin/sh\nexec "$@"\n'))
        wrapper.chmod(0o755)
        command = f'"{wrapper}" {self.legacy}'
        settings = self.read_settings()
        settings["statusLine"]["command"] = command
        write_file(self.settings, json.dumps(settings) + "\n")
        before = self.settings.read_bytes()
        self.start()
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertFalse((self.stable / "bin" / "orquesta-cuota").exists())
        result = subprocess.run(
            ["sh", "-c", command], input=b'{"model":{"display_name":"Sonnet"}}', cwd=self.repo,
            env=self.env, capture_output=True, timeout=15,
        )
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(result.stdout.decode("utf-8").strip(), "prueba │ Sonnet")
        self.run_orquesta("configure", "--all", cwd=self.repo)
        configured = self.read_settings()
        self.assertEqual(configured.pop("env"), {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"})
        self.assertEqual(configured, settings)

    def test_configure_migrates_unquoted_command_and_keeps_rc(self):
        settings = self.read_settings()
        settings["statusLine"]["command"] = self.legacy.strip('"')
        settings["statusLine"]["padding"] = 2
        settings["modelSettings"] = ["preserved fixture"]
        write_file(self.settings, json.dumps(settings) + "\n")
        original_rc = self.rc.read_bytes()
        before = self.snapshot()
        result = self.run_orquesta("configure", "--all", "--dry-run", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("migrated Orquesta status line", result.stdout)
        self.assertEqual(self.snapshot(), before)

        result = self.run_orquesta("configure", "--all", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        settings["statusLine"]["command"] = f'"{self.stable}/bin/orquesta" statusline'
        settings["env"] = {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}
        self.assertEqual(self.read_settings(), settings)
        self.assertEqual(self.rc.read_bytes(), original_rc)
        self.assertFalse((self.stable / "bin" / "orquesta-cuota").exists())
        before = self.snapshot()
        self.assertIn("No changes", self.run_orquesta("configure", "--all", cwd=self.repo).stdout)
        self.assertEqual(self.snapshot(), before)
