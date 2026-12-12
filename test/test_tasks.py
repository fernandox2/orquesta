import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock, skipIf, skipUnless

from support import IS_WINDOWS, OrquestaTestCase, write_file

import cmd_tasks
import orquesta_ledger as ledger
import orquesta_platform as platform


class TasksTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "main checkout")))
        self.worktrees = self.repo / ".claude" / "worktrees"
        self.env["ORQUESTA_PYTHON"] = sys.executable
        for name in ("open task", "draft", "merged", "no-pr", "closed"):
            branch = name.replace(" ", "-")
            self.git("worktree", "add", "-qb", f"feat/{branch}", str(self.worktrees / name), cwd=self.repo)
        self.opened = self.worktrees / "open task"
        self.apart = self.worktrees / "open task--codex"
        self.git("worktree", "add", "-q", "--detach", str(self.apart), "HEAD", cwd=self.repo)
        self.git("worktree", "lock", "--reason", "orquesta-comparacion", str(self.apart), cwd=self.repo)
        self.git("commit", "-q", "--allow-empty", "-m", "main change", cwd=self.repo)
        for i in range(2):
            self.git("commit", "-q", "--allow-empty", "-m", str(i), cwd=self.opened)
        write_file(self.worktrees / "no-pr" / "untracked.txt", "keep\n")
        prs = [
            pr(5, "CLOSED", "open-task"),
            pr(7, "OPEN", "open-task", [
                {"status": "COMPLETED", "conclusion": "SUCCESS"},
                {"status": "COMPLETED", "conclusion": "SKIPPED"},
                {"state": "SUCCESS"},
            ]),
            pr(8, "OPEN", "draft", [
                {"status": "COMPLETED", "conclusion": "SUCCESS"}, {"status": "IN_PROGRESS"},
            ], draft=True),
            pr(9, "MERGED", "merged", [
                {"status": "COMPLETED", "conclusion": "SUCCESS"}, {"status": "COMPLETED", "conclusion": "FAILURE"},
            ]),
            pr(10, "CLOSED", "closed", None),
            pr(11, "OPEN", "other"),
            pr(12, "CLOSED", "open-task"),
        ]
        data = json.dumps(prs)
        self.fake("gh", f"""
            if os.environ.get("ORQUESTA_TEST_GH_FAIL"):
                sys.exit(1)
            head = ARGV[ARGV.index("--head") + 1]
            print(json.dumps([pr for pr in json.loads({data!r}) if pr["headRefName"] == head]))
            """)
        self.fake("lsof", f"""
            if not os.environ.get("ORQUESTA_TEST_USAGE_UNKNOWN"):
                print("p1")
                print("n" + {str(self.repo)!r})
                if os.environ.get("ORQUESTA_TEST_BUSY"):
                    print("p2")
                    print("n" + {str(self.opened)!r})
            """)

    def test_green_requires_at_least_one_pass_and_known_conclusions(self):
        for conclusions in (["SKIPPED"], ["NEUTRAL"], ["SUCCESS", "UNRECOGNIZED"]):
            with self.subTest(conclusions=conclusions):
                checks = [{"status": "COMPLETED", "conclusion": value} for value in conclusions]
                self.assertIsNone(cmd_tasks.estado_del_ci({"statusCheckRollup": checks}))

    def tasks(self, *args, cwd=None, status=0):
        result = self.run_orquesta("tasks", *args, cwd=cwd or self.repo)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout

    def rows(self):
        return {row["nombre"]: row for row in json.loads(self.tasks("--json"))}

    def cells(self, output, name):
        row = next(line for line in output.splitlines() if line.startswith(name + " "))
        return " ".join(row.split())

    def record_repository(self, repo):
        key = os.path.join(os.path.realpath(repo), ".git")
        with self.patched_environ():
            ledger.start_task("claude", key, repo, "logic")

    def second_repository(self):
        other = Path(self.git_repo(os.path.join(self.tmp, "second checkout")))
        self.git("worktree", "add", "-qb", "feat/other-task", str(other / ".claude" / "worktrees" / "other task"), cwd=other)
        self.record_repository(other)
        return other

    def test_table_and_json_omit_primary_worktree_and_list_old_comparison_suffix(self):
        output = self.tasks()
        self.assertEqual(" ".join(output.splitlines()[0].split()), "TASK BRANCH CHANGES AHEAD PR CI IN USE")
        self.assertEqual(len(output.splitlines()), 7)
        self.assertIn("open task--codex", output)
        self.assertIn("open task--codex", {row["nombre"] for row in self.rows().values()})
        usage = " —" if IS_WINDOWS else ""
        self.assertEqual(self.cells(output, "open task"), "open task feat/open-task no 2 #7 open green" + usage)
        self.assertEqual(self.cells(output, "draft"), "draft feat/draft no 0 #8 draft running" + usage)
        self.assertEqual(self.cells(output, "merged"), "merged feat/merged no 0 #9 merged red" + usage)
        self.assertEqual(self.cells(output, "no-pr"), "no-pr feat/no-pr yes 0 no PR —" + usage)
        self.assertEqual(self.cells(output, "closed"), "closed feat/closed no 0 #10 closed —" + usage)

        rows = self.rows()
        self.assertEqual(set(rows), {"open task", "draft", "merged", "no-pr", "closed", "open task--codex"})
        self.assertEqual(rows["open task"], {
            "nombre": "open task", "ruta": self.opened.as_posix(), "rama": "feat/open-task", "cambios": False,
            "adelante": 2, "pr": {"numero": 7, "estado": "open"}, "ci": "green",
            "en_uso": None if IS_WINDOWS else False, "repo": self.repo.as_posix(),
        })
        self.assertTrue(rows["no-pr"]["cambios"])
        self.assertIsNone(rows["no-pr"]["pr"])

    def test_all_lists_recorded_repositories_and_skips_missing_ones(self):
        other = self.second_repository()
        gone = os.path.join(self.tmp, "gone")
        self.record_repository(gone)
        self.record_repository(self.repo)
        output = self.tasks("--all")
        self.assertEqual(" ".join(output.splitlines()[0].split()), "TASK BRANCH CHANGES AHEAD PR CI IN USE REPO")
        self.assertTrue(self.cells(output, "other task").endswith("second checkout"))
        self.assertTrue(self.cells(output, "draft").endswith("main checkout"))
        self.assertEqual(len(output.splitlines()), 8)
        rows = json.loads(self.tasks("--all", "--json"))
        self.assertEqual({row["repo"] for row in rows}, {self.repo.as_posix(), other.as_posix()})
        heads = sorted(call["argv"][call["argv"].index("--head") + 1] for call in self.fake_calls("gh"))
        branches = ["feat/closed", "feat/draft", "feat/merged", "feat/no-pr", "feat/open-task", "feat/other-task"]
        self.assertEqual(heads, sorted(branches * 2))

    def test_all_works_outside_a_repository(self):
        other = self.second_repository()
        rows = json.loads(self.tasks("--all", "--json", cwd=self.tmp))
        self.assertEqual([row["nombre"] for row in rows], ["other task"])
        self.assertEqual(rows[0]["repo"], other.as_posix())
        self.assertEqual(self.tasks("--all", cwd=self.tmp).splitlines()[0].split()[-1], "REPO")

    def test_all_does_not_create_a_missing_ledger(self):
        data = Path(self.env["ORQUESTA_DATA"])
        self.assertEqual(len(self.tasks("--all").splitlines()), 7)
        self.assertFalse(data.exists())

    def test_all_with_an_unreadable_ledger_lists_the_current_repository_with_a_warning(self):
        data = Path(self.env["ORQUESTA_DATA"])
        write_file(data / ledger.DB_NAME, "not a database " * 100)
        result = self.run_orquesta("tasks", "--all", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 7)
        self.assertEqual(result.stderr.count("could not read the task ledger"), 1)

    @skipIf(IS_WINDOWS, "POSIX lsof reports cwd and unknown use independently")
    def test_busy_and_unknown_usage(self):
        self.env["ORQUESTA_TEST_BUSY"] = "1"
        output = self.tasks()
        self.assertEqual(self.cells(output, "open task"), "open task feat/open-task no 2 #7 open green in use")
        self.assertEqual(self.cells(output, "draft"), "draft feat/draft no 0 #8 draft running")
        self.assertTrue(self.rows()["open task"]["en_uso"])
        self.assertEqual(len(self.fake_calls("lsof")), 2)
        self.env["ORQUESTA_TEST_USAGE_UNKNOWN"] = "1"
        self.assertIsNone(self.rows()["open task"]["en_uso"])
        self.assertTrue(self.cells(self.tasks(), "open task").endswith("green —"))

    def test_failed_or_missing_github_cli_uses_placeholders_and_reads_limit_alias(self):
        self.env["ORQUESTA_TEST_GH_FAIL"] = "1"
        expected = "draft feat/draft no 0 — —" + (" —" if IS_WINDOWS else "")
        self.assertEqual(self.cells(self.tasks(), "draft"), expected)
        del self.env["ORQUESTA_TEST_GH_FAIL"]
        for key in ("ORQUESTA_LIMITE_PR", "ORQUESTA_PR_LIMIT"):
            self.env[key] = "42" if key.endswith("LIMITE_PR") else "43"
            self.tasks()
        calls = [call["argv"] for call in self.fake_calls("gh")]
        self.assertEqual([args[args.index("--limit") + 1] for args in calls], ["300"] * 5 + ["42"] * 5 + ["43"] * 5)
        real_which = cmd_tasks.which
        with self.patched_environ(), mock.patch.object(
            cmd_tasks, "which", side_effect=lambda name: None if name == "gh" else real_which(name),
        ):
            self.assertIsNone(cmd_tasks.consultar_prs(["feat/draft"]))
            buf = io.StringIO()
            cwd = os.getcwd()
            try:
                os.chdir(self.repo)
                with redirect_stdout(buf):
                    self.assertEqual(cmd_tasks.main([]), 0)
            finally:
                os.chdir(cwd)
        self.assertEqual(self.cells(buf.getvalue(), "draft"), expected)

    def test_invalid_usage_and_no_linked_worktrees(self):
        self.tasks("--unknown", status=2)
        self.tasks(cwd=self.tmp, status=1)
        solo = self.git_repo(os.path.join(self.tmp, "no linked tree"), remote=False)
        self.assertEqual(self.tasks(cwd=solo), "No linked worktrees\n")
        self.assertEqual(json.loads(self.tasks("--json", cwd=solo)), [])

    def test_windows_listing_never_renames_a_worktree(self):
        old_cwd = os.getcwd()
        os.chdir(self.repo)
        try:
            with self.patched_environ(), mock.patch.object(platform, "IS_WINDOWS", True), \
                    mock.patch.object(platform, "_rename_probe") as probe, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cmd_tasks.main(["--json"]), 0)
            probe.assert_not_called()
        finally:
            os.chdir(old_cwd)
        self.assertTrue(all(row["en_uso"] is None for row in json.loads(output.getvalue())))

    @skipUnless(IS_WINDOWS, "Windows Git with worktree paths that contain spaces")
    def test_windows_paths_with_spaces(self):
        row = self.rows()["open task"]
        self.assertTrue(Path(row["ruta"]).samefile(self.opened))
        self.assertIn("open task", row["ruta"])
        self.assertEqual(row["adelante"], 2)
        self.assertIsNone(row["en_uso"])
        self.assertEqual(self.fake_calls("lsof"), [])


def pr(number, state, branch, checks=(), draft=False):
    return {
        "number": number, "state": state, "headRefName": "feat/" + branch,
        "isDraft": draft, "statusCheckRollup": checks,
    }
