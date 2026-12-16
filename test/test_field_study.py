import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from datetime import datetime, timezone
from uuid import uuid4

from support import ROOT, OrquestaTestCase, write_file

from orquesta_cuenta import trial_arm

DIRECT = "11111111-1111-1111-1111-111111111111"
DELEGATED = "22222222-2222-2222-2222-222222222222"
UNTRACKED = "33333333-3333-3333-3333-333333333333"
UNSEEN = "44444444-4444-4444-4444-444444444444"
COMMAND = "orquesta run --brief -"


def prompt(task):
    return [
        {"type": "user", "message": {"content": "SECRET PROMPT"}},
        {"type": "attachment", "attachment": {
            "type": "hook_additional_context", "content": [f"Orquesta task ID for this turn: {task}."],
        }},
    ]


def request(identity, fresh=0, written=0, read=0, output=0, model="claude-opus-5-5", content=None):
    usage = {"input_tokens": fresh, "cache_creation_input_tokens": written, "cache_read_input_tokens": read,
             "output_tokens": output}
    return {"type": "assistant", "requestId": identity,
            "message": {"model": model, "usage": usage, "content": content or []}}


def attempt(role, session, api_usd):
    return {"role": role, "session": session, "api_usd": api_usd}


def sessions_in(arm, count):
    found, index = [], 0
    while len(found) < count:
        if trial_arm(f"trial-{index}") == arm:
            found.append(f"trial-{index}")
        index += 1
    return found


def human(session, uuid=None):
    return {"type": "user", "origin": {"kind": "human"}, "sessionId": session, "uuid": uuid or str(uuid4()),
            "message": {"content": "SECRET"}}


def boundary(trigger, pre, uuid=None):
    return {"type": "system", "subtype": "compact_boundary", **({"uuid": uuid} if uuid else {}),
            "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": 20_000}}


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def tagged(session, events, epoch=None):
    return [{**event, "sessionId": session, **({"timestamp": iso(epoch)} if epoch else {})} for event in events]


class FieldStudyTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.account = Path(self.tmp) / "secret-account"
        self.env["ORQUESTA_ACCOUNTS"] = str(self.account)
        run = {"type": "tool_use", "id": "tool-1", "name": "Bash", "input": {"command": COMMAND}}
        director = [
            *prompt(DIRECT),
            request("r1", fresh=1000, written=9000, read=40_000, output=500),
            *prompt(DELEGATED),
            request("r2", written=20_000, read=100_000, output=1000, content=[run]),
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tool-1", "content": "ok"},
            ]}},
            request("r3", read=130_000, output=100),
            *prompt(UNTRACKED),
            request("r4", read=140_000, output=100),
            {"type": "system", "subtype": "compact_boundary"},
            {"type": "user", "isCompactSummary": True, "message": {"content": "SECRET SUMMARY"}},
            request("r5", read=30_000, output=100),
            {"type": "assistant", "message": "unknown shape"},
            {"type": "attachment", "attachment": []},
        ]
        self.transcript("director-session", director)
        self.transcript("implementer-session", [
            request("q1", written=20_000, output=1000),
            request("q2", read=20_000, written=12_000, output=2000),
        ])
        now = time.time()
        self.metrics = Path(self.tmp) / "metrics.json"
        write_file(self.metrics, json.dumps({"tasks": [
            {"id": DIRECT, "started": now, "attempts": [attempt("session", "director-session", None)]},
            {"id": DELEGATED, "started": now, "attempts": [
                attempt("implement", "implementer-session", 0.1),
                attempt("review-compact", "first-review", 0.05),
                attempt("review", "second-review", 0.02),
            ]},
            {"id": UNSEEN, "started": now, "attempts": [attempt("review", None, 9.0)]},
        ]}))

    def transcript(self, session, events):
        write_file(self.account / "projects" / "-secret-project" / f"{session}.jsonl",
                   "".join(json.dumps(event) + "\n" for event in events) + "not json\n")

    def run_study(self, *args):
        result = subprocess.run(
            [sys.executable, str(Path(ROOT) / "scripts" / "field_study.py"), "--metrics", str(self.metrics), *args],
            env=self.env, capture_output=True, encoding="utf-8", check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for private in ("SECRET", "secret-", "-session", "-review", DIRECT, DELEGATED, self.tmp, os.sep + "projects"):
            self.assertNotIn(private, result.stdout + result.stderr)
        return result.stdout

    def assert_usd(self, actual, expected):
        self.assertAlmostEqual(actual, expected, places=7)

    def test_spend_coverage_and_context_regimes(self):
        result = json.loads(self.run_study("--json"))
        self.assertEqual(result["coverage"], {
            "ledger_tasks": 3, "director_sessions": 1, "matched_tasks": 2, "tasks_not_opus": 0,
            "tasks_without_transcript": 1, "managed_runs": 3, "managed_transcripts_found": 1,
        })
        self.assert_usd(result["director"]["usd"], 0.322)
        self.assert_usd(result["director"]["reread_usd"], 0.06)
        self.assert_usd(result["director"]["reread_share"], 0.06 / 0.322)
        regimes = {row["context"]: row for row in result["context"]}
        self.assertEqual(regimes["50-100K"]["not_delegated"]["tasks"], 1)
        self.assert_usd(regimes["50-100K"]["not_delegated"]["director_usd"], 0.094)
        self.assertEqual(regimes["100-200K"]["delegated"]["tasks"], 1)
        self.assert_usd(regimes["100-200K"]["delegated"]["director_usd"], 0.228)
        self.assert_usd(regimes["100-200K"]["delegated"]["managed_usd"], 0.17)

    def test_delegation_reviews_and_compaction(self):
        result = json.loads(self.run_study("--json"))
        overhead_tokens = (len(COMMAND) + len("ok")) / 4
        overhead = 120_000 * 0.2 / 1e6 + overhead_tokens * (8 + 0.2) / 1e6
        economy = result["delegation"]
        self.assertEqual((economy["delegated_tasks"], economy["tasks"]), (1, 1))
        self.assert_usd(economy["overhead_usd"], overhead)
        inline = {
            "upper": 0.048 + 0.1584 + 0.0024,
            "central": 0.016 + 0.1358 + 0.0024,
            "central-no-carry": 0.016 + 0.1358,
            "lower": 0.0096 + 0.12648,
        }
        for name, cost in inline.items():
            with self.subTest(scenario=name):
                self.assert_usd(economy["scenarios"][name]["saving_usd"], cost - overhead - 0.1)
                self.assertEqual(economy["scenarios"][name]["tasks_saved"], 1)
        reviews = result["reviews"]
        self.assertEqual((reviews["count"], reviews["tasks"], reviews["tasks_with_more_than_one"]), (2, 1, 1))
        self.assert_usd(reviews["usd"], 0.07)

    def windows(self, *args):
        rows = json.loads(self.run_study("--json", *args))["compaction"]
        return {row["window"]: row for row in rows}

    def test_compaction_windows_follow_auto_compactions_only(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        self.transcript("windowed", [
            human("w"), *prompt(DIRECT)[1:], request("a1", read=100_000),
            boundary("auto", 150_000),
            request("a2", read=50_000),
            boundary("manual", 900_000),
            request("a3", read=60_000),
            boundary("auto", 300_000),
            human("w"), request("a4", read=70_000, written=5000),
        ])
        self.transcript("plain", [
            human("n"), *prompt(DELEGATED)[1:], request("n1", read=10_000),
            human("n"), *prompt(UNTRACKED)[1:], request("n2", read=1_000_000),
        ])
        rows = self.windows()
        low, middle, high, none = (rows[label] for label in ("200K", "400K", "1000K", "no auto compaction"))
        self.assertEqual([(row["sessions"], row["human_prompts"], row["requests"], row["compactions"])
                          for row in (low, middle, high, none)],
                         [(1, 1, 3, 1), (1, 1, 1, 1), (0, 0, 0, 0), (1, 1, 1, 0)])
        self.assert_usd(low["compactions_per_100_prompts"], 100)
        self.assert_usd(low["mean_context"], 70_000)
        self.assert_usd(low["mean_write_tokens"], 0)
        self.assert_usd(low["usd"], 210_000 * 0.2 / 1e6 + (150_000 * 0.2 + 8000 * 20) / 1e6)
        self.assert_usd(low["usd_per_request"], low["usd"] / 3)
        self.assert_usd(low["usd_per_prompt"], low["usd"])
        self.assert_usd(middle["mean_context"], 75_000)
        self.assert_usd(middle["mean_write_tokens"], 5000)
        self.assert_usd(middle["usd"], (70_000 * 0.2 + 5000 * 8) / 1e6 + (300_000 * 0.2 + 8000 * 20) / 1e6)
        self.assertEqual((high["compactions_per_100_prompts"], high["usd_per_request"], high["usd_per_prompt"]),
                         (None, None, None))
        self.assertEqual(none["compactions_per_100_prompts"], 0)
        self.assert_usd(none["usd"], 10_000 * 0.2 / 1e6)
        output = self.run_study()
        self.assertIn("Compaction windows:", output)
        self.assertIn("(100.0 per 100 prompts)", output)
        self.assertNotIn("1000K", output)
        self.assertNotIn("Simulated", output)

    def test_compaction_window_is_the_smallest_that_fits_the_context(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        for name, pre in (("exact", 200_000), ("over", 200_001), ("huge", 2_000_000)):
            self.transcript(name, [
                human(name), *prompt(DIRECT)[1:], request(name + "-1", read=10_000),
                boundary("auto", pre), request(name + "-2", read=10_000),
            ])
        rows = self.windows()
        self.assertEqual([rows[label]["compactions"] for label in ("200K", "400K", "1000K")], [1, 1, 1])

    def test_compaction_counts_each_boundary_once_across_resumed_transcripts(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        history = [human("r", "p1"), *prompt(DIRECT)[1:], request("c1", read=100_000), boundary("auto", 150_000, "b1"),
                   request("c2", read=50_000)]
        self.transcript("first", history)
        self.transcript("resumed", [*history, request("c3", read=60_000)])
        low = self.windows()["200K"]
        self.assertEqual((low["compactions"], low["requests"], low["human_prompts"]), (1, 3, 1))

    def test_resumed_session_windows_do_not_depend_on_the_filename_order(self):
        projects = self.account / "projects" / "-secret-project"
        (projects / "director-session.jsonl").unlink()
        original = [human("r", "p1"), *prompt(DIRECT)[1:], request("o1", read=100_000), request("o2", read=110_000)]
        resumed = [*original, boundary("auto", 150_000, "b1"), request("o3", read=50_000)]
        outcomes = []
        for first, second in (("aaa", "zzz"), ("zzz", "aaa")):
            for path in projects.glob("*.jsonl"):
                path.unlink()
            self.transcript(first, original)
            self.transcript(second, resumed)
            rows = self.windows()
            low, none = rows["200K"], rows["no auto compaction"]
            self.assertEqual((low["sessions"], low["requests"], low["compactions"], low["human_prompts"]),
                             (1, 3, 1, 1))
            self.assertEqual((none["sessions"], none["requests"], none["compactions"], none["human_prompts"]),
                             (0, 0, 0, 0))
            outcomes.append(rows)
        self.assertEqual(outcomes[0], outcomes[1])

    def test_compaction_windows_respect_the_period(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        now = time.time()
        for name, days, task in (("inside", 1.5, DELEGATED), ("before", 3, DIRECT), ("after", 0, UNTRACKED)):
            self.transcript(name, tagged(name, [
                human(name), *prompt(task)[1:], request(name + "-1", read=100_000), boundary("auto", 150_000),
                request(name + "-2", read=50_000),
            ], now - days * 86400))
        self.metrics.write_text(json.dumps({"tasks": [
            {"id": DELEGATED, "started": now - 1.5 * 86400, "attempts": [attempt("implement", "implementer-session", 0.1)]},
            {"id": DIRECT, "started": now - 3 * 86400, "attempts": [attempt("session", "x", None)]},
        ]}), encoding="utf-8")
        edges = [datetime.fromtimestamp(now - days * 86400).strftime("%Y-%m-%dT%H:%M") for days in (2, 1)]
        narrow = self.windows("--since", edges[0], "--until", edges[1])["200K"]
        wide = self.windows("--since", "2000-01-01")["200K"]
        self.assertEqual((narrow["sessions"], narrow["requests"], narrow["compactions"], narrow["human_prompts"]),
                         (1, 2, 1, 1))
        self.assertEqual((wide["sessions"], wide["requests"], wide["compactions"], wide["human_prompts"]),
                         (2, 4, 2, 2))

    def test_review_outcomes_repeats_and_fix_loops(self):
        def review(label, blocking, api_usd, role="review"):
            return {**attempt(role, None, api_usd), "review": label, "blocking": blocking}

        self.metrics.write_text(json.dumps({"tasks": [
            {"id": DIRECT, "started": time.time(), "attempts": [
                review("full:critical", 2, 0.1), review("full:critical", 0, 0.2),
                review("full:large-diff", None, 0.4), review("compact", 1, 0.8, "review-compact"),
            ]},
            {"id": DELEGATED, "started": time.time(), "attempts": [
                review("compact", 0, 1.6, "review-compact"), review("compact", 3, 3.2, "review-compact"),
            ]},
        ]}), encoding="utf-8")
        reviews = json.loads(self.run_study("--json"))["reviews"]
        self.assertEqual({label: group["count"] for label, group in reviews["by_reason"].items()},
                         {"compact": 3, "full:critical": 2, "full:large-diff": 1})
        self.assert_usd(reviews["by_reason"]["compact"]["usd"], 5.6)
        for key, count, cost in (("recorded", 5, 5.9), ("with_blocking", 3, 4.1), ("repeats_after_pass", 3, 4.4)):
            with self.subTest(key=key):
                self.assertEqual(reviews[key]["count"], count)
                self.assert_usd(reviews[key]["usd"], cost)
        self.assertEqual(reviews["fix_loop_tasks"], 1)
        output = self.run_study()
        self.assertIn("  full:critical: 2 · US$0.30", output)
        self.assertIn("recorded outcome: 5 · US$5.90 · with blocking findings 3 · US$4.10", output)
        self.assertIn("repeats after a pass: 3 · US$4.40 · tasks with a fix loop: 1", output)

    def test_reviews_without_a_recorded_outcome_are_reported_as_such(self):
        output = self.run_study()
        self.assertIn("  unlabeled: 2 · US$0.07", output)
        self.assertIn("no review in this period has a recorded outcome", output)
        self.assertNotIn("repeats after a pass", output)

    def test_starting_context_covers_sessions_with_matched_tasks(self):
        first = request("s1", written=90_000)
        self.transcript("second-session", [request("h1", read=1000, model="claude-haiku-5-5"), *prompt(UNSEEN), first])
        self.transcript("third-session", [*prompt(UNSEEN), request("t1", read=70_000)])
        self.transcript("resumed-session", [*prompt(UNSEEN), first, request("s2", written=40_000, read=160_000)])
        self.transcript("other-session", [request("o1", written=10_000)])
        result = json.loads(self.run_study("--json"))
        starting = result["starting_context"]
        self.assertEqual(result["coverage"]["director_sessions"], 3)
        self.assertEqual(
            [starting[key] for key in ("sessions", "median_tokens", "min_tokens", "max_tokens",
                                       "priced_requests", "cache_rebuilds")],
            [3, 70_000, 50_000, 90_000, 6, 2],
        )
        self.assert_usd(starting["reread_usd"], 400_000 * 0.2 / 1e6)
        self.assert_usd(starting["reread_share"], 0.08 / 1.408)
        self.assert_usd(starting["saving_usd_per_10k_tokens"], (6 * 10_000 * 0.2 + 2 * 10_000 * 8) / 1e6)

    def test_text_output_is_aggregate_only(self):
        output = self.run_study()
        self.assertIn("2/3 ledger tasks matched", output)
        self.assertIn("managed transcripts 1/3", output)
        self.assertIn("Starting context: 1 director sessions · median 50K · min 50K · max 50K", output)
        self.assertIn("  50-100K ", output)
        self.assertNotIn("  <50K ", output)
        self.assertNotIn("  >=200K ", output)

    def trial_sessions(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        on, off = sessions_in("on", 1)[0], sessions_in("off", 1)[0]
        self.transcript("on-file", tagged(on, [
            human(on), *prompt(DELEGATED)[1:], request("o1", read=100_000, output=1000),
            human(on), request("o2", read=300_000),
            {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "done"}},
        ]))
        self.transcript("off-file", tagged(off, [human(off), request("f1", read=200_000, output=500)]))

    def test_trial_groups_sessions_by_arm(self):
        self.trial_sessions()
        trial = json.loads(self.run_study("--json", "--trial"))["trial"]
        on, off = trial["on"], trial["off"]
        self.assertEqual((on["sessions"], on["human_prompts"], off["sessions"], off["human_prompts"]), (1, 2, 1, 1))
        self.assert_usd(on["director_usd"], 0.10)
        self.assert_usd(on["managed_usd"], 0.17)
        self.assert_usd(off["managed_usd"], 0)
        self.assert_usd(on["usd_per_prompt"], 0.135)
        self.assert_usd(off["usd_per_prompt"], 0.05)
        self.assert_usd(on["mean_context"], 200_000)
        self.assert_usd(on["share_over_200k"], 0.5)
        self.assert_usd(off["share_over_200k"], 0)
        self.assert_usd(trial["ratio"], 2.7)
        self.assert_usd(trial["interval"][0], 2.7)
        self.assert_usd(trial["interval"][1], 2.7)
        self.assertEqual(trial["verdict"], "insufficient sample")
        output = self.run_study("--trial")
        self.assertIn("on  sessions    1 · human prompts     2", output)
        self.assertIn("ratio of USD per human prompt: 2.70 (95% interval 2.70 to 2.70)", output)
        self.assertIn("Verdict: insufficient sample", output)
        self.assertNotIn("trial", json.loads(self.run_study("--json")))

    def test_resumed_session_counts_each_human_prompt_once(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        on = sessions_in("on", 1)[0]
        self.transcript("first", tagged(on, [human(on, "p1"), request("o1", read=100_000)]))
        self.transcript("resumed", tagged(on, [
            human(on, "p1"), request("o1", read=100_000), human(on, "p2"), request("o2", read=100_000),
        ]))
        trial = json.loads(self.run_study("--json", "--trial"))["trial"]
        self.assertEqual(trial["on"]["human_prompts"], 2)
        self.assert_usd(trial["on"]["director_usd"], 0.04)

    def test_trial_verdicts_need_thirty_sessions_per_arm(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        for on_read, off_read, verdict in (
            (50_000, 200_000, "Orquesta saved"), (200_000, 50_000, "Orquesta cost more"),
            (100_000, 100_000, "inconclusive"),
        ):
            for arm, read in (("on", on_read), ("off", off_read)):
                for session in sessions_in(arm, 30):
                    self.transcript(session, tagged(session, [human(session), request(session + "-r", read=read)]))
            with self.subTest(verdict=verdict):
                trial = json.loads(self.run_study("--json", "--trial"))["trial"]
                self.assertEqual((trial["on"]["sessions"], trial["off"]["sessions"]), (30, 30))
                self.assertEqual(trial["verdict"], verdict)

    def test_period_keeps_only_tasks_and_sessions_inside_it(self):
        (self.account / "projects" / "-secret-project" / "director-session.jsonl").unlink()
        now = time.time()
        self.transcript("inside", tagged("inside-id", [human("inside-id"), *prompt(DELEGATED)[1:],
                                                         request("i1", read=100_000)], now - 1.5 * 86400))
        self.transcript("before", tagged("before-id", [human("before-id"), request("b1", read=100_000)],
                                         now - 3 * 86400))
        self.transcript("after", tagged("after-id", [human("after-id"), request("a1", read=100_000)], now))
        self.metrics.write_text(json.dumps({"tasks": [
            {"id": DELEGATED, "started": now - 1.5 * 86400, "attempts": [attempt("implement", "implementer-session", 0.1)]},
            {"id": DIRECT, "started": now - 3 * 86400, "attempts": [attempt("session", "x", None)]},
        ]}), encoding="utf-8")
        edges = [datetime.fromtimestamp(now - days * 86400).strftime("%Y-%m-%dT%H:%M") for days in (2, 1)]
        result = json.loads(self.run_study("--json", "--trial", "--since", edges[0], "--until", edges[1]))
        self.assertEqual(result["coverage"]["ledger_tasks"], 1)
        self.assertEqual(result["trial"]["on"]["sessions"] + result["trial"]["off"]["sessions"], 1)
        wide = json.loads(self.run_study("--json", "--trial", "--since", "2000-01-01"))
        self.assertEqual(wide["trial"]["on"]["sessions"] + wide["trial"]["off"]["sessions"], 3)

    def test_tasks_without_any_transcript_and_an_unreadable_report(self):
        self.env["ORQUESTA_ACCOUNTS"] = str(Path(self.tmp) / "missing")
        result = json.loads(self.run_study("--json"))
        self.assertEqual((result["coverage"]["matched_tasks"], result["delegation"]["tasks"]), (0, 0))
        self.assertEqual(set(result["starting_context"].values()), {0})
        self.assertNotIn("Starting context", self.run_study())
        self.metrics.unlink()
        failed = subprocess.run(
            [sys.executable, str(Path(ROOT) / "scripts" / "field_study.py"), "--metrics", str(self.metrics)],
            env=self.env, capture_output=True, encoding="utf-8", check=False,
        )
        self.assertEqual((failed.returncode, failed.stderr), (1, "field_study: could not read the metrics report\n"))


if __name__ == "__main__":
    unittest.main()
