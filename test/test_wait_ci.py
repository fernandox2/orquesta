import io
import json
import subprocess
import sys
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock, skipUnless

from support import IS_WINDOWS, OrquestaTestCase

import cmd_wait_ci

PENDING = [
    {"name": "build", "bucket": "pending", "link": "https://ci/1"},
    {"name": "lint", "bucket": "pass", "link": "https://ci/2"},
]
GREEN = [
    {"name": "build", "bucket": "pass", "link": "https://ci/1"},
    {"name": "lint", "bucket": "pass", "link": "https://ci/2"},
    {"name": "extra", "bucket": "skipping", "link": ""},
]
FAILED = [
    {"name": "build", "bucket": "fail", "link": "https://ci/1"},
    {"name": "lint", "bucket": "pass", "link": "https://ci/2"},
]


class WaitCiTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.env["ORQUESTA_PYTHON"] = sys.executable

    def scenario(self, checks=(), heads=()):
        snapshots = []
        for index in range(max(len(heads), len(checks))):
            head = heads[min(index, len(heads) - 1)] if heads else "a" * 40
            sample = checks[min(index, len(checks) - 1)] if checks else []
            outcomes = {"fail": "FAILURE", "pass": "SUCCESS", "skipping": "SKIPPED"}
            rollup = [{"name": item["name"], "detailsUrl": item["link"], "conclusion": outcomes.get(item["bucket"]),
                       "status": "IN_PROGRESS" if item["bucket"] == "pending" else "COMPLETED"} for item in sample]
            snapshots.append({"headRefOid": head, "url": "https://github.com/test/repo/pull/7", "statusCheckRollup": rollup})
        self.fake("gh", f"""
            snapshots = {snapshots!r}
            if ARGV[:2] != ["pr", "view"] or not snapshots:
                sys.exit(2)
            with open(LOG, encoding="utf-8") as handle:
                seen = sum(json.loads(line)["argv"][1] == "view" for line in handle)
            print(json.dumps(snapshots[min(seen, len(snapshots)) - 1]))
            """)

    def wait_ci(self, *args, minutes="1"):
        return self.run_orquesta("wait-ci", "7", "--interval", "0", "--max-minutes", minutes, *args)

    def queries(self):
        return [call["argv"][1] for call in self.fake_calls("gh")]

    def test_waits_until_all_checks_are_green(self):
        self.scenario(checks=[PENDING, PENDING, GREEN])
        result = self.wait_ci()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "Green: 3 checks\n", ""))
        self.assertEqual(self.queries(), ["view"] * 3)

    def test_failed_check_includes_its_link(self):
        self.scenario(checks=[PENDING, FAILED])
        result = self.wait_ci()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "1 of 2 checks failed:\n- build: https://ci/1\n")

    def test_waits_for_checks_to_appear(self):
        self.scenario(checks=[[], [], GREEN])
        self.assertEqual(self.wait_ci().returncode, 0)
        self.assertEqual(self.queries(), ["view"] * 3)

    def test_skipped_required_check_is_pending(self):
        self.scenario(checks=[GREEN])
        result = self.wait_ci("--require", "extra", minutes="0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("required checks without success: extra", result.stderr)

    def test_waits_for_requested_head_before_checking(self):
        self.scenario(checks=[FAILED], heads=["aaaaaaaaaaaa1111"] * 2 + ["bbbbbbbbbbbb2222"])
        result = self.wait_ci("--sha", "bbbbbbb")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.queries(), ["view"] * 3)

        for restricted_rollup in (False, True):
            with self.subTest(restricted_rollup=restricted_rollup):
                count = Path(self.tmp) / "poll-count"
                count.write_text("0")
                self.fake("gh", f"""
                    counter = {str(count)!r}
                    with open(counter) as saved:
                        n = int(saved.read())
                    if ARGV[:2] != ["pr", "view"]:
                        print("HTTP 403: unavailable pagination", file=sys.stderr)
                        sys.exit(1)
                    if "statusCheckRollup" in ARGV[-1]:
                        n += 1
                        with open(counter, "w") as saved:
                            saved.write(str(n))
                        if {restricted_rollup!r} and n < 4:
                            print("HTTP 403: unavailable check rollup", file=sys.stderr)
                            sys.exit(1)
                    head = "b" * 40 if n >= 4 else "a" * 40
                    checks = [dict(name="unit", conclusion="SUCCESS")] * (1 if n >= 4 else 100)
                    print(json.dumps(dict(headRefOid=head, url="https://github.com/test/repo/pull/7", statusCheckRollup=checks)))
                """)
                before = len(self.fake_calls("gh"))
                result = self.wait_ci("--sha", "b" * 12)
                self.assertEqual((result.returncode, count.read_text()), (0, "4"), result.stderr)
                calls = [call["argv"] for call in self.fake_calls("gh")[before:]]
                self.assertTrue(all(call[:2] == ["pr", "view"] for call in calls))
                self.assertEqual(sum(call[-1] == "headRefOid,url" for call in calls), 3 if restricted_rollup else 0)

    def test_diagnosis_uses_only_the_failed_job_on_the_snapshot_head(self):
        link = "https://github.com/test/repo/actions/runs/12/job/23"
        self.fake("gh", f"""
            if ARGV[:2] == ["pr", "view"]:
                print(json.dumps({{"headRefOid":"abcdef", "url":"https://github.com/test/repo/pull/7",
                    "statusCheckRollup":[{{"name":"unit","conclusion":"FAILURE","detailsUrl":{link!r}}}]}}))
            elif ARGV[0] == "api" and any(a.endswith("/runs/12/jobs") for a in ARGV):
                print(json.dumps([dict(total_count=1,jobs=[dict(head_sha="abcdef",run_id=12,id=23,name="unit")])]))
            elif ARGV[0] == "api":
                print(json.dumps({{"head_sha":os.getenv("TEST_JOB_SHA","abcdef"),"run_id":12,
                                  "steps":[{{"name":"Run tests","number":3,"conclusion":"failure"}}]}}))
            elif ARGV[:2] == ["run","view"]:
                print("PRIVATE-VALUE")
                print("FAILED tests/test_prices.py::TestRounding::test_zero - AssertionError: PRIVATE-VALUE")
                print("src/order.ts(4,2): error TS2345: PRIVATE-VALUE")
            """)
        result = self.wait_ci("--diagnose", "--sha", "abc", minutes="0")
        self.assertEqual(result.returncode, 1)
        for expected in ("abcdef", link + "#step:3:1", "Run tests", "tests/test_prices.py::TestRounding::test_zero", "TS2345"):
            self.assertIn(expected, result.stdout)
        self.assertNotIn("PRIVATE-VALUE", result.stdout)
        self.env["TEST_JOB_SHA"] = "fedcba"
        stale = self.wait_ci("--diagnose", minutes="0")
        self.assertEqual(stale.returncode, 1)
        self.assertNotIn("Run tests", stale.stdout)
        self.assertEqual(sum(call["argv"][0] == "run" for call in self.fake_calls("gh")), 1)

    def test_long_unrelated_log_tokens_leave_the_next_diagnostic_readable(self):
        script = (
            "from cmd_wait_ci import LOG_EVIDENCE; "
            "log = 'a' * (256 * 1024) + ' src/main.ts(1,2): error TS2322'; "
            "print([hit.group() for hit in LOG_EVIDENCE.finditer(log)])"
        )
        proc = subprocess.run([sys.executable, "-c", script], cwd=Path(cmd_wait_ci.__file__).parent,
                              capture_output=True, text=True, timeout=5, check=True)
        self.assertEqual(proc.stdout.strip(), "['src/main.ts(1,2): error TS2322']")

    def test_readable_pr_does_not_mask_repeated_check_api_errors(self):
        self.fake("gh", """
            print(json.dumps({"headRefOid": "abc"}))
            print("HTTP 403: forbidden", file=sys.stderr)
            sys.exit(1)
            """)
        result = self.wait_ci()
        self.assertEqual(result.returncode, 3)
        self.assertIn("HTTP 403", result.stderr)

    def test_paginated_snapshot_rejects_a_failed_check_after_the_first_hundred(self):
        self.fake("gh", """
            passed = {"name":"unit", "conclusion":"SUCCESS"}
            if ARGV[:2] == ["pr","view"]:
                print(json.dumps({"headRefOid":"abc", "url":"https://github.com/test/repo/pull/7",
                                  "statusCheckRollup":[passed]*100}))
            elif ARGV[:2] == ["api","graphql"] and "oid=abc" in ARGV and "--paginate" in ARGV:
                if any("runAttempt" in arg for arg in ARGV):
                    print("Unknown field on Enterprise Server 3.19", file=sys.stderr)
                    sys.exit(1)
                def page(checks):
                    return {"data":{"repository":{"object":{"statusCheckRollup":{"contexts":{"nodes":checks}}}}}}
                print(json.dumps([page([passed]*100), page([{"context":"external","state":"FAILURE"}])]))
            """)
        result = self.wait_ci("--sha", "abc", minutes="0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 of 101 checks failed", result.stdout)

    def test_retried_check_uses_latest_attempt_on_the_same_head_in_both_commands(self):
        early, late = "2026-11-02T09:00:00Z", "2026-11-02T09:16:00Z"
        original = {"name": "unit", "status": "COMPLETED", "conclusion": "FAILURE", "startedAt": early}
        retry = {**original, "conclusion": "SUCCESS", "startedAt": late}
        nodes = [{**r, "detailsUrl": "https://github.com/test/repo/actions/runs/17/job/" + str(key),
                  "workflowName": "CI"} for key, r in ((92, retry), (76, original))]
        lint = {**retry, "name": "lint", "detailsUrl": "https://github.com/test/repo/actions/runs/17/job/93",
                "workflowName": "CI"}
        snap = {"headRefOid": "a" * 40, "url": "https://github.com/test/repo/pull/7", "number": 7,
                "state": "OPEN", "isDraft": False, "mergeStateStatus": "CLEAN", "reviewDecision": "",
                "statusCheckRollup": nodes}
        jobs = [{"check_run_url": "https://api.github.com/repos/test/repo/check-runs/" + str(key),
                 "id": key, "run_id": 17, "run_attempt": attempt, "name": "unit", "head_sha": snap["headRefOid"]}
                for key, attempt in ((92, 2), (76, 1))]
        self.fake("gh", f"""
            if ARGV[:2] == ["pr","view"]:
                snap = {snap!r}
                if os.getenv("TEST_BOTH_JOBS"):
                    # A second active job has a fresh ID; job 76 was already superseded.
                    snap["statusCheckRollup"][1].update(detailsUrl=snap["statusCheckRollup"][1]["detailsUrl"].replace("/76", "/107"),
                                                       startedAt={late!r})
                if os.getenv("TEST_DROPPED"):
                    snap["statusCheckRollup"] = [dict(r, conclusion="SUCCESS") for r in snap["statusCheckRollup"]]
                    snap["statusCheckRollup"].append({lint!r})
                print(json.dumps(snap))
            elif ARGV[0] == "api" and any(v.endswith("/runs/17/jobs") for v in ARGV):
                history = any("filter=all" in v for v in ARGV)
                all_jobs = {jobs!r}
                current = all_jobs[:1]
                if os.getenv("TEST_BOTH_JOBS"):
                    new = dict(id=107, name="unit", head_sha="a" * 40, run_id=17, run_attempt=2)
                    current.append(new)
                    all_jobs.append(new)
                if os.getenv("TEST_DROPPED"):
                    current = [dict(id=93, name="lint", head_sha="a" * 40, run_id=17, run_attempt=3)]
                    all_jobs.extend(current)
                if history:
                    current = all_jobs
                print(json.dumps([dict(total_count=len(current), jobs=current)]))
            """)
        self.assertEqual(self.wait_ci("--diagnose", minutes="0").returncode, 0)
        job_queries = [call["argv"] for call in self.fake_calls("gh") if "filter=latest" in call["argv"]]
        self.assertTrue(job_queries)
        for args in job_queries:
            self.assertEqual(args[args.index("--method") + 1], "GET")
            self.assertIn("per_page=100", args)
        repository = Path(self.tmp) / "retry-worktree"
        self.git_repo(str(repository), remote=False)
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"
        result = self.run_orquesta("follow", "7", "--once", "--json", cwd=repository)
        self.assertEqual(result.returncode, 0, result.stderr)
        observation = json.loads(result.stdout)
        self.assertEqual((observation["decision"], len(observation["checks"])), ("goal-met", 1))
        self.assertEqual(observation["checks"][0]["workflow"], "CI")
        self.env["TEST_BOTH_JOBS"] = "1"
        for flags in ((), ("--require", "unit"), ("--diagnose", "--require", "unit")):
            with self.subTest(flags=flags):
                self.assertEqual(self.wait_ci(*flags, minutes="0").returncode, 1)
        result = self.run_orquesta("resume", "7", "--json", cwd=repository)
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads(result.stdout)
        self.assertEqual((observed["decision"], len(observed["checks"])), ("failed", 2))
        self.env["TEST_DROPPED"] = "1"
        self.assertEqual(self.wait_ci("--require", "unit", minutes="0").returncode, 2)
        result = self.run_orquesta("follow", "7", "--require", "unit", "--once", "--json", cwd=repository)
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads(result.stdout)
        self.assertEqual((observed["decision"], [c["name"] for c in observed["checks"]]), ("waiting-checks", ["lint"]))
        # External checks with no Actions job identity remain distinct.
        external = [{**item, "detailsUrl": "https://checks.example/unit"} for item in nodes]
        self.assertEqual(len(cmd_wait_ci.latest_check_attempts(external, snap["url"], snap["headRefOid"])), 2)

    def test_timeout_reports_unmatched_head(self):
        self.scenario(checks=[GREEN], heads=["aaaaaaaaaaaa1111"])
        result = self.wait_ci("--sha", "bbbbbbb", minutes="0")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr, "orquesta wait-ci: timed out after 0 min: PR head is aaaaaaaaa, waiting for bbbbbbb\n")
        self.assertEqual(self.queries(), ["view"])

    def test_timeout_reports_pending_checks(self):
        self.scenario(checks=[PENDING])
        result = self.wait_ci(minutes="0.01")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr, "orquesta wait-ci: timed out after 0.01 min: 1 of 2 checks pending\n")

    def test_infinite_timeout_keeps_polling(self):
        self.scenario(checks=[PENDING, GREEN])
        self.assertEqual(self.wait_ci(minutes="inf").returncode, 0)
        self.assertEqual(self.queries(), ["view", "view"])

    def test_sleep_is_capped_at_the_remaining_time(self):
        with mock.patch.object(cmd_wait_ci, "evaluar", return_value=(None, "pending")), \
                mock.patch.object(cmd_wait_ci.time, "monotonic", side_effect=(10, 12, 16)), \
                mock.patch.object(cmd_wait_ci.time, "sleep") as sleep, redirect_stderr(io.StringIO()):
            result = cmd_wait_ci.main(["7", "--interval", "30", "--max-minutes", "0.1"])
        self.assertEqual(result, 2)
        sleep.assert_called_once_with(4)

    def test_failed_gh_times_out(self):
        self.scenario()
        self.assertEqual(self.wait_ci(minutes="0").returncode, 2)

    def test_readable_pr_waits_for_its_first_check(self):
        self.scenario(checks=[[], [], [], [], [GREEN[0]]])
        result = self.wait_ci()
        self.assertEqual((result.returncode, result.stdout), (0, "Green: 1 checks\n"))
        self.assertEqual(self.queries(), ["view"] * 5)

    def test_persistent_gh_failure_exits_with_3_and_shows_its_message(self):
        self.fake("gh", """
            print("HTTP 401: Bad credentials", file=sys.stderr)
            sys.exit(1)
            """)
        result = self.wait_ci()
        self.assertEqual(result.returncode, 3)
        self.assertIn("HTTP 401: Bad credentials", result.stderr)
        self.assertEqual(self.queries(), ["view"] * 3)

    def test_missing_gh_exits_with_3(self):
        stderr = io.StringIO()
        with mock.patch.object(cmd_wait_ci, "which", return_value=None), \
                mock.patch.object(cmd_wait_ci.time, "sleep") as sleep, redirect_stderr(stderr):
            code = cmd_wait_ci.main(["7", "--interval", "0"])
        self.assertEqual(code, 3)
        self.assertIn("gh is not installed", stderr.getvalue())
        sleep.assert_not_called()

    def test_diagnose_returns_the_first_failure_while_other_jobs_are_running(self):
        self.fake("gh", """
            print(json.dumps({"headRefOid":"abc", "url":"https://github.com/test/repo/pull/7",
                              "statusCheckRollup":[{"name":"unit","conclusion":"FAILURE"},
                                                   {"name":"integration","status":"IN_PROGRESS"}]}))
            """)
        result = self.wait_ci("--diagnose", minutes="0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("- unit", result.stdout)
        self.assertEqual(self.queries(), ["view"])

    def test_usage_lists_exit_codes(self):
        result = self.run_orquesta("wait-ci", "--help")
        for code in ("0", "1", "2", "3"):
            self.assertRegex(result.stdout, r"(?m)^\s+%s\s" % code)

    def test_invalid_arguments(self):
        for args in ((), ("7", "--interval", "abc"), ("7", "--interval", "nan"),
                     ("7", "--max-minutes", "-1"), ("7", "--max-minutes", "nan")):
            with self.subTest(args=args):
                result = self.run_orquesta("wait-ci", *args)
                self.assertEqual(result.returncode, 64)
                self.assertIn("usage: orquesta wait-ci", result.stderr)

    @skipUnless(IS_WINDOWS, "Windows executable resolution of gh.cmd")
    def test_windows_gh_cmd(self):
        self.scenario(checks=[GREEN])
        self.assertTrue((Path(self.bin) / "gh.cmd").is_file())
        self.assertEqual(self.wait_ci().returncode, 0)
        self.assertEqual(self.queries(), ["view"])
