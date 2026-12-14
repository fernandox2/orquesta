"""Shared follow/resume contract, including reconnects and cross-provider use."""
import json
import sqlite3
import sys
import time
import threading
from unittest import mock
from pathlib import Path
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from support import OrquestaTestCase, ROOT, write_file

import cmd_follow


URL = "https://github.com/example/project/pull/7"
ONE = "a" * 40
TWO = "b" * 40


@contextmanager
def worker_sleep(side_effect):
    # Only intercept the monitor interval. Subprocess polling uses the real time module.
    with mock.patch.object(cmd_follow, "time", wraps=time) as clock:
        clock.sleep.side_effect = side_effect
        yield clock.sleep


def review(review_id, user="alice", state="APPROVED", sha=ONE, second=1, kind="User", writer=True):
    return {"id": review_id, "author": {"__typename": kind, "id": user}, "authorCanPushToRepository": writer,
            "state": state, "commit": {"oid": sha}, "submittedAt": f"2026-12-12T08:54:{second:02d}Z"}


def review_page(sha, decision, rows, *, total=None, more=False, cursor=None):
    return {"data": {"repository": {"pullRequest": {"url": URL, "headRefOid": sha, "author": {"__typename":"User", "id":"owner"},
            "reviewDecision": decision or None, "updatedAt": "2026-12-12T08:55:00Z",
            "reviews": {"totalCount": len(rows) if total is None else total,
                        "pageInfo": {"hasNextPage": more, "endCursor": cursor}, "nodes": rows}}}}}


def observation(sha=ONE, status="SUCCESS", review_rows=(), **fields):
    check = {"name": "unit", "workflowName": "CI", "detailsUrl": URL + "/checks",
             "status": "COMPLETED" if status != "IN_PROGRESS" else status, "conclusion": status}
    return dict({"url": URL, "number": 7, "headRefOid": sha, "state": "OPEN", "isDraft": False,
                 "pages": [review_page(sha, fields.get("reviewDecision"), list(review_rows))],
                 "reviewDecision": "", "mergeStateStatus": "CLEAN", "statusCheckRollup": [check]}, **fields)


class FollowTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(str(Path(self.tmp) / "repository with spaces")))
        self.feed = Path(self.tmp) / "api.json"
        self.fake("gh", """
            import os
            with open(os.environ["TEST_PR_STATE"], encoding="utf-8") as stream:
                data = stream.read()
            if data == "offline":
                print("network unavailable", file=sys.stderr)
                sys.exit(1)
            if ARGV[:2] == ["pr", "view"]:
                print(data)
            elif ARGV[:2] == ["api", "graphql"] and "number=7" in ARGV:
                print(json.dumps(json.loads(data)["pages"]))
            else:
                sys.exit(4)
        """)
        self.env["ORQUESTA_PYTHON"] = sys.executable
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"
        self.env["TEST_PR_STATE"] = str(self.feed)
        # Ordinary PR publications follow the fixture's reviews at 08:55 UTC.
        self.fixture_clock = int(datetime(2026, 12, 12, 8, 55, tzinfo=timezone.utc).timestamp())
        self.set_state(observation())

    def set_state(self, value):
        if isinstance(value, dict) and "updatedAt" not in value:
            # Each publication in an ordinary fixture represents a later server event.
            # Tests of simultaneous or out-of-order replicas supply their own timestamp.
            self.fixture_clock += 1
            value = {**value, "updatedAt": datetime.fromtimestamp(self.fixture_clock, timezone.utc).isoformat()}
        write_file(str(self.feed), json.dumps(value) if isinstance(value, dict) else value)

    def independent_history(self):
        # Each table entry can describe a different PR using the same synthetic URL.
        (self.repo / ".git" / "orquesta" / "follow.sqlite3").unlink(missing_ok=True)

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
                self.independent_history()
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
                worker_sleep(stop_after_observation):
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
                worker_sleep(stop) as sleep:
            cmd_follow.worker(dbfile, URL, "worker")
        sleep.assert_called_once()
        self.assertEqual(len(requests), 3)

    def test_resume_migrates_existing_follow_without_losing_its_snapshot(self):
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        dbfile.parent.mkdir()
        with self.patched_environ():
            saved = cmd_follow.observe(URL)
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("""CREATE TABLE follows (url TEXT PRIMARY KEY, number INTEGER, goal TEXT, required TEXT,
                       snapshot TEXT, seen TEXT, observed REAL, selected REAL, monitor INTEGER, interval INTEGER,
                       owner TEXT, expires REAL)""")
            db.execute("INSERT INTO follows VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (URL, 7, "checks", "[]", json.dumps(saved), json.dumps(saved), 42, 42, 0, 30, None, 0))
        self.set_state("offline")
        result = self.cli("resume", "7", code=3)
        self.assertEqual((result["fresh"], result["sha"], result["observed_at"]), (False, ONE, 42))
        with closing(cmd_follow.connect(dbfile)) as db:
            row = cmd_follow.select(db, URL)
            self.assertEqual((row["lease_epoch"], json.loads(row["snapshot"])), (0, saved))

    def test_finished_lease_rejects_late_worker_observations(self):
        self.set_state(observation(status="IN_PROGRESS"))
        self.cli("follow", "7", "--once")
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        with self.patched_environ():
            pending = cmd_follow.observe(URL)
            self.set_state(observation())
            green = cmd_follow.observe(URL)
        # A different head, even when complete, cannot revive a superseded generation.
        for replaced in (False, True):
            with self.subTest(replaced=replaced), closing(cmd_follow.connect(dbfile)) as db:
                db.execute("UPDATE follows SET owner='restricted',expires=0,monitor=1,snapshot=?",
                           (json.dumps(pending),))
                old_epoch = cmd_follow.select(db, URL)["lease_epoch"]
                late = {**pending, "sha": TWO} if replaced else {**green, "checks_complete": False, "checks": [
                    {"name": "Actions run 42", "state": "UNKNOWN", "resolution": "unreadable"}]}
                responses = [pending, green] if replaced else [green]

                def poll(_):
                    if responses:
                        with mock.patch.object(cmd_follow, "observe", side_effect=list(responses)):
                            responses.clear()
                            opts = cmd_follow.parse("resume", ["7"])
                            if replaced:
                                self.assertTrue(cmd_follow.run("resume", opts)["monitoring"])
                            self.assertEqual(cmd_follow.run("resume", opts)["decision"], "goal-met")
                    return late

                with mock.patch.object(cmd_follow, "observe", side_effect=poll), \
                        mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                        mock.patch.object(cmd_follow, "start_worker") as start, \
                        worker_sleep(AssertionError("finished lease renewed")):
                    cmd_follow.worker(dbfile, URL, "restricted")
                self.assertEqual(start.call_count, int(replaced))
                row = cmd_follow.select(db, URL)
                self.assertEqual((row["owner"], row["lease_epoch"], json.loads(row["snapshot"])),
                                 (None, old_epoch + int(replaced), green))
                self.assertEqual(db.execute("SELECT count(*) FROM transitions").fetchone()[0], 0)

    def test_released_worker_reconciles_terminal_state_despite_unreadable_checks(self):
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        github_observe = cmd_follow.observe
        check = {"name": "unit", "status": "COMPLETED", "conclusion": "SUCCESS",
                 "detailsUrl": "https://github.com/example/project/actions/runs/42/job/100"}
        cases = [
            # First response, reread, foreground state, lease replacement, cached decision and SHA.
            (TWO, "MERGED", TWO, "MERGED", "OPEN", False, "merged", TWO),
            (TWO, "CLOSED", TWO, "CLOSED", "OPEN", False, "closed", TWO),
            (ONE, "MERGED", ONE, "MERGED", "OPEN", False, "merged", ONE),
            (ONE, "CLOSED", ONE, "CLOSED", "OPEN", False, "closed", ONE),
            (TWO, "CLOSED", ONE, "OPEN", "OPEN", False, "goal-met", ONE),
            (TWO, "MERGED", TWO, "MERGED", "OPEN", True, "goal-met", ONE),
            (TWO, "CLOSED", TWO, "CLOSED", "MERGED", False, "merged", ONE),
        ]
        self.install_actions_feed()
        for first, state, confirmed, final_state, foreground, replaced, decision, head in cases:
            with self.subTest(first=first, state=state, final_state=final_state, foreground=foreground, replaced=replaced):
                self.independent_history()
                self.set_state(observation(status="IN_PROGRESS"))
                self.cli("follow", "7", "--once")
                with closing(cmd_follow.connect(dbfile)) as db:
                    db.execute("UPDATE follows SET monitor=1,owner='worker',expires=0")
                self.set_state(observation(first, state=state, statusCheckRollup=[check], latest_jobs="forbidden"))
                reads = []

                def poll(ref):
                    current = github_observe(ref)
                    reads.append((current["sha"], current["state"]))
                    if len(reads) == 1:
                        with mock.patch.object(cmd_follow, "observe", side_effect=github_observe):
                            opts = cmd_follow.parse("resume", ["7"])
                            if replaced:
                                self.set_state(observation(status="IN_PROGRESS"))
                                self.assertTrue(cmd_follow.run("resume", opts)["monitoring"])
                            self.set_state(observation(state=foreground))
                            expected = "merged" if foreground == "MERGED" else "goal-met"
                            self.assertEqual(cmd_follow.run("resume", opts)["decision"], expected)
                        self.set_state(observation(confirmed, state=final_state, statusCheckRollup=[check],
                                                   latest_jobs="forbidden"))
                    return current

                with self.patched_environ(), mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                        mock.patch.object(cmd_follow, "observe", side_effect=poll), \
                        mock.patch.object(cmd_follow, "start_worker"), \
                        worker_sleep(AssertionError("finished lease renewed")):
                    cmd_follow.worker(dbfile, URL, "worker")
                self.assertEqual(reads, [(first, state), (confirmed, final_state)])
                self.set_state("offline")
                cached = self.cli("resume", "7", code=3)
                self.assertEqual((cached["fresh"], cached["sha"], cached["decision"]), (False, head, decision))
                self.assertEqual(cached["checks_complete"], decision == "goal-met" or foreground == "MERGED")
                if not cached["checks_complete"]:
                    self.assertEqual(cached["checks"], [])
                    self.assertIn("403", cached["checks_error"])
                self.assertFalse(cached["monitoring"])

    def test_finished_lease_rechecks_current_head_and_new_check_evidence(self):
        self.install_actions_feed()
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        link = "https://github.com/example/project/actions/runs/42/job/100"
        job = {"name": "unit", "conclusion": "SUCCESS", "status": "COMPLETED", "detailsUrl": link}
        running = {**job, "conclusion": None, "status": "IN_PROGRESS"}
        external = {"context": "integration", "state": "FAILURE", "targetUrl": "https://ci.example/job/2"}
        cases = [
            # Worker head, rollup, permissions, replace lease, expected cached result.
            (TWO, [job, external], "forbidden", False, TWO, "failed"),
            (TWO, [job], "forbidden", False, TWO, "unknown-checks"),
            (ONE, [job, external], "forbidden", False, ONE, "failed"),
            (ONE, [{**job, "conclusion": "FAILURE"}], "complete", False, ONE, "failed"),
            (ONE, [running], "complete", False, ONE, "waiting-checks"),
            (ONE, [job], "complete", False, ONE, "goal-met"),
            (ONE, [job, {**external, "state": "PENDING"}], "forbidden", False, ONE, "waiting-checks"),
            (ONE, [running, {**job, "name": "lint", "detailsUrl": link.rsplit("/", 1)[0] + "/101"}],
             "missing-sibling", False, ONE, "waiting-checks"),
            (ONE, [running], "ambiguous-history", False, ONE, "goal-met"),
            (ONE, [running], "forbidden", False, ONE, "goal-met"),
            (ONE, [job], "forbidden", False, ONE, "goal-met"),
            (TWO, [external], "complete", True, ONE, "goal-met"),
        ]
        for head, checks, history_access, replaced, expected_sha, expected in cases:
            with self.subTest(head=head, checks=checks, history_access=history_access, replaced=replaced):
                self.independent_history()
                self.set_state(observation(status="IN_PROGRESS"))
                self.cli("follow", "7", "--once")
                with closing(cmd_follow.connect(dbfile)) as db:
                    db.execute("UPDATE follows SET monitor=1,owner='worker',expires=0")
                listing = [{"id": 100, "run_id": 42, "name": "unit", "head_sha": head}] if history_access != "forbidden" else "forbidden"
                history = listing
                if history_access == "ambiguous-history":
                    history = listing + [{**listing[0], "id": 103}]
                with self.patched_environ():
                    self.set_state(observation(status="IN_PROGRESS"))
                    pending = cmd_follow.observe(URL)
                    self.set_state(observation())
                    green = cmd_follow.observe(URL)
                    # The worker's reread happens after the foreground observation.
                    self.set_state(observation(head, statusCheckRollup=checks, latest_jobs=listing, all_jobs=history))
                    worker_result = cmd_follow.observe(URL)
                polls = []

                def read(_):
                    if not polls:
                        results = [pending, green] if replaced else [green]
                        with mock.patch.object(cmd_follow, "observe", side_effect=results):
                            opts = cmd_follow.parse("resume", ["7"])
                            if replaced:
                                self.assertTrue(cmd_follow.run("resume", opts)["monitoring"])
                            self.assertEqual(cmd_follow.run("resume", opts)["decision"], "goal-met")
                    polls.append(None)
                    return worker_result

                def end_watch(_):
                    with closing(cmd_follow.connect(dbfile)) as db:
                        db.execute("UPDATE follows SET monitor=0")

                with mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                        mock.patch.object(cmd_follow, "observe", side_effect=read), mock.patch.object(cmd_follow, "start_worker"), \
                        worker_sleep(end_watch) as sleeping:
                    cmd_follow.worker(dbfile, URL, "worker")
                self.assertEqual(len(polls), 2)
                self.assertEqual(sleeping.call_count, int(expected != "goal-met"))
                self.set_state("offline")
                cached = self.cli("resume", "7", code=3)
                self.assertEqual((cached["sha"], cached["decision"], cached["fresh"]), (expected_sha, expected, False))
                if expected == "failed":
                    self.assertIn("FAILURE", {check["state"] for check in cached["checks"]})
                if expected == "goal-met" and history_access == "complete" and not replaced:
                    self.assertIn(link, {check["link"] for check in cached["checks"]})
                self.assertEqual(cached["checks_complete"], expected == "goal-met" or history_access == "complete")

    def reconcile_during_poll(self, goal, foreground, behind):
        """Commit a competing foreground observation between the first read and its retry."""
        self.independent_history()
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        # The per-case checks have not been posted yet. An unrelated, unresolved
        # external check from setup would remain a real barrier on this head.
        self.set_state(observation(statusCheckRollup=[], reviewDecision="REVIEW_REQUIRED"))
        self.cli("follow", "7", "--until", goal, "--once")
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("UPDATE follows SET monitor=1,owner='worker',expires=0")
        with self.patched_environ():
            self.set_state(foreground)
            saved = cmd_follow.observe(URL, goal == "approval")
            self.set_state(behind)
            arriving = cmd_follow.observe(URL, goal == "approval")
        readings = []

        def observe(*args, **kwargs):
            if not readings:
                with mock.patch.object(cmd_follow, "observe", return_value=saved):
                    result = cmd_follow.run("resume", cmd_follow.parse("resume", ["7"]))
                    self.assertFalse(result["monitoring"])
            readings.append(None)
            return arriving

        def stop(_):
            with closing(cmd_follow.connect(dbfile)) as db:
                db.execute("UPDATE follows SET monitor=0")
        with mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                mock.patch.object(cmd_follow, "observe", side_effect=observe), worker_sleep(stop):
            cmd_follow.worker(dbfile, URL, "worker")
        self.assertEqual(len(readings), 2)
        self.set_state("offline")
        cached = self.cli("resume", "7", code=3)
        self.assertFalse(cached["fresh"])
        return cached

    def test_retired_actions_failure_cannot_displace_confirmed_same_head_result(self):
        self.install_actions_feed()
        base = "https://github.com/example/project/actions/runs/42/job/"
        def job(ident, attempt):
            return dict(name="unit", id=ident, run_id=42, run_attempt=attempt, head_sha=ONE)
        def check(ident, state):
            return dict(name="unit", status="COMPLETED", conclusion=state, detailsUrl=base + str(ident))
        old, active, rerun = job(188, 1), job(102, 2), job(76, 3)
        green = observation(statusCheckRollup=[check(188, "FAILURE"), check(102, "SUCCESS")],
                            latest_jobs=[active], all_jobs=[old, active])
        for visible, latest, all_jobs, expected in [
                (188, "forbidden", [], "goal-met"), (188, [old], "forbidden", "goal-met"),
                (188, [old], [old], "goal-met"), (76, "forbidden", [], "goal-met"), (76, [rerun], "forbidden", "failed"),
                (76, [rerun], [old, active, rerun], "failed")]:
            with self.subTest(visible=visible, latest=latest, all=all_jobs):
                behind = observation(statusCheckRollup=[check(visible, "FAILURE")], latest_jobs=latest, all_jobs=all_jobs)
                cached = self.reconcile_during_poll("checks", green, behind)
                self.assertEqual(cached["decision"], expected)
                if expected == "goal-met":
                    self.assertEqual([c["link"] for c in cached["checks"]], [base + "102"])
                else:
                    self.assertEqual([c["link"] for c in cached["checks"] if c["state"] == "FAILURE"], [base + "76"])
        # The new review survives even though the same snapshot repeats a retired failure.
        (self.repo / ".git" / "orquesta" / "follow.sqlite3").unlink()
        approved = observation(statusCheckRollup=green["statusCheckRollup"], latest_jobs=[active], all_jobs=[old, active],
                               review_rows=[review("approval")])
        changed = observation(statusCheckRollup=[check(188, "FAILURE")], latest_jobs="forbidden",
                              review_rows=[review("approval"), review("change", state="CHANGES_REQUESTED", second=2)])
        mixed = self.reconcile_during_poll("approval", approved, changed)
        self.assertEqual(mixed["decision"], "changes-requested")
        self.assertTrue(mixed["reviews_complete"])
        self.assertFalse(mixed["checks_complete"])
        self.assertFalse(any(c["state"] == "FAILURE" for c in mixed["checks"]))
        # Start a separate history for the foreground-only recovery scenario.
        (self.repo / ".git" / "orquesta" / "follow.sqlite3").unlink()
        self.set_state(green)
        last_good = self.cli("follow", "7", "--once")
        self.set_state(observation(statusCheckRollup=[check(188, "FAILURE")], latest_jobs="forbidden"))
        retained = self.cli("resume", "7", code=3)
        self.assertEqual((retained["fresh"], retained["decision"], retained["observed_at"]),
                         (False, "goal-met", last_good["observed_at"]))
        result = self.run_orquesta("wait-ci", "7", "--max-minutes", "0", cwd=self.repo)
        self.assertEqual(result.returncode, 1)
        self.assertIn(base + "188", result.stdout)

    def test_resume_preserves_newer_verified_head_against_an_older_replica(self):
        self.set_state(observation(TWO, updatedAt="2026-12-12T09:04:00Z"))
        good = self.cli("follow", "7", "--once")
        self.set_state(observation(ONE, updatedAt="2026-12-12T09:02:00Z", status="FAILURE"))
        cached = self.cli("resume", code=3)
        self.assertEqual((cached["sha"], cached["fresh"], cached["observed_at"]), (TWO, False, good["observed_at"]))
        self.assertIn("older PR update", cached["error"])

    def test_concurrent_confirmed_review_and_pr_changes_in_both_directions(self):
        self.install_actions_feed()
        yes = review("yes")
        nope = review("no", state="CHANGES_REQUESTED", second=2)
        dismiss = review("dismiss", state="DISMISSED", second=3)
        restored = review("again", second=4)
        saved = observation(review_rows=[yes])
        for goal, foreground, arriving, expected in [
                ("approval", saved, observation(review_rows=[yes, nope]), "changes-requested"),
                ("approval", saved, observation(review_rows=[yes, dismiss]), "waiting-approval"),
                ("checks", observation(reviewDecision="CHANGES_REQUESTED"), observation(), "goal-met"),
                ("approval", saved, observation(reviewDecision="REVIEW_REQUIRED"), "waiting-approval"),
                ("checks", observation(), observation(mergeStateStatus="DIRTY"), "conflict"),
                ("checks", observation(mergeStateStatus="DIRTY"), observation(), "goal-met"),
                ("checks", observation(mergeStateStatus="DIRTY", updatedAt="2026-12-12T09:04:00Z"),
                 observation(updatedAt="2026-12-12T09:02:00Z"), "conflict"),
                ("checks", observation(), observation(isDraft=True), "draft"),
                ("checks", observation(isDraft=True), observation(), "goal-met"),
                ("approval", observation(review_rows=[yes, nope, restored]), observation(review_rows=[yes, nope]), "goal-met")]:
            with self.subTest(goal=goal, expected=expected, foreground=foreground["reviewDecision"]):
                cached = self.reconcile_during_poll(goal, foreground, arriving)
                self.assertEqual(cached["decision"], expected)

    def test_unreadable_review_history_keeps_new_head_and_checks(self):
        self.install_actions_feed()
        for state, expected in (("FAILURE", "failed"), ("SUCCESS", "waiting-approval")):
            with self.subTest(state=state):
                self.set_state(observation(review_rows=[review("yes")]))
                self.assertEqual(self.cli("follow", "7", "--until", "approval", "--once")["decision"], "goal-met")
                restricted = observation(TWO, status=state, reviewDecision="APPROVED", pages="forbidden")
                self.set_state(restricted)
                current = self.cli("resume", "7")
                self.assertEqual((current["fresh"], current["sha"], current["decision"]), (True, TWO, expected))
                self.assertTrue(current["checks_complete"])
                self.assertFalse(current["reviews_complete"])
                self.assertNotIn("head_review", current)
                self.assertIn("403", current["reviews_error"])
                self.assertTrue(cmd_follow.unreadable_evidence(current))
                cached = self.reconcile_during_poll("approval", observation(review_rows=[review("yes")]), restricted)
                self.assertEqual((cached["sha"], cached["decision"], cached["reviews_complete"]), (TWO, expected, False))

    def test_all_writers_use_the_same_head_and_reopening_order(self):
        early = "2026-12-12T09:00:00Z"
        later = "2026-12-12T09:01:00Z"
        cases = [
            (observation(ONE, state="CLOSED", updatedAt=early), observation(ONE, status="FAILURE", updatedAt=later), "failed", True),
            (observation(ONE, state="CLOSED", updatedAt=early), observation(TWO, status="FAILURE", updatedAt=later), "failed", True),
            (observation(ONE, state="CLOSED", updatedAt=later), observation(ONE, updatedAt=early), "closed", False),
            (observation(ONE, state="MERGED", updatedAt=early), observation(ONE, updatedAt=later), "merged", False),
            (observation(ONE, state="MERGED", updatedAt=early), observation(TWO, state="CLOSED", updatedAt=later), "merged", False),
            (observation(TWO, updatedAt=later), observation(ONE, status="FAILURE", updatedAt=early), "goal-met", False),
        ]
        for saved, candidate, expected, fresh in cases:
            for command in ("follow", "resume", "worker"):
                with self.subTest(command=command, saved=saved["state"], expected=expected, sha=candidate["headRefOid"]):
                    expected_sha = (candidate if fresh else saved)["headRefOid"]
                    if command == "worker":
                        cached = self.reconcile_during_poll("checks", saved, candidate)
                        self.assertEqual((cached["decision"], cached["sha"]), (expected, expected_sha))
                        continue
                    self.independent_history()
                    self.set_state(saved)
                    original = self.cli("follow", "7", "--once")
                    self.set_state(candidate)
                    args = ["follow", "7", "--once"] if command == "follow" else ["resume", "7"]
                    current = self.cli(*args, code=0 if fresh else 3)
                    self.assertEqual((current["sha"], current["decision"], current["fresh"]), (expected_sha, expected, fresh))
                    if not fresh:
                        self.assertEqual(current["observed_at"], original["observed_at"])

    def test_rejected_follow_preserves_the_existing_goal_and_worker(self):
        self.set_state(observation(TWO, reviewDecision="REVIEW_REQUIRED", updatedAt="2026-12-12T09:04:00Z"))
        self.cli("follow", "7", "--until", "approval", "--require", "unit", "--once")
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("UPDATE follows SET monitor=1,owner='active',expires=?", (time.time() + 100,))
        self.set_state(observation(ONE, updatedAt="2026-12-12T09:02:00Z"))
        stale = self.cli("follow", "7", "--once", code=3)
        self.assertEqual((stale["sha"], stale["goal"], stale["required"], stale["monitoring"]),
                         (TWO, "approval", ["unit"], True))
        with closing(cmd_follow.connect(dbfile)) as db:
            self.assertEqual(cmd_follow.select(db, URL)["owner"], "active")

    def test_pagination_denial_preserves_new_head_without_crediting_the_prefix(self):
        self.install_actions_feed()
        prefix = [dict(context="status-" + str(i), state="SUCCESS") for i in range(100)]
        partial = observation(TWO, statusCheckRollup=prefix, check_pages="forbidden")
        for command in ("follow", "resume", "worker"):
            with self.subTest(command=command):
                if command == "worker":
                    result = self.reconcile_during_poll("checks", observation(), partial)
                else:
                    self.independent_history()
                    self.set_state(observation())
                    self.cli("follow", "7", "--once")
                    self.set_state(partial)
                    args = ["follow", "7", "--once"] if command == "follow" else ["resume", "7"]
                    result = self.cli(*args)
                    self.assertTrue(result["fresh"])
                self.assertEqual((result["sha"], result["decision"], result["checks_complete"]), (TWO, "unknown-checks", False))
                self.assertEqual(result["checks"], [])
                self.assertTrue(cmd_follow.unreadable_evidence(result))
                self.assertIn("403", result["checks_error"])

    def test_retired_matrix_name_is_remembered_across_credentials_and_commands(self):
        self.install_actions_feed()
        base = "https://github.com/example/project/actions/runs/42/job/"
        dropped = dict(id=51, name="windows", run_id=42, run_attempt=1, head_sha=ONE)
        active = dict(id=66, name="linux", run_id=42, run_attempt=2, head_sha=ONE)
        def check(job, outcome):
            return dict(name=job["name"], status="COMPLETED", conclusion=outcome, detailsUrl=base + str(job["id"]))
        old_failure = check(dropped, "FAILURE")
        green = observation(statusCheckRollup=[old_failure, check(active, "SUCCESS")], latest_jobs=[active], all_jobs=[dropped, active])
        restricted = observation(statusCheckRollup=[old_failure], latest_jobs="forbidden")
        for command in ("follow", "resume", "worker"):
            with self.subTest(command=command):
                if command == "worker":
                    saved = self.reconcile_during_poll("checks", green, restricted)
                else:
                    self.independent_history()
                    self.set_state(green)
                    original = self.cli("follow", "7", "--once")
                    self.set_state(restricted)
                    args = ["follow", "7", "--once"] if command == "follow" else ["resume", "7"]
                    saved = self.cli(*args, code=3)
                    self.assertEqual(saved["observed_at"], original["observed_at"])
                self.assertEqual((saved["decision"], saved["retired_action_job_ids"]), ("goal-met", [51]))
                self.assertEqual([c["name"] for c in saved["checks"]], ["linux"])
                self.assertFalse(saved["fresh"])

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
                worker_sleep(resume_from_another_session):
            cmd_follow.worker(dbfile, URL, "worker")
        new_worker.assert_called_once()
        with closing(cmd_follow.connect(dbfile)) as db:
            row = cmd_follow.select(db, URL)
            self.assertEqual(row["owner"], new_worker.call_args[0][2])
            self.assertGreater(row["expires"], time.time())

    def test_partially_unreadable_worker_persists_head_and_yields_lease_to_readable_session(self):
        self.install_actions_feed()
        self.cli("follow", "7", "--once", "--interval", "1")
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        with closing(cmd_follow.connect(dbfile)) as db:
            db.execute("UPDATE follows SET owner='restricted', monitor=1")
        job = {"id": 100, "name": "unit", "run_id": 42, "run_attempt": 1, "head_sha": TWO}
        check = {"name": "unit", "status": "COMPLETED", "conclusion": "SUCCESS",
                 "detailsUrl": "https://github.com/example/project/actions/runs/42/job/100"}
        self.set_state(observation(TWO, statusCheckRollup=[check], latest_jobs="forbidden"))

        def handover(interval):
            self.assertGreaterEqual(interval, 30)
            with closing(cmd_follow.connect(dbfile)) as db:
                row = cmd_follow.select(db, URL)
                snapshot = json.loads(row["snapshot"])
                self.assertEqual((row["expires"], snapshot["sha"], snapshot["checks_complete"]), (0, TWO, False))
                self.assertEqual(snapshot["checks"][-1]["resolution"], "unreadable")
            # An equally restricted client leaves the backing-off worker in place.
            cmd_follow.run("resume", cmd_follow.parse("resume", ["7"]))
            replacement.assert_not_called()
            self.set_state(observation(TWO, statusCheckRollup=[{**check, "status": "IN_PROGRESS", "conclusion": ""}], latest_jobs=[job], all_jobs=[job]))
            result = cmd_follow.run("resume", cmd_follow.parse("resume", ["7"]))
            self.assertTrue(result["fresh"] and result["monitoring"])
            self.assertEqual(result["decision"], "waiting-checks")

        with self.patched_environ(), mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                mock.patch.object(cmd_follow, "start_worker") as replacement, worker_sleep(handover):
            cmd_follow.worker(dbfile, URL, "restricted")
        replacement.assert_called_once()
        with closing(cmd_follow.connect(dbfile)) as db:
            row = cmd_follow.select(db, URL)
            self.assertEqual(row["owner"], replacement.call_args[0][2])
            self.assertGreater(row["expires"], time.time())

    def test_goal_can_be_met_while_another_action_remains(self):
        cases = [
            ("approval", observation(reviewDecision="APPROVED", review_rows=[review("r")], mergeStateStatus="BLOCKED"), "blocked"),
            ("checks", observation(reviewDecision="CHANGES_REQUESTED"), "changes-requested"),
        ]
        for goal, snap, action in cases:
            with self.subTest(goal=goal):
                self.set_state(snap)
                result = self.cli("follow", "7", "--until", goal, "--require", "unit")
                self.assertEqual(result["decision"], action)
                self.assertFalse(result["monitoring"])

    def test_only_current_human_opinions_from_repository_writers_meet_the_approval_goal(self):
        positive = review("a")
        cases = [
            ("", [positive], "goal-met"),
            ("APPROVED", [review("stale", sha=TWO)], "waiting-approval"),
            ("", [review("bot", kind="Bot"), review("outside", writer=False)], "waiting-approval"),
            ("", [review("ghost", kind="Mannequin"), {**positive, "author": None}], "waiting-approval"),
            ("", [review("self", user="owner")], "waiting-approval"),
            ("", [review("comment", state="COMMENTED", second=2), positive], "goal-met"),
            ("", [review("dismissed", state="DISMISSED", second=2), positive], "waiting-approval"),
            ("", [review("change", state="CHANGES_REQUESTED", second=2), positive], "changes-requested"),
            ("", [review("change", state="CHANGES_REQUESTED"), review("fixed", second=2)], "goal-met"),
            ("", [positive, review("change", user="bob", state="CHANGES_REQUESTED")], "changes-requested"),
            ("", [positive, review("tie", state="CHANGES_REQUESTED")], "waiting-approval"),
            ("REVIEW_REQUIRED", [positive], "waiting-approval"),
            ("CHANGES_REQUESTED", [positive], "changes-requested"),
        ]
        for aggregate, reviews, expected in cases:
            with self.subTest(aggregate=aggregate, reviews=[r["id"] for r in reviews]):
                self.independent_history()
                self.set_state(observation(reviewDecision=aggregate, review_rows=reviews))
                result = self.cli("follow", "7", "--until", "approval", "--once")
                self.assertEqual(result["decision"], expected)
                self.assertEqual(result["review"], aggregate)

    def test_review_pages_must_be_complete_and_tied_to_one_head(self):
        first = review_page(ONE, "", [review("a")], total=2, more=True, cursor="after-first")
        final = review_page(ONE, "", [review("b", state="DISMISSED", second=2)], total=2)
        self.set_state(observation(pages=[first, final]))
        self.assertEqual(self.cli("follow", "7", "--until", "approval", "--once")["decision"], "waiting-approval")
        queries = [arg for call in self.fake_calls("gh") for arg in call["argv"] if arg.startswith("query=")]
        self.assertTrue(queries)
        self.assertTrue(all(len(query.splitlines()) == 1 for query in queries))
        for pages in ([first], [review_page(ONE, "", [], total=1)], [first, first],
                      [first, review_page(ONE, "", [review("a")], total=2)],
                      [review_page(ONE, "APPROVED", [review("a")])], []):
            with self.subTest(pages=len(pages)):
                self.set_state(observation(pages=pages))
                partial = self.cli("resume")
                self.assertTrue(partial["fresh"] and partial["checks_complete"])
                self.assertFalse(partial["reviews_complete"])
                self.assertEqual(partial["decision"], "waiting-approval")

    def test_overlapping_external_check_runs_use_start_time_even_with_a_shared_dashboard(self):
        def item(state, start, end, url):
            return {"name": "unit", "status": "IN_PROGRESS" if end is None else "COMPLETED",
                    "conclusion": state, "detailsUrl": "https://ci.example/" + url,
                    "startedAt": f"2026-12-12T09:{start:02}:00Z",
                    "completedAt": f"2026-12-12T09:{end:02}:00Z" if end is not None else None}
        for reused in (False, True):
            with self.subTest(reused=reused):
                self.independent_history()
                older = item("SUCCESS", 1, 10, "dashboard" if reused else "1")
                newer = item("FAILURE", 5, 6, "dashboard" if reused else "2")
                pending = item(None, 11, None, "dashboard" if reused else "3")
                done = item("SUCCESS", 11, 12, "dashboard" if reused else "3")
                self.set_state(observation(statusCheckRollup=[older]))
                self.assertEqual(self.cli("follow", "7", "--require", "unit", "--once")["decision"], "goal-met")
                for check, goal in ((newer, "failed"), (older, "failed"), (pending, "waiting-checks"), (done, "goal-met")):
                    self.set_state(observation(statusCheckRollup=[check]))
                    self.assertEqual(self.cli("resume")["decision"], goal)
        # A single response can contain both executions under the same dashboard.
        # The slower completion must not become the watermark on the next poll.
        for reverse in (False, True):
            self.independent_history()
            rows = [item("FAILURE", 1, 10, "dashboard"), item("SUCCESS", 5, 6, "dashboard")]
            self.set_state(observation(statusCheckRollup=rows[::-1] if reverse else rows))
            self.cli("follow", "7", "--once")
            self.set_state(observation(statusCheckRollup=[rows[1]]))
            self.assertEqual(self.cli("resume")["decision"], "goal-met")
            self.set_state(observation(statusCheckRollup=[rows[0]]))
            self.assertEqual(self.cli("resume")["decision"], "goal-met")

    def test_missing_external_run_cannot_clear_an_unresolved_check(self):
        lint = {"name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS", "detailsUrl": "https://ci.example/lint"}
        for times in ({}, {"startedAt": "2026-12-12T09:00:00Z", "completedAt": "2026-12-12T09:10:00Z"}):
            with self.subTest(times=times):
                self.independent_history()
                failed = {**lint, "name": "unit", "conclusion": "FAILURE", "detailsUrl": "https://ci.example/unit", **times}
                self.set_state(observation(statusCheckRollup=[failed, lint]))
                self.assertEqual(self.cli("follow", "7", "--once")["decision"], "failed")
                self.set_state(observation(statusCheckRollup=[lint]))
                for _ in range(2):
                    rejected = self.cli("resume")
                    self.assertEqual((rejected["decision"], rejected["checks_complete"]), ("unknown-checks", False))
                self.set_state(observation(statusCheckRollup=[{**failed, "startedAt": "2026-12-12T09:11:00Z",
                    "completedAt": "2026-12-12T09:12:00Z", "conclusion": "SUCCESS"}, lint]))
                self.assertEqual(self.cli("resume")["decision"], "goal-met")

    def test_head_order_uses_corroborating_review_page_pr_updates(self):
        def record(head, first, reviewed=None):
            page = review_page(head, "", [])
            if reviewed is not None:
                page["data"]["repository"]["pullRequest"]["updatedAt"] = f"2026-12-12T00:{reviewed:02}:00Z"
            return observation(head, updatedAt=f"2026-12-12T00:{first:02}:00Z",
                               pages=[page] if reviewed is not None else [], status="IN_PROGRESS")
        self.set_state(record(ONE, 10, 30))
        initial = self.cli("follow", "7", "--until", "approval", "--once")
        self.set_state(record(TWO, 20, 25))
        stale = self.cli("resume", code=3)
        self.assertEqual((stale["sha"], stale["observed_at"]), (ONE, initial["observed_at"]))
        self.set_state(record(ONE, 12))  # Even a newly restricted observer must preserve the verified head clock.
        self.assertFalse(self.cli("resume")["reviews_complete"])
        self.set_state(record(TWO, 20))
        self.assertFalse(self.cli("resume", code=3)["fresh"])
        self.set_state(record(TWO, 20, 35))
        accepted = self.cli("resume")
        self.assertEqual((accepted["sha"], accepted["fresh"]), (TWO, True))

    def test_status_versions_survive_stale_and_partial_observations(self):
        self.install_actions_feed()
        def status(outcome, minute):
            row = {"context": "unit", "state": outcome, "targetUrl": f"https://ci.example/build/{minute}"}
            if minute is not None:
                row["createdAt"] = f"2026-12-12T09:{minute:02}:00Z"
            return row

        def check_run(outcome, minute):
            row = {"name": "unit", "workflowName": "external", "status": "COMPLETED", "conclusion": outcome,
                   "startedAt": "2026-12-12T08:00:00Z", "detailsUrl": "https://ci.example/check/1"}
            if minute is not None:
                row["completedAt"] = f"2026-12-12T09:{minute:02}:00Z"
            return row

        for factory in (status, check_run):
            with self.subTest(kind=factory.__name__):
                self.independent_history()
                self.set_state(observation(statusCheckRollup=[factory("FAILURE", 10)]))
                self.assertEqual(self.cli("follow", "7", "--once")["decision"], "failed")
                self.set_state(observation(details_denied=True))
                self.assertFalse(self.cli("resume")["checks_complete"])
                if factory is status:
                    self.set_state(observation(statusCheckRollup=[{"context": "lint", "state": "SUCCESS"}]))
                    self.assertEqual(self.cli("resume")["decision"], "unknown-checks")
                for minute in (0, None, 10):
                    self.set_state(observation(statusCheckRollup=[factory("SUCCESS", minute)]))
                    self.assertNotEqual(self.cli("resume")["decision"], "goal-met")
                self.set_state(observation(statusCheckRollup=[factory("SUCCESS", 12)]))
                self.assertEqual(self.cli("resume")["decision"], "goal-met")
                self.set_state(observation(statusCheckRollup=[factory("FAILURE", 2)]))
                self.assertEqual(self.cli("resume")["decision"], "goal-met")
                self.set_state(observation(TWO, statusCheckRollup=[factory("FAILURE", 0)]))
                self.assertEqual(self.cli("resume")["decision"], "failed")

    def test_disagreeing_review_head_is_retried_before_crediting_any_checks(self):
        self.set_state(observation(review_rows=[review("first")]))
        old = self.cli("follow", "7", "--until", "approval", "--once")
        new_pages = [review_page(TWO, "", [review("new", sha=TWO)])]
        self.set_state(observation(status="FAILURE", pages=new_pages))
        for args in (("resume",), ("follow", "7", "--until", "approval", "--once")):
            with self.subTest(args=args):
                stale = self.cli(*args, code=3)
                self.assertFalse(stale["fresh"])
                self.assertEqual((stale["observed_at"], stale["sha"], stale["decision"]),
                                 (old["observed_at"], ONE, old["decision"]))
        first, second = observation(), observation(TWO, status="FAILURE")
        with mock.patch.object(cmd_follow, "ejecutar_gh", side_effect=[first, new_pages, second, new_pages]) as transport:
            refreshed = cmd_follow.observe(URL, confirm_approval=True)
        self.assertEqual(transport.call_count, 4)
        self.assertEqual((refreshed["sha"], refreshed["head_review"], refreshed["checks"][0]["state"]),
                         (TWO, "APPROVED", "FAILURE"))
        damaged_page = [{**new_pages[0], "errors": [{"message": "cannot read reviews"}]}]
        with mock.patch.object(cmd_follow, "ejecutar_gh", side_effect=[first, damaged_page, second, new_pages]):
            self.assertEqual(cmd_follow.observe(URL, confirm_approval=True)["sha"], TWO)
        denied = cmd_follow.GhFalla("HTTP 403 reviews unavailable")
        with mock.patch.object(cmd_follow, "ejecutar_gh", side_effect=[first, new_pages, second, denied]):
            partial = cmd_follow.observe(URL, confirm_approval=True)
        self.assertEqual((partial["sha"], partial["reviews_complete"], partial["checks"][0]["state"]),
                         (TWO, False, "FAILURE"))
        with mock.patch.object(cmd_follow, "ejecutar_gh", side_effect=[first, new_pages, first, denied]):
            with self.assertRaises(cmd_follow.WorkflowError):
                cmd_follow.observe(URL, confirm_approval=True)
        self.independent_history()
        error = self.run_orquesta("follow", "7", "--until", "approval", "--once", "--json", cwd=self.repo)
        self.assertEqual(error.returncode, 3)
        self.assertFalse(error.stdout.strip())
        self.assertIn("head changed", error.stderr)

    def test_new_attempt_and_unrelated_check_have_independent_clocks(self):
        self.install_actions_feed()
        base = "https://github.com/example/project/actions/runs/7/job/"
        def data(job, attempt, outcome, minute):
            return {"name": "unit", "run_id": 7, "head_sha": ONE, "id": job, "run_attempt": attempt}, {
                "name": "unit", "status": "COMPLETED", "conclusion": outcome, "detailsUrl": base + str(job),
                "completedAt": f"2026-12-12T09:{minute:02}:00Z"}
        def status(state, minute):
            return {"context": "deploy", "state": state, "targetUrl": "https://ci.example/deploy",
                    "startedAt": f"2026-12-12T09:{minute:02}:00Z"}
        first, red = data(100, 1, "FAILURE", 10)
        second, green = data(200, 2, "SUCCESS", 10)
        self.set_state(observation(statusCheckRollup=[status("SUCCESS", 5), red], latest_jobs=[first], all_jobs=[first]))
        self.assertEqual(self.cli("follow", "7", "--once")["decision"], "failed")
        self.set_state(observation(statusCheckRollup=[status("FAILURE", 2), red, green], latest_jobs=[second],
                                   all_jobs=[first, second]))
        recovered = self.cli("resume")
        self.assertEqual(recovered["decision"], "goal-met")
        self.assertEqual({c["link"] for c in recovered["checks"]}, {base + "200", "https://ci.example/deploy"})
        self.independent_history()
        def other_run(service, outcome, minute):
            return {"name": "unit", "status": "COMPLETED", "conclusion": outcome,
                    "detailsUrl": "https://" + service + "/job/1", "completedAt": f"2026-12-12T09:{minute:02}:00Z"}
        self.set_state(observation(statusCheckRollup=[other_run("build.example", "SUCCESS", 10)]))
        self.assertEqual(self.cli("follow", "7", "--once")["decision"], "goal-met")
        self.set_state(observation(statusCheckRollup=[other_run("second.example", "FAILURE", 2)]))
        self.assertEqual(self.cli("resume")["decision"], "failed")

    def test_approval_lookup_is_only_needed_while_waiting_for_human_review(self):
        self.set_state(observation(pages=[]))
        self.assertEqual(self.cli("follow", "7", "--once")["decision"], "goal-met")
        self.assertEqual(self.cli("follow", "7", "--until", "merge", "--once")["decision"], "waiting-merge")
        self.set_state(observation(reviewDecision="REVIEW_REQUIRED", pages=[]))
        self.assertEqual(self.cli("follow", "7", "--until", "approval", "--once")["decision"], "waiting-approval")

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
        query = next(arg for call in self.fake_calls("gh") for arg in call["argv"] if arg.startswith("query="))
        self.assertIn("completedAt", query)
        self.assertEqual(len(query.splitlines()), 1)

    def test_terminal_pr_supersedes_cached_open_when_actions_history_is_forbidden(self):
        self.fake("gh", """
            if ARGV[:2] == ["pr", "view"]:
                print(open(os.environ["TEST_PR_STATE"]).read())
            else:
                print("HTTP 403: Actions jobs are unavailable", file=sys.stderr)
                sys.exit(1)
        """)
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state=state):
                self.independent_history()
                self.set_state(observation(reviewDecision="REVIEW_REQUIRED"))
                self.cli("follow", "7", "--until", "approval", "--once")
                dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
                with closing(cmd_follow.connect(dbfile)) as db:
                    db.execute("UPDATE follows SET monitor=1, owner='worker', expires=?", (time.time() + 120,))
                raw = observation(TWO, state=state)
                link = "https://github.com/example/project/actions/runs/42/job/"
                job = raw["statusCheckRollup"][0]
                raw["statusCheckRollup"] = [{**job, "detailsUrl": link + "100"}, {**job, "detailsUrl": link + "101"}]
                self.set_state(raw)
                result = self.cli("resume")
                self.assertEqual((result["decision"], result["sha"], result["fresh"]), (state.lower(), TWO, True))
                self.assertFalse(result["monitoring"] or result["checks_complete"])
                self.assertEqual(result["checks"], [])
                self.assertIn("403", result["checks_error"])
                with closing(cmd_follow.connect(dbfile)) as db:
                    self.assertIsNone(cmd_follow.select(db, URL)["owner"])
                self.set_state(observation(TWO, state=state, status="FAILURE"))
                detailed = self.cli("resume")
                self.assertTrue(detailed["checks_complete"])
                self.assertEqual(detailed["checks"][0]["state"], "FAILURE")

    def test_latest_jobs_cannot_erase_pending_check_or_hide_an_unambiguous_failure(self):
        job_link = "https://github.com/example/project/actions/runs/42/job/"
        self.fake("gh", """
            data = json.load(open(os.environ["TEST_PR_STATE"]))
            if ARGV[:2] == ["pr", "view"]:
                print(json.dumps(data))
            elif ARGV[0] == "api" and any(arg.endswith("/runs/42/jobs") for arg in ARGV):
                if data["latest"] == "forbidden":
                    print("HTTP 403: Actions jobs are unavailable", file=sys.stderr)
                    sys.exit(1)
                print(json.dumps([{"total_count": len(data["latest"]), "jobs": data["latest"]}]))
            else:
                sys.exit(1)
        """)
        def wait(minutes="0"):
            return self.run_orquesta("wait-ci", "7", "--interval", "0", "--max-minutes", minutes, cwd=self.repo)

        active = {"id": 101, "name": "lint", "run_id": 42, "head_sha": ONE}
        lint = {"name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS"}
        unit = {"name": "unit", "status": "IN_PROGRESS", "detailsUrl": job_link + "100"}
        for latest, passing in (([], lint), ([active], {**lint, "detailsUrl": job_link + "101"})):
            with self.subTest(latest=latest):
                self.set_state(observation(statusCheckRollup=[unit, passing], latest=latest))
                result = self.cli("follow", "7", "--once")
                self.assertEqual(result["decision"], "waiting-checks")
                self.assertIn("IN_PROGRESS", [check["state"] for check in result["checks"]])
                self.assertEqual(wait().returncode, 2)

        failed = {**unit, "status": "COMPLETED", "conclusion": "FAILURE"}
        self.set_state(observation(statusCheckRollup=[failed], latest="forbidden"))
        failure = wait("1")
        self.assertEqual(failure.returncode, 1, failure.stderr)
        self.assertIn(job_link + "100", failure.stdout)
        self.assertEqual(self.cli("resume")["decision"], "failed")

        for unpublished in ([], "forbidden"):
            with self.subTest(unpublished=unpublished):
                self.set_state(observation(statusCheckRollup=[{**failed, "conclusion": "SUCCESS"}, lint], latest=unpublished))
                self.assertNotEqual(wait().returncode, 0)
                unresolved = self.cli("resume")
                self.assertTrue(unresolved["fresh"])
                self.assertFalse(unresolved["checks_complete"])
                self.assertEqual(unresolved["decision"], "unknown-checks" if unpublished == "forbidden" else "waiting-checks")
        mismatched = [{**active, "id": 100}]
        self.set_state(observation(statusCheckRollup=[unit, lint], latest=mismatched))
        self.assertFalse(self.cli("resume")["checks_complete"])

    def install_actions_feed(self):
        self.fake("gh", """
            data = json.load(open(os.environ["TEST_PR_STATE"]))
            if ARGV[:2] == ["pr", "view"]:
                if data.get("details_denied"):
                    fields = ARGV[-1].split(",")
                    if "statusCheckRollup" in fields or "updatedAt" not in fields:
                        print("HTTP 403: PR details are unavailable", file=sys.stderr)
                        sys.exit(1)
                    print(json.dumps({key: data[key] for key in fields}))
                    sys.exit(0)
                print(json.dumps(data))
            elif ARGV == ["api", "--hostname", "github.com", "repos/example/project/pulls/7"]:
                rest = data.get("rest_identity", "forbidden")
                if rest == "forbidden":
                    print("HTTP 403: REST pull identity is unavailable", file=sys.stderr)
                    sys.exit(1)
                print(json.dumps(rest))
            elif ARGV[:2] == ["api", "graphql"] and "number=7" in ARGV:
                if data["pages"] == "forbidden":
                    print("HTTP 403: review history is unavailable", file=sys.stderr)
                    sys.exit(1)
                print(json.dumps(data["pages"]))
            elif ARGV[:2] == ["api", "graphql"] and data.get("check_pages") == "forbidden":
                print("HTTP 403: cannot read later check pages", file=sys.stderr)
                sys.exit(1)
            elif ARGV[0] == "api" and any(arg.endswith("/jobs") for arg in ARGV):
                key = "all_jobs" if any("filter=all" in arg for arg in ARGV) else "latest_jobs"
                jobs = data[key]
                if jobs == "forbidden":
                    print("HTTP 403: forbidden", file=sys.stderr)
                    sys.exit(1)
                if "publish_after" in data and key == "latest_jobs":
                    with open(LOG) as log:
                        polls = sum(any("filter=latest" in arg for arg in json.loads(line)["argv"]) for line in log)
                    if polls <= data["publish_after"]:
                        jobs = []
                print(json.dumps([dict(total_count=len(jobs),jobs=jobs)]))
            else:
                sys.exit(1)
        """)

    def test_current_and_historical_attempts_must_agree_before_settling_a_rerun(self):
        self.install_actions_feed()
        def job(number, attempt):
            return {"id": number, "name": "unit", "run_id": 42, "run_attempt": attempt, "head_sha": ONE}

        def item(job, outcome):
            return {"name": "unit", "status": "COMPLETED", "conclusion": outcome,
                    "detailsUrl": f"https://github.com/example/project/actions/runs/42/job/{job['id']}"}

        def wait(minutes="0"):
            return self.run_orquesta("wait-ci", "7", "--interval", "0", "--max-minutes", minutes, cwd=self.repo)

        # Job IDs are opaque, including when a newer attempt has a smaller ID.
        old, new = job(201, 1), job(105, 2)
        for older, newer, settled in (("SUCCESS", "FAILURE", "failed"), ("FAILURE", "SUCCESS", "goal-met")):
            rollup = [item(old, older), item(new, newer)]
            self.set_state(observation(statusCheckRollup=rollup, latest_jobs=[old], all_jobs=[old, new]))
            uncertain = self.cli("follow", "7", "--once")
            self.assertEqual((uncertain["decision"], uncertain["checks_complete"]), ("waiting-checks", False))
            self.assertEqual(wait().returncode, 2)
            self.set_state(observation(statusCheckRollup=rollup, latest_jobs=[new], all_jobs=[old, new]))
            result = self.cli("resume")
            self.assertEqual((result["decision"], result["checks_complete"]), (settled, True))
            self.assertEqual(wait().returncode, 1 if settled == "failed" else 0)

        external = {"context": "external", "state": "FAILURE", "targetUrl": "https://checks.example/failure"}
        self.set_state(observation(statusCheckRollup=[item(new, "SUCCESS"), external], latest_jobs="forbidden"))
        result = self.cli("resume")
        self.assertEqual((result["decision"], result["fresh"], result["checks_complete"]), ("failed", True, False))
        failure = wait("1")
        self.assertEqual(failure.returncode, 1, failure.stderr)
        self.assertIn(external["targetUrl"], failure.stdout)
        self.assertIn("403", failure.stderr)
        self.set_state(observation(state="MERGED", statusCheckRollup=[item(new, "SUCCESS"), external], latest_jobs="forbidden"))
        terminal = self.cli("resume")
        self.assertEqual((terminal["decision"], terminal["fresh"], terminal["checks_complete"]), ("merged", True, False))
        self.assertEqual([check["state"] for check in terminal["checks"]], ["FAILURE"])

        before = len(self.fake_calls("gh"))
        latest_queries = sum(any("filter=latest" in a for a in c["argv"]) for c in self.fake_calls("gh"))
        self.set_state(observation(statusCheckRollup=[item(new, "SUCCESS")], latest_jobs=[new], all_jobs=[old, new],
                                   publish_after=latest_queries + 4))
        self.assertEqual(wait("1").returncode, 0)
        polls = [c["argv"] for c in self.fake_calls("gh")[before:]]
        self.assertEqual(sum(any("filter=latest" in a for a in call) for call in polls), 5)
        self.assertEqual(sum(any("filter=all" in arg for arg in call) for call in polls), 1)

    def test_three_attempts_and_unreadable_run_membership(self):
        self.install_actions_feed()
        def job(name, ident, attempt):
            return {"id": ident, "name": name, "run_id": 42, "run_attempt": attempt, "head_sha": ONE}

        def check(job, outcome):
            return {"name": job["name"], "status": "COMPLETED", "conclusion": outcome,
                    "detailsUrl": f"https://github.com/example/project/actions/runs/42/job/{job['id']}"}

        def wait(limit):
            return self.run_orquesta("wait-ci", "7", "--interval", "0", "--max-minutes", limit, cwd=self.repo)

        first, second, third = job("unit", 10, 1), job("unit", 20, 2), job("lint", 30, 3)
        for attempt in (None, 1):
            ordinary = {**first, "run_attempt": attempt}
            self.set_state(observation(statusCheckRollup=[check(first, "SUCCESS")], latest_jobs=[ordinary], all_jobs=[ordinary]))
            before = len(self.fake_calls("gh"))
            self.assertEqual(wait("0").returncode, 0)
            self.assertTrue(any("filter=all" in arg for call in self.fake_calls("gh")[before:] for arg in call["argv"]))
        # Older GitHub responses omit run_attempt. Identifiers alone cannot order same-name jobs.
        unit, other = ({k: v for k, v in job.items() if k != "run_attempt"} for job in (first, second))
        for history, outcome, expected in (([unit], "SUCCESS", "goal-met"), ([unit], "FAILURE", "failed"),
                                           ([unit, other], "SUCCESS", "waiting-checks"),
                                           ([unit, other], "FAILURE", "waiting-checks"),
                                           ("forbidden", "SUCCESS", "unknown-checks")):
            with self.subTest(history=history, outcome=outcome):
                self.set_state(observation(statusCheckRollup=[check(unit, outcome)], latest_jobs=[unit], all_jobs=history))
                self.assertEqual(self.cli("follow", "7", "--once")["decision"], expected)
                result = wait("1" if history == "forbidden" else "0")
                self.assertEqual(result.returncode, {"goal-met": 0, "failed": 1, "waiting-checks": 2, "unknown-checks": 3}[expected])
        for attempt in (None, 1, 2):
            with self.subTest(hidden_attempt=attempt):
                retained = first if attempt != 2 else second
                rows = [check(retained, "SUCCESS"), check(third, "SUCCESS")]
                self.set_state(observation(statusCheckRollup=rows, latest_jobs=[{**retained, "run_attempt": attempt}, third],
                                           all_jobs=[first, second, third]))
                result = self.cli("follow", "7", "--once")
                self.assertEqual(result["decision"], "goal-met" if attempt == 2 else "waiting-checks")
                self.assertEqual(wait("0").returncode, 0 if attempt == 2 else 2)
        # A job current in both APIs still has a definite result when a different job hasn't reached the rollup.
        independent = job("unit", 25, 1)
        for sibling in (job("lint", 30, 1), third):
            with self.subTest(unpublished_sibling=sibling["run_attempt"]):
                row = check(independent, "FAILURE")
                self.set_state(observation(statusCheckRollup=[row], latest_jobs=[independent, sibling], all_jobs=[independent, sibling]))
                result = self.cli("resume")
                self.assertEqual((result["decision"], result["checks_complete"]), ("failed", False))
                failure = wait("1")
                self.assertEqual(failure.returncode, 1, failure.stderr)
                self.assertIn(row["detailsUrl"], failure.stdout)
        for older, newer, settled in (("SUCCESS", "FAILURE", "failed"), ("FAILURE", "SUCCESS", "goal-met")):
            for selected, outcome in ((first, "waiting-checks"), (second, settled)):
                with self.subTest(older=older, selected=selected["id"]):
                    rollup = [check(first, older), check(second, newer), check(third, "SUCCESS")]
                    self.set_state(observation(statusCheckRollup=rollup, latest_jobs=[selected, third], all_jobs=[first, second, third]))
                    result = self.cli("follow", "7", "--once")
                    self.assertEqual(result["decision"], outcome)
                    self.assertEqual(wait("0").returncode, {"waiting-checks": 2, "failed": 1, "goal-met": 0}[outcome])
        # These fresh IDs have no previously witnessed retirement at this head.
        self.independent_history()
        first, second, third = job("unit", 40, 1), job("unit", 50, 2), job("lint", 60, 3)
        # A competing result of the same name prevents attributing the failure to the current attempt.
        for repeat, expected in ((False, 1), (True, 3)):
            with self.subTest(competing_name=repeat):
                rows = [check(first, "FAILURE"), check(third, "SUCCESS")]
                if repeat:
                    rows.append(check(second, "SUCCESS"))
                self.set_state(observation(statusCheckRollup=rows, latest_jobs="forbidden"))
                failure = wait("1")
                self.assertEqual(failure.returncode, expected, failure.stderr)
                if not repeat:
                    self.assertIn(rows[0]["detailsUrl"], failure.stdout)
                    self.assertEqual(self.cli("follow", "7", "--once")["decision"], "failed")
        rows = [check(first, "FAILURE"), check(third, "SUCCESS")]
        for selected, expected in ((first, 1), (third, 3)):
            with self.subTest(history_forbidden_latest=selected["id"]):
                self.set_state(observation(statusCheckRollup=rows, latest_jobs=[selected], all_jobs="forbidden"))
                failure = wait("1")
                self.assertEqual(failure.returncode, expected, failure.stderr)
                if expected == 1:
                    self.assertIn(rows[0]["detailsUrl"], failure.stdout)
                    self.assertEqual(self.cli("resume")["decision"], "failed")
        for limit in ("1", "inf"):
            with self.subTest(all_green_403=limit):
                self.set_state(observation(statusCheckRollup=[check(first, "SUCCESS"), check(third, "SUCCESS")], latest_jobs="forbidden"))
                before = len(self.fake_calls("gh"))
                denied = wait(limit)
                self.assertEqual(denied.returncode, 3)
                self.assertIn("403", denied.stderr)
                calls = self.fake_calls("gh")[before:]
                self.assertEqual(sum(any("filter=latest" in arg for arg in c["argv"]) for c in calls), 3)

    def test_approval_monitor_waits_until_homonymous_required_checks_are_confirmed(self):
        self.install_actions_feed()
        action = {"id": 100, "name": "unit", "run_id": 42, "run_attempt": 1, "head_sha": ONE}
        checks = [{"name": "unit", "status": "COMPLETED", "conclusion": "SUCCESS",
                   "detailsUrl": "https://github.com/example/project/actions/runs/42/job/100"},
                  {"context": "unit", "state": "SUCCESS", "targetUrl": "https://checks.example/green"}]
        for inaccessible in ([], "forbidden"):
            with self.subTest(membership=inaccessible), self.patched_environ(), \
                    mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), mock.patch.object(cmd_follow, "start_worker") as worker:
                opts = ["7", "--until", "approval", "--require", "unit"]
                self.set_state(observation(statusCheckRollup=checks, review_rows=[review("approved")], latest_jobs=inaccessible))
                waiting = cmd_follow.run("follow", cmd_follow.parse("follow", opts))
                self.assertEqual((waiting["decision"], waiting["head_review"], waiting["monitoring"]), ("waiting-checks", "APPROVED", True))
                worker.assert_called_once()
                self.set_state(observation(statusCheckRollup=checks, review_rows=[review("approved")], latest_jobs=[action], all_jobs=[action]))
                complete = cmd_follow.run("resume", cmd_follow.parse("resume", []))
                self.assertEqual((complete["decision"], complete["monitoring"]), ("goal-met", False))

    def test_identity_only_records_the_head_and_labels_the_previous_result(self):
        self.install_actions_feed()
        full = observation(ONE, updatedAt="2026-12-12T09:01:00Z")
        partial = observation(TWO, updatedAt="2026-12-12T09:02:00Z", details_denied=True)
        for command in ("follow", "resume", "worker"):
            with self.subTest(command=command):
                if command == "worker":
                    result = self.reconcile_during_poll("checks", full, partial)
                else:
                    self.independent_history()
                    self.set_state(full)
                    saved = self.cli("follow", "7", "--once")
                    self.set_state(partial)
                    args = ["follow", "7", "--once"] if command == "follow" else ["resume", "7"]
                    result = self.cli(*args)
                    self.assertTrue(result["fresh"])
                    self.assertEqual(result["historical_result"]["observed_at"], saved["observed_at"])
                    repeated = self.cli("resume", "7")
                    self.assertEqual(repeated["historical_result"], result["historical_result"])
                    self.set_state("offline")
                    offline = self.cli("resume", "7", code=3)
                    self.assertEqual((offline["fresh"], offline["sha"], offline["observed_at"]),
                                     (False, TWO, repeated["observed_at"]))
                self.assertEqual((result["sha"], result["state"], result["decision"], result["checks"]),
                                 (TWO, "OPEN", "unknown-checks", []))
                self.assertTrue(result["identity_only"] and cmd_follow.unreadable_evidence(result))
                self.assertFalse(result["checks_complete"] or result["reviews_complete"])
                self.assertIsNone(result["review"])
                self.assertIsNone(result["merge"])
                self.assertEqual((result["historical_result"]["sha"], result["historical_result"]["decision"]), (ONE, "goal-met"))
                self.assertIn("403", result["checks_error"])
                self.set_state(observation(TWO, status="FAILURE", updatedAt=partial["updatedAt"]))
                restored = self.cli("resume", "7")
                self.assertEqual((restored["decision"], restored["checks_complete"]), ("failed", True))
                self.assertNotIn("historical_result", restored)

    def test_all_writers_order_identity_only_terminal_observations(self):
        self.install_actions_feed()
        early, late = "2026-12-12T09:01:00Z", "2026-12-12T09:03:00Z"
        for saved_sha, closed_sha, terminal_time, accepted in ((TWO, ONE, early, False), (TWO, TWO, early, False),
                                                                (ONE, TWO, late, True)):
            full = observation(saved_sha, updatedAt=early if accepted else late)
            partial = observation(closed_sha, state="CLOSED", updatedAt=terminal_time, details_denied=True)
            for command in ("follow", "resume", "worker"):
                with self.subTest(saved=saved_sha, closed=closed_sha, command=command):
                    if command == "worker":
                        result = self.reconcile_during_poll("checks", full, partial)
                    else:
                        self.independent_history()
                        self.set_state(full)
                        original = self.cli("follow", "7", "--once")
                        self.set_state(partial)
                        args = ["follow", "7", "--once"] if command == "follow" else ["resume", "7"]
                        result = self.cli(*args, code=0 if accepted else 3)
                        self.assertEqual(result["fresh"], accepted)
                        if not accepted:
                            self.assertEqual(result["observed_at"], original["observed_at"])
                    expected = (closed_sha, "closed") if accepted else (saved_sha, "goal-met")
                    self.assertEqual((result["sha"], result["decision"]), expected)

    def test_same_second_identity_changes_require_independent_agreement(self):
        self.install_actions_feed()
        stamp = "2026-12-12T09:00:00Z"
        dbfile = self.repo / ".git" / "orquesta" / "follow.sqlite3"
        def rest(sha, state, updated=stamp):
            return {"number": 7, "html_url": URL, "head": {"sha": sha}, "merged": state == "MERGED",
                    "state": "open" if state == "OPEN" else "closed", "updated_at": updated}
        cases = [
            # The primary replica repeats its stale response; REST independently still sees B open.
            (TWO, "OPEN", ONE, "CLOSED", rest(TWO, "OPEN"), False),
            (TWO, "OPEN", ONE, "CLOSED", "forbidden", False),
            (TWO, "OPEN", ONE, "CLOSED", rest(ONE, "CLOSED"), True),
            (ONE, "CLOSED", TWO, "OPEN", rest(TWO, "OPEN"), True),
            (ONE, "CLOSED", TWO, "OPEN", rest(ONE, "CLOSED"), False),
            (TWO, "OPEN", TWO, "CLOSED", rest(TWO, "OPEN"), False),
            (TWO, "OPEN", ONE, "OPEN", rest(TWO, "OPEN"), False),
            (ONE, "OPEN", ONE, "MERGED", rest(ONE, "CLOSED"), False),
            (ONE, "OPEN", ONE, "MERGED", rest(ONE, "MERGED"), True),
            (ONE, "OPEN", ONE, "CLOSED", rest(ONE, "CLOSED", "2026-12-12T08:59:59Z"), False),
        ]
        for restricted in (False, True):
            for old_sha, old_state, sha, state, secondary, accepted in cases:
                for command in ("follow", "resume", "worker"):
                    with self.subTest(command=command, restricted=restricted, prior=(old_sha, old_state),
                                      reported=(sha, state), rest=secondary):
                        self.independent_history()
                        self.set_state(observation(old_sha, state=old_state, status="IN_PROGRESS", updatedAt=stamp))
                        prior = self.cli("follow", "7", "--until", "merge", "--once")
                        with closing(cmd_follow.connect(dbfile)) as db:
                            db.execute("UPDATE follows SET monitor=1,owner='worker',expires=?", (time.time() + 120,))
                        self.set_state(observation(sha, state=state, status="IN_PROGRESS", updatedAt=stamp,
                                                   details_denied=restricted, rest_identity=secondary))
                        before = len(self.fake_calls("gh"))
                        polls = []
                        if command == "worker":
                            def paused(_):
                                with closing(cmd_follow.connect(dbfile)) as db:
                                    row = cmd_follow.select(db, URL)
                                    polls.append((row["owner"], row["expires"]))
                                    if len(polls) == 2:
                                        db.execute("UPDATE follows SET monitor=0")
                            with self.patched_environ(), worker_sleep(paused):
                                cmd_follow.worker(dbfile, URL, "worker")
                            with closing(cmd_follow.connect(dbfile)) as db:
                                row = cmd_follow.select(db, URL)
                                result = {**json.loads(row["snapshot"]), "observed_at": row["observed"]}
                            if not accepted:
                                self.assertEqual(len(polls), 2)
                                self.assertTrue(all(owner for owner, _ in polls))
                                self.assertEqual(all(expiry > time.time() for _, expiry in polls), secondary != "forbidden")
                            elif state in cmd_follow.TERMINAL:
                                self.assertFalse(polls)
                        else:
                            args = ["follow", "7", "--until", "merge", "--once"] if command == "follow" else ["resume", "7", "--stop"]
                            if not accepted:
                                # A rejected follow must leave an existing monitor in place.
                                args = ["follow", "7", "--once"] if command == "follow" else ["resume", "7"]
                            result = self.cli(*args, code=0 if accepted else 3)
                            self.assertEqual(result["fresh"], accepted)
                            if not accepted:
                                self.assertTrue(result["monitoring"])
                        expected = (sha, state) if accepted else (old_sha, old_state)
                        self.assertEqual((result["sha"], result["state"]), expected)
                        if not accepted:
                            self.assertEqual(result["observed_at"], prior["observed_at"])
                        rest_calls = [c["argv"] for c in self.fake_calls("gh")[before:]
                                      if c["argv"][-1] == "repos/example/project/pulls/7"]
                        self.assertEqual(len(rest_calls), 2 if command == "worker" and not accepted else 1)

    def test_late_rest_confirmation_cannot_overwrite_a_newer_observer(self):
        self.install_actions_feed()
        stamp = "2026-12-12T09:00:00Z"
        self.set_state(observation(TWO, status="IN_PROGRESS", updatedAt=stamp))
        self.cli("follow", "7", "--until", "merge", "--once")
        terminal = observation(ONE, state="CLOSED", updatedAt=stamp,
                               rest_identity={"number": 7, "html_url": URL, "head": {"sha": ONE},
                                              "state": "closed", "merged": False, "updated_at": stamp})
        self.set_state(terminal)
        third = "c" * 40
        github_rest = cmd_follow.rest_identity
        options = cmd_follow.parse("resume", ["7"])
        competitor = {}

        def during_lookup(snapshot, previous_time):
            self.set_state(observation(third, status="IN_PROGRESS", updatedAt="2026-12-12T09:00:02Z"))
            competitor.update(cmd_follow.run("resume", options))
            self.set_state(terminal)
            return github_rest(snapshot, previous_time)

        with self.patched_environ(), mock.patch.object(cmd_follow, "repo_root", return_value=self.repo), \
                mock.patch.object(cmd_follow, "rest_identity", side_effect=during_lookup) as lookup:
            result = cmd_follow.run("resume", options)
        lookup.assert_called_once()
        self.assertEqual((result["fresh"], result["sha"], result["state"], result["observed_at"]),
                         (False, third, "OPEN", competitor["observed_at"]))

    def test_incomplete_identity_cannot_replace_a_timestamped_observation(self):
        self.install_actions_feed()
        self.set_state(observation(TWO, updatedAt="2026-12-12T09:03:00Z"))
        previous = self.cli("follow", "7", "--once")
        self.set_state(observation(ONE, updatedAt=None, state="CLOSED", details_denied=True))
        rejected = self.cli("resume", "7", code=3)
        self.assertEqual((rejected["fresh"], rejected["sha"], rejected["observed_at"]), (False, TWO, previous["observed_at"]))
        self.assertIn("missing update time", rejected["error"])

    def test_fallback_failure_is_scoped_to_the_actions_run_and_job(self):
        self.install_actions_feed()
        def action(name, run, ident, outcome):
            return dict(name=name, status="COMPLETED", conclusion=outcome,
                        detailsUrl=f"https://github.com/example/project/actions/runs/{run}/job/{ident}")
        def known(name, run):
            active = [dict(name=name, id=10, head_sha=ONE, run_id=run, run_attempt=1)]
            return observation(statusCheckRollup=[action(name, run, 10, "SUCCESS")], latest_jobs=active, all_jobs=active)
        external = observation(statusCheckRollup=[{"context": "lint", "state": "SUCCESS", "targetUrl": "https://ci.example/lint"}])
        restricted = observation(statusCheckRollup=[action("unit", 99, 20, "FAILURE")], latest_jobs="forbidden")
        for prior, expected in ((external, "failed"), (known("unit", 42), "failed"), (known("lint", 99), "failed"),
                                (known("unit", 99), "goal-met")):
            for command in ("follow", "resume", "worker"):
                with self.subTest(prior=prior["statusCheckRollup"], command=command):
                    if command == "worker":
                        result = self.reconcile_during_poll("checks", prior, restricted)
                    else:
                        self.independent_history()
                        self.set_state(prior)
                        self.cli("follow", "7", "--once")
                        self.set_state(restricted)
                        args = ["follow", "7", "--once"] if command == "follow" else ["resume", "7"]
                        result = self.cli(*args, code=0 if expected == "failed" else 3)
                        self.assertEqual(result["fresh"], expected == "failed")
                    self.assertEqual(result["decision"], expected)
                    if expected == "failed":
                        failed = [c for c in result["checks"] if c["state"] == "FAILURE"]
                        self.assertEqual([(c["link"], c["attempt_evidence"]) for c in failed],
                                         [(restricted["statusCheckRollup"][0]["detailsUrl"], "rollup")])
                        self.assertFalse(result["checks_complete"])

    def test_both_plugins_share_state(self):
        sys.path.insert(0, str(Path(ROOT) / "scripts"))
        try:
            from build_codex import build
            codex = build(Path(self.tmp) / "package")
        finally:
            sys.path.pop(0)
        self.cli("follow", URL, "--until", "approval", "--once")
        self.set_state(observation(TWO, reviewDecision="APPROVED", review_rows=[review("r", sha=TWO)]))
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
