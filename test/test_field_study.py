import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from support import ROOT, OrquestaTestCase, write_file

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
        self.assertEqual([(row["compactions"], row["reread_avoided_usd"]) for row in result["compaction"]],
                         [(0, 0.0)] * 3)

    def test_compaction_counts_only_requests_of_matched_tasks(self):
        self.transcript("director-session", [
            *prompt(DIRECT), request("d1", read=130_000),
            *prompt(UNTRACKED), request("u1", read=140_000),
            *prompt(DELEGATED), request("g1", read=150_000),
        ])
        low, middle, high = json.loads(self.run_study("--json"))["compaction"]
        self.assertEqual((low["compactions"], middle["compactions"], high["compactions"]), (1, 0, 0))
        self.assert_usd(low["cost_usd"], 0.346)
        self.assert_usd(low["reread_avoided_usd"], 0.022)
        self.assert_usd(low["net_saving_usd"], -0.324)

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
