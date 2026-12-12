"""The follow pilot measures correct decisions and independently guards head attribution."""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMMAND = [sys.executable, "-B", str(ROOT / "scripts" / "benchmark_follow.py")]


class FollowPilotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.csv = Path(folder.name) / "trials.csv"
        subprocess.run([*COMMAND, "--template", str(self.csv)], check=True)
        with self.csv.open(newline="", encoding="utf-8") as stream:
            self.trials = list(csv.DictReader(stream))
        cases = json.loads((ROOT / "benchmark" / "follow-histories.json").read_text(encoding="utf-8"))
        answers = {case["id"]: case["expected"] for case in cases["histories"]}
        for row in self.trials:
            answer = answers[row["history"]]
            row.update(decision=answer["decision"], sha=answer["sha"], fresh=str(answer["fresh"]).lower(),
                       seconds="7" if row["arm"] == "resume" else "10")

    def score(self):
        with self.csv.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=self.trials[0])
            writer.writeheader()
            writer.writerows(self.trials)
        return json.loads(subprocess.check_output([*COMMAND, "--score", str(self.csv)]))

    def test_threshold_with_balanced_assignments(self):
        self.assertTrue(self.score()["meets_pilot_target"])
        for row in self.trials:
            if row["arm"] == "resume":
                row["seconds"] = "7.01"
        self.assertFalse(self.score()["meets_pilot_target"])

    def test_quick_wrong_answers_cannot_win(self):
        for row in self.trials:
            row.update(decision="unsure", sha="unsure")
        result = self.score()
        self.assertEqual(result["correct"], {"usual": 0, "resume": 0})
        self.assertEqual(result["wrong_sha"], {"usual": 0, "resume": 0})
        self.assertIsNone(result["reduction_percent"])
        self.assertFalse(result["meets_pilot_target"])

    def test_wrong_sha_or_unverified_head_cannot_win_on_equal_accuracy(self):
        rows = [next(r for r in self.trials if r["arm"] == arm and r["history"] == "H10")
                for arm in ("usual", "resume")]
        last_observed_sha = rows[0]["sha"]
        for stale in (False, True):
            with self.subTest(stale=stale):
                for row in rows:
                    row["fresh"] = "true" if stale else "false"
                    row["sha"] = last_observed_sha if stale else "0" * 40
                result = self.score()
                self.assertEqual(result["correct"], {"usual": 14, "resume": 14})
                self.assertEqual(result["wrong_sha"]["resume"], 1)
                self.assertFalse(result["meets_pilot_target"])

    def test_unresolved_trials_rank_after_correct_decisions(self):
        for row in self.trials:
            if row["history"] in ("H01", "H02", "H03", "H04"):
                row.update(seconds="0.1", decision="unsure")
            elif row["history"] != "H10" and row["arm"] == "resume":
                row["seconds"] = "20"
        result = self.score()
        self.assertEqual(result["median_seconds_to_correct_decision"], {"usual": 10, "resume": 20})
        self.assertFalse(result["meets_pilot_target"])

    def test_identical_times_for_each_history_report_zero_gain(self):
        for row in self.trials:
            row["seconds"] = "5" if int(row["history"][1:]) % 2 == 0 else "10"
        result = self.score()
        self.assertEqual(result["median_seconds_to_correct_decision"], {"usual": 7.5, "resume": 7.5})
        self.assertEqual(result["reduction_percent"], 0)
        self.assertFalse(result["meets_pilot_target"])
