import os
import sys
from pathlib import Path
from unittest import skipIf

from support import IS_WINDOWS, OrquestaTestCase

from cmd_task import main_checkout


class TaskTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = self.git_repo(os.path.join(self.tmp, "project with spaces"), remote=False)
        self.default = Path(self.home, ".claude")
        self.second = Path(self.tmp, "accounts with spaces", ".claude-second")
        self.env["ORQUESTA_ACCOUNTS"] = os.pathsep.join(map(str, (self.default, self.second)))
        self.fake("claude", """
            if ARGV == ["auth", "status", "--json"]:
                print(json.dumps({"loggedIn": bool(os.environ.get("CLAUDE_CONFIG_DIR"))}))
            else:
                sys.exit(17 if os.environ.get("ORQUESTA_FAKE_FAILURE") else 0)
        """)

    def task(self, *args, cwd=None, env=None):
        return self.run_orquesta("task", *args, cwd=cwd or self.repo, env_extra=env)

    def test_task_stays_in_the_current_account_by_default(self):
        for env, label, config_dir in (
            ({}, "default", None),
            ({"CLAUDE_CONFIG_DIR": str(self.second)}, "second", str(self.second)),
        ):
            with self.subTest(label=label):
                result = self.task("new-task", env=env)
                self.assertEqual((result.returncode, result.stdout), (0, f"task new-task in {label}\n"), result.stderr)
                self.assertEqual(self.fake_calls("claude")[-1]["env"].get("CLAUDE_CONFIG_DIR"), config_dir)
        self.assertEqual(len(self.fake_calls("claude")), 2)

    def test_account_pick_setting_and_explicit_label(self):
        for scope in ("--global", "--local"):
            with self.subTest(scope=scope):
                self.git("config", scope, "orquesta.accountPick", "auto", cwd=self.repo)
                self.assertEqual(self.task("new-task").stdout, "task new-task in second\n")
                self.assertEqual(self.task("new-task", "-a", "default").stdout, "task new-task in default\n")
                self.git("config", scope, "--unset", "orquesta.accountPick", cwd=self.repo)

    def test_new_task_picks_account_and_launches_from_main_checkout(self):
        caller = Path(self.tmp, "linked worktree")
        self.git("worktree", "add", "-qb", "caller", str(caller), cwd=self.repo)
        result = self.task("new-task", "add a café", "--account", "auto", cwd=caller)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "task new-task in second\n", ""))
        calls = self.fake_calls("claude")
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call["argv"] == ["auth", "status", "--json"] for call in calls[:2]))
        self.assertEqual(calls[-1]["cwd"], self.repo)
        self.assertEqual(calls[-1]["env"]["CLAUDE_CONFIG_DIR"], str(self.second))
        self.assertEqual(calls[-1]["argv"], [
            "-w", "new-task", "-n", "new-task", "--model", "opus", "--effort", "high",
            "/orquesta:task add a café",
        ])

    def test_resume_clears_default_account_and_preserves_model_permission_and_request(self):
        worktree = Path(self.repo, ".claude", "worktrees", "existing")
        self.git("worktree", "add", "-qb", "existing", str(worktree), cwd=self.repo)
        result = self.task("existing", "keep working", "--account", "cuenta1", cwd=worktree, env={
            "CLAUDE_CONFIG_DIR": str(self.second),
            "ORQUESTA_MODEL": "sonnet",
            "ORQUESTA_PERMISSION_MODE": "plan",
            "ORQUESTA_MODELO": "older",
        })
        self.assertEqual((result.returncode, result.stdout), (0, "task existing in default\n"))
        (call,) = self.fake_calls("claude")
        self.assertNotIn("CLAUDE_CONFIG_DIR", call["env"])
        self.assertEqual(call["cwd"], self.repo)
        self.assertEqual(call["argv"], [
            "-w", "existing", "-n", "existing", "--model", "sonnet",
            "--permission-mode", "plan", "--continue", "keep working",
        ])

    def test_optional_request_and_child_exit_code(self):
        existing = Path(self.repo, ".claude", "worktrees", "existing")
        existing.mkdir(parents=True)
        for name, extra in (("new", []), ("existing", ["--continue"])):
            with self.subTest(name=name):
                result = self.task("-a", "second", name, env={
                    "ORQUESTA_MODELO": "sonnet",
                    "ORQUESTA_PERMISOS": "plan",
                    "ORQUESTA_FAKE_FAILURE": "1",
                })
                self.assertEqual(result.returncode, 17)
                self.assertEqual(self.fake_calls("claude")[-1]["argv"], [
                    "-w", name, "-n", name, "--model", "sonnet", "--permission-mode", "plan", *extra,
                ])

    def test_invalid_names_missing_labels_and_missing_repository(self):
        for args in ((), ("../escape",), ("bad name",), ("task", "--account"), ("-something",)):
            with self.subTest(args=args):
                result = self.task(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("usage: orquesta task", result.stderr)
        outside = self.task("task", cwd=self.home)
        self.assertEqual(outside.returncode, 1)
        self.assertIn("inside a Git repository", outside.stderr)
        unknown = self.task("task", "-a", "missing")
        self.assertEqual(unknown.returncode, 1)
        self.assertIn("no account with label missing", unknown.stderr)
        self.assertEqual(self.fake_calls("claude"), [])

    def test_task_accepts_requests_starting_with_a_dash_and_documents_windows_shells(self):
        request = "-5% de margen"
        result = self.task("task", request, "--account", "second")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fake_calls("claude")[-1]["argv"][-1], "/orquesta:task " + request)
        help_text = self.task("--help").stdout
        for text in ("claude.exe", "&, %", ".cmd or .bat"):
            self.assertIn(text, help_text)

    @skipIf(IS_WINDOWS or sys.platform == "darwin", "needs a file system allowing invalid UTF-8 path bytes")
    def test_main_checkout_preserves_non_utf8_path_bytes(self):
        repo = self.git_repo(os.path.join(self.tmp, os.fsdecode(b"repo-\xff")), remote=False)
        before = os.getcwd()
        try:
            os.chdir(repo)
            with self.patched_environ():
                self.assertEqual(main_checkout(), repo)
        finally:
            os.chdir(before)

    def test_selection_failure_does_not_start_task(self):
        self.env["ORQUESTA_ACCOUNTS"] = str(self.default)
        result = self.task("task", "--account", "auto")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("no accounts are signed in", result.stderr)
        self.assertEqual([call["argv"] for call in self.fake_calls("claude")], [["auth", "status", "--json"]])
