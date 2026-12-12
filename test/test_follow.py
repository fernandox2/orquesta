"""Shared follow/resume contract, including reconnects and cross-provider use."""
import json
import sqlite3
import sys
import time
import threading
from unittest import mock
from pathlib import Path
from contextlib import closing

from support import OrquestaTestCase, ROOT, write_file

import cmd_follow


URL = "https://github.com/example/project/pull/7"
ONE = "a" * 40
TWO = "b" * 40


def observation(sha=ONE, status="SUCCESS", **fields):
    check = {"name": "unit", "workflowName": "CI", "detailsUrl": URL + "/checks",
             "status": "COMPLETED" if status != "IN_PROGRESS" else status, "conclusion": status}
    return dict({"url": URL, "number": 7, "headRefOid": sha, "state": "OPEN", "isDraft": False,
                 "reviewDecision": "", "mergeStateStatus": "CLEAN", "statusCheckRollup": [check]}, **fields)


class FollowTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(str(Path(self.tmp) / "repository with spaces")))
        self.feed = Path(self.tmp) / "api.json"
        self.fake("gh", """
            import os
            if ARGV[:2] != ["pr", "view"]:
                sys.exit(4)
            with open(os.environ["TEST_PR_STATE"], encoding="utf-8") as stream:
                data = stream.read()
            if data == "offline":
                print("network unavailable", file=sys.stderr)
                sys.exit(1)
            print(data)
        """)
        self.env["ORQUESTA_PYTHON"] = sys.executable
        self.env["TEST_PR_STATE"] = str(self.feed)
        self.set_state(observation())

    def set_state(self, value):
        write_file(str(self.feed), json.dumps(value) if isinstance(value, dict) else value)

    def cli(self, *args, code=0, cwd=None):
        result = self.run_orquesta(*args, "--json", cwd=cwd or self.repo)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def test_next_actions_across_ten_pr_histories(self):
        cases = [
            (observation(status="IN_PROGRESS"), "waiting-checks"),
            (observation(status="FAILURE"), "failed"),
            (observation(statusCheckRollup=[]), "unknown-checks"),
            (observation(status="SKIPPED"), "unknown-checks"),
            (observation(TWO, reviewDecision="CHANGES_REQUESTED"), "changes-requested"),
            (observation(TWO, isDraft=True), "draft"),
            (observation(TWO, mergeStateStatus="DIRTY"), "conflict"),
            (observation(TWO, reviewDecision="REVIEW_REQUIRED"), "waiting-approval"),
            (observation(TWO, state="CLOSED"), "closed"),
            (observation(TWO, state="MERGED"), "merged"),
        ]
        for final, expected in cases:
            with self.subTest(expected=expected):
                self.set_state(observation())
                self.cli("follow", "7", "--once")
                self.set_state(final)
                result = self.cli("resume")
                self.assertEqual((result["decision"], result["sha"]), (expected, final["headRefOid"]))
                self.assertEqual(bool(any("New head" in x for x in result["changes"])), final["headRefOid"] != ONE)

    def test_required_checks_survive_a_new_worktree_and_failed_refresh(self):
        folder = Path(self.tmp) / "linked"
        self.git("worktree", "add", "-qb", "linked", str(folder), cwd=self.repo)
        followed = self.cli("follow", "7", "--require", "integration", "--until", "merge", "--once")
        self.assertEqual(followed["decision"], "waiting-checks")
        self.set_state("offline")
        stale = self.cli("resume", code=3, cwd=folder)
        self.assertFalse(stale["fresh"])
        self.assertEqual(stale["observed_at"], followed["observed_at"])
        self.assertIn("network unavailable", stale["error"])
        self.set_state(observation(TWO, status="FAILURE"))
        current = self.cli("resume", "7", cwd=folder)
        self.assertTrue(current["fresh"])
        self.assertEqual(current["sha"], TWO)
        self.assertNotIn("error", current)
        self.assertIn("replaces", current["changes"][0])

    def test_shared_background_monitor_stops_at_goal_and_preserves_transition(self):
        self.set_state(observation(status="IN_PROGRESS"))
        self.assertTrue(self.cli("follow", "7", "--interval", "1")["monitoring"])
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        try:
            self.set_state(observation(TWO, reviewDecision="APPROVED"))
            for _ in range(100):
                with closing(sqlite3.connect(str(dbfile))) as db:
                    done = db.execute("SELECT owner FROM follows").fetchone()[0] is None
                if done:
                    break
                time.sleep(0.1)
            self.assertTrue(done)
            resumed = self.cli("resume")
            self.assertFalse(resumed["monitoring"])
            self.assertEqual([item["sha"] for item in resumed["history"]], [TWO])
            self.assertEqual(self.cli("resume")["history"], [])
        finally:
            self.cli("resume", "--stop")

    def test_worker_response_started_before_resume_cannot_replace_the_new_head(self):
        self.set_state(observation(status="IN_PROGRESS"))
        self.cli("follow", "7", "--once")
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("UPDATE follows SET owner='worker', monitor=1")
        with self.patched_environ():
            self.set_state(observation())
            previous = cmd_follow.observe(URL)
            self.set_state(observation(TWO, status="IN_PROGRESS"))
            following = cmd_follow.observe(URL)
        worker_started = threading.Event()
        resume_started = threading.Event()
        worker = threading.Thread(target=cmd_follow.worker, args=(dbfile, URL, "worker"), daemon=True)

        def observe(_):
            if threading.current_thread() is worker:
                worker_started.set()
                self.assertTrue(resume_started.wait(5))
                return previous
            resume_started.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
            return following

        with mock.patch.object(cmd_follow, "observe", side_effect=observe), \
                mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                mock.patch.object(cmd_follow, "start_worker"):
            worker.start()
            self.assertTrue(worker_started.wait(5))
            result = cmd_follow.run("resume", cmd_follow.parse("resume", ["7"]))
        self.assertEqual((result["sha"], result["decision"]), (TWO, "waiting-checks"))

    def test_newer_worker_reconciles_after_older_resume_reaches_its_goal(self):
        self.set_state(observation(status="IN_PROGRESS"))
        self.cli("follow", "7", "--once")
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("UPDATE follows SET owner='worker', monitor=1")
        with self.patched_environ():
            self.set_state(observation())
            completed = cmd_follow.observe(URL)
            self.set_state(observation(TWO, status="IN_PROGRESS"))
            pending = cmd_follow.observe(URL)
        resume_started = threading.Event()
        poll_started = threading.Event()
        resume_saved = threading.Event()
        result = {}

        def resume():
            result.update(cmd_follow.run("resume", cmd_follow.parse("resume", ["7"])))
            resume_saved.set()

        reader = threading.Thread(target=resume, daemon=True)

        def observe(_):
            if threading.current_thread() is reader:
                resume_started.set()
                self.assertTrue(poll_started.wait(5))
                return completed
            poll_started.set()
            self.assertTrue(resume_saved.wait(5))
            return pending

        def stop_after_observation(_):
            with closing(cmd_follow.connect(dbfile)) as db:
                row = cmd_follow.select(db, URL)
                result["new_owner"] = row["owner"]
                db.execute("UPDATE follows SET monitor=0")

        with mock.patch.object(cmd_follow, "observe", side_effect=observe), \
                mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                mock.patch.object(cmd_follow.time, "sleep", side_effect=stop_after_observation):
            reader.start()
            self.assertTrue(resume_started.wait(5))
            cmd_follow.worker(dbfile, URL, "worker")
            reader.join(5)
        self.assertEqual(result["decision"], "goal-met")
        self.assertTrue(result["new_owner"])
        with closing(cmd_follow.connect(dbfile)) as db:
            self.assertEqual(json.loads(cmd_follow.select(db, URL)["snapshot"])["sha"], TWO)

    def test_earlier_worker_confirms_conflicting_head_after_resume_releases_lease(self):
        self.set_state(observation(status="IN_PROGRESS"))
        self.cli("follow", "7", "--once")
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("UPDATE follows SET owner='worker', monitor=1")
        with self.patched_environ():
            self.set_state(observation())
            completed = cmd_follow.observe(URL)
            self.set_state(observation(TWO, status="IN_PROGRESS"))
            pending = cmd_follow.observe(URL)
        requests = []

        def observe(_):
            requests.append(None)
            if len(requests) == 1:
                result = cmd_follow.run("resume", cmd_follow.parse("resume", ["7"]))
                self.assertEqual(result["decision"], "goal-met")
                return pending
            return completed if len(requests) == 2 else pending

        def stop(_):
            with closing(cmd_follow.connect(dbfile)) as db:
                row = cmd_follow.select(db, URL)
                self.assertTrue(row["owner"])
                self.assertEqual(json.loads(row["snapshot"])["sha"], TWO)
                db.execute("UPDATE follows SET monitor=0")

        with mock.patch.object(cmd_follow, "observe", side_effect=observe), \
                mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                mock.patch.object(cmd_follow.time, "sleep", side_effect=stop) as sleep:
            cmd_follow.worker(dbfile, URL, "worker")
        sleep.assert_called_once()
        self.assertEqual(len(requests), 3)

    def test_session_with_working_credentials_replaces_the_failed_worker(self):
        self.set_state(observation(status="IN_PROGRESS"))
        self.cli("follow", "7", "--once")
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("UPDATE follows SET owner='worker', monitor=1")
        with self.patched_environ():
            pending = cmd_follow.observe(URL)

        def resume_from_another_session(_):
            with closing(cmd_follow.connect(dbfile)) as db:
                self.assertEqual(cmd_follow.select(db, URL)["expires"], 0)
            snap = cmd_follow.run("resume", cmd_follow.parse("resume", ["7"]))
            self.assertTrue(snap["fresh"] and snap["monitoring"])

        with mock.patch.object(cmd_follow, "observe", side_effect=[cmd_follow.WorkflowError("expired"), pending]), \
                mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                mock.patch.object(cmd_follow, "start_worker") as new_worker, \
                mock.patch.object(cmd_follow.time, "sleep", side_effect=resume_from_another_session):
            cmd_follow.worker(dbfile, URL, "worker")
        new_worker.assert_called_once()
        with closing(cmd_follow.connect(dbfile)) as db:
            row = cmd_follow.select(db, URL)
            self.assertEqual(row["owner"], new_worker.call_args[0][2])
            self.assertGreater(row["expires"], time.time())

    def test_goal_can_be_met_while_another_action_remains(self):
        cases = [
            ("approval", observation(reviewDecision="APPROVED", mergeStateStatus="BLOCKED"), "blocked"),
            ("checks", observation(reviewDecision="CHANGES_REQUESTED"), "changes-requested"),
        ]
        for goal, snap, action in cases:
            with self.subTest(goal=goal):
                self.set_state(snap)
                result = self.cli("follow", "7", "--until", goal, "--require", "unit")
                self.assertEqual(result["decision"], action)
                self.assertFalse(result["monitoring"])

    def test_pagination_reads_the_same_head_before_marking_checks_complete(self):
        raw = observation()
        raw["statusCheckRollup"] *= 100
        self.set_state(raw)
        self.fake("gh", """
            if ARGV[:2] == ["pr", "view"]:
                print(open(os.environ["TEST_PR_STATE"]).read())
            elif ARGV[:2] == ["api", "graphql"] and "oid=" + "a" * 40 in ARGV:
                def page(checks):
                    return {"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"nodes": checks}}}}}}
                print(json.dumps([page([{"context":"unit","state":"SUCCESS"}] * 100),
                                  page([{"context":"integration","state":"FAILURE"}])]))
            """)
        result = self.cli("follow", "7", "--once")
        self.assertEqual(len(result["checks"]), 101)
        self.assertEqual(result["decision"], "failed")

    def test_both_plugins_share_state(self):
        sys.path.insert(0, str(Path(ROOT) / "scripts"))
        try:
            from build_codex import build
            codex = build(Path(self.tmp) / "package")
        finally:
            sys.path.pop(0)
        self.cli("follow", URL, "--until", "approval", "--once")
        self.set_state(observation(TWO, reviewDecision="APPROVED"))
        import subprocess
        run = subprocess.run([sys.executable, str(codex / "lib" / "orquesta_main.py"), "resume", "--json"],
                             cwd=self.repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)["decision"], "goal-met")

    def test_unknown_duplicate_or_partial_checks_never_pass(self):
        raw = observation()
        cases = [
            [*raw["statusCheckRollup"], {"name": "unit", "status": "COMPLETED", "conclusion": "SKIPPED"}],
            [*raw["statusCheckRollup"], {"context": "external", "state": "UNRECOGNIZED"}],
        ]
        for checks in cases:
            with self.subTest(size=len(checks)):
                self.set_state(observation(statusCheckRollup=checks))
                self.assertNotEqual(self.cli("follow", "7", "--once", "--require", "unit")["decision"], "goal-met")
