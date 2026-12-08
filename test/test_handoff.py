import os
import re
import time
import unittest
from pathlib import Path

from support import IS_WINDOWS, OrquestaTestCase, write_file

from orquesta_transcripciones import project_slug


class HandoffTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = self.git_repo(os.path.join(self.tmp, "project with spaces"), remote=False)
        self.worktree = Path(self.repo, ".claude", "worktrees", "task-one")
        self.git("worktree", "add", "-qb", "task-one", str(self.worktree), cwd=self.repo)
        self.slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.worktree.resolve()))
        self.default = Path(self.home, ".claude")
        self.second = Path(self.tmp, "accounts with spaces", ".claude-second")
        self.third = self.second.with_name(".claude-third")
        self.env["ORQUESTA_ACCOUNTS"] = os.pathsep.join(map(str, (self.default, self.second, self.third)))
        self.fake("claude", """
            if ARGV == ["auth", "status", "--json"]:
                account = os.environ.get("CLAUDE_CONFIG_DIR", "default")
                print(json.dumps({"loggedIn": account != os.environ.get("ORQUESTA_LOGGED_OUT")}))
        """)
        self.fake("lsof")
        self.now = int(time.time())

    def project(self, account):
        return account / "projects" / self.slug

    def session(self, account, session, age):
        folder = self.project(account)
        files = {
            f"{session}.jsonl": f"conversation {session}\n",
            f"{session}/subagents/agent-1.jsonl": "agent\n",
            f"{session}/tool-results/r1.txt": "result\n",
        }
        for name, content in files.items():
            path = write_file(str(folder / name), content)
            os.utime(path, (self.now - age, self.now - age))

    def handoff(self, *args, cwd=None, env=None):
        return self.run_orquesta("handoff", *args, cwd=cwd or self.repo, env_extra=env)

    def assert_resume(self, session, model=None, extras=(), account=None):
        call = self.fake_calls("claude")[-1]
        self.assertEqual(call["cwd"], str(self.worktree.resolve()))
        self.assertEqual(call["env"].get("CLAUDE_CONFIG_DIR"), str(account) if account else None)
        selected = ["--model", model] if model else []
        self.assertEqual(call["argv"], ["--resume", session, *selected, *extras])

    def test_copies_only_latest_session_and_resumes_in_worktree(self):
        self.session(self.default, "old", 300)
        self.session(self.default, "recent", 200)
        self.session(self.second, "other", 400)
        result = self.handoff("task-one", "--to", "second", cwd=self.worktree)
        self.assertEqual((result.returncode, result.stdout), (0, "task task-one in second\n"))
        self.assertIn("default → second, session recent (copied 3 files)", result.stderr)
        destination = self.project(self.second)
        self.assertEqual((destination / "recent.jsonl").read_text(encoding="utf-8"), "conversation recent\n")
        self.assertEqual((destination / "recent/subagents/agent-1.jsonl").read_text(encoding="utf-8"), "agent\n")
        self.assertEqual((destination / "recent/tool-results/r1.txt").read_text(encoding="utf-8"), "result\n")
        self.assertFalse((destination / "old.jsonl").exists())
        self.assertFalse(list(destination.rglob(".orquesta-*")))
        self.assertEqual((self.project(self.default) / "recent.jsonl").read_text(encoding="utf-8"), "conversation recent\n")
        self.assert_resume("recent", account=self.second)

        target = destination / "recent.jsonl"
        write_file(str(target), "continued in destination\n")
        os.utime(target, (self.now, self.now))
        result = self.handoff("task-one", "--to", "second")
        self.assertEqual(result.returncode, 1)
        self.assertIn("already in second", result.stderr)
        self.assertEqual(target.read_text(encoding="utf-8"), "continued in destination\n")
        self.assertEqual(len(self.fake_calls("claude")), 1)

    def test_dry_run_picks_latest_account_and_leaves_files_and_session_alone(self):
        self.session(self.default, "old", 300)
        self.session(self.third, "latest", 100)
        write_file(str(self.project(self.third) / "not-a-session.txt"), "ignored\n")
        result = self.handoff("task-one", "--to", "second", "--dry-run")
        self.assertEqual(result.returncode, 0)
        self.assertIn("dry run: third → second, session latest (would copy 3 files)", result.stderr)
        self.assertEqual(result.stdout, f"Would resume session latest in {self.worktree.resolve()} with account second\n")
        self.assertFalse(self.project(self.second).exists())
        self.assertEqual(self.fake_calls("claude"), [])

    @unittest.skipIf(IS_WINDOWS, "creates project paths longer than the Windows default path limit")
    def test_long_project_path_resumes_from_the_hashed_folder(self):
        name = "long-" + "x" * 160
        self.worktree = self.worktree.with_name(name)
        self.git("worktree", "add", "-qb", "long-task", str(self.worktree), cwd=self.repo)
        full_slug = project_slug(self.worktree)
        self.assertGreater(len(full_slug), 200)
        self.slug = full_slug[:200] + "-hash"
        self.session(self.default, "latest", 100)
        result = self.handoff(name, "--to", "second")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.project(self.second) / "latest.jsonl").is_file())
        self.assertFalse(os.path.lexists(self.second / "projects" / full_slug))
        self.assert_resume("latest", account=self.second)
        (self.project(self.default).with_name(full_slug[:200] + "-other")).mkdir()
        result = self.handoff(name, "--to", "third")
        self.assertEqual(result.returncode, 1)
        self.assertIn("multiple Claude project directories match", result.stderr)
        self.assertFalse((self.third / "projects").exists())

    def test_automatic_destination_excludes_source_and_applies_model_and_permissions(self):
        self.session(self.third, "latest", 100)
        for env in (
            {"ORQUESTA_MODELO": "sonnet", "ORQUESTA_PERMISOS": "plan", "CLAUDE_CONFIG_DIR": str(self.third)},
            {"ORQUESTA_LOGGED_OUT": "default"},
        ):
            with self.subTest(env=env):
                dest = self.second if "ORQUESTA_LOGGED_OUT" in env else self.default
                result = self.handoff("task-one", env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                copied = self.project(dest) / "latest.jsonl"
                self.assertEqual(copied.read_text(encoding="utf-8"), "conversation latest\n")
                if dest == self.default:
                    self.assertEqual(result.stdout, "task task-one in default\n")
                    self.assert_resume("latest", "sonnet", ("--permission-mode", "plan"))
                else:
                    self.assert_resume("latest", account=self.second)
                copied.unlink()

    def test_default_label_alias_and_newer_attachment_are_preserved(self):
        self.session(self.second, "latest", 100)
        target = self.project(self.default) / "latest/tool-results/r1.txt"
        write_file(str(target), "newer attachment\n")
        os.utime(target, (self.now, self.now))
        result = self.handoff("task-one", "--to", "cuenta1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_resume("latest")
        self.assertEqual(target.read_text(encoding="utf-8"), "newer attachment\n")

    def test_invalid_arguments_and_failed_handoffs_do_not_resume(self):
        for args in ((), ("task-one", "extra"), ("task-one", "--to")):
            with self.subTest(args=args):
                result = self.handoff(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage: orquesta handoff", result.stderr)

        for args, cwd, message in (
            (("../etc",), self.repo, "name must start"),
            (("missing",), self.repo, "worktree does not exist"),
            (("task-one",), self.tmp, "inside a Git repository"),
            (("task-one", "--to", "second"), self.repo, "no account has conversations"),
        ):
            with self.subTest(args=args, cwd=cwd):
                result = self.handoff(*args, cwd=cwd)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)

        self.session(self.third, "latest", 100)
        for dest, message in (("third", "already in third"), ("missing", "no account with label missing")):
            result = self.handoff("task-one", "--to", dest)
            self.assertEqual(result.returncode, 1)
            self.assertIn(message, result.stderr)
        self.assertEqual(self.fake_calls("claude"), [])

    @unittest.skipIf(IS_WINDOWS, "the worktree process listing uses lsof on POSIX")
    def test_busy_worktree_warning_keeps_exit_status(self):
        self.session(self.third, "latest", 100)
        self.fake("lsof", f"print('p12345\\nn' + {str(self.worktree)!r})")
        result = self.handoff("task-one", "--to", "second")
        self.assertEqual(result.returncode, 0)
        self.assertIn("warning: the worktree is in use", result.stderr)

    @unittest.skipUnless(IS_WINDOWS, "uses the native Windows path format")
    def test_windows_project_slug_keeps_drive_letter_and_each_separator(self):
        drive = self.worktree.drive[0]
        self.assertEqual(project_slug(rf"{drive}:\Users\x\repo name"), f"{drive}--Users-x-repo-name")
        self.assertEqual(project_slug(str(self.worktree)), self.slug)
