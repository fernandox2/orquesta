import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from support import ROOT

sys.path.insert(0, str(Path(ROOT) / "plugin" / "lib"))
import cmd_workflow
from orquesta_benchmark import STRATA, compare, compare_experiments, confidence, from_file, measure, summarize, validate
from orquesta_policy import WorkflowError


def arm(usd=1.0, accepted=True, escaped=0):
    return {"accepted": accepted, "first_pass": accepted, "escaped_defects": escaped,
            "tokens": 100, "usd": usd, "seconds": 10}


def pair(index, baseline=None, workflow=None, **extra):
    return {
        "trial": str(index), "case": f"case-{index}", "provider": "claude", "kind": "logic", "split": "holdout",
        "base": "a" * 40, "brief_hash": "b" * 64, "budget_seconds": 60, "stratum": STRATA[index % len(STRATA)],
        "baseline": baseline or arm(2.0), "workflow": workflow or arm(1.0), **extra,
    }


def pairs(count=24):
    return [pair(index) for index in range(count)]


def gate(rows, release=True):
    validate(rows, "claude")
    return summarize(rows, "holdout", "all", release=release)


def load(rows):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "pairs.json"
        path.write_text(json.dumps({"version": 1, "pairs": rows}), encoding="utf-8")
        return from_file(path, "claude")


class BenchmarkGateTests(unittest.TestCase):
    def test_zero_escapes_in_both_arms_with_cheaper_runs_qualifies(self):
        result = gate(pairs())
        self.assertEqual((result["qualifies"], result["reasons"]), (True, []))
        self.assertEqual(result["usd_savings_percent"], 50)
        self.assertEqual(result["usd_savings_95_percent_interval"], [50, 50])
        self.assertEqual(result["acceptance_difference_lower_bound"], 0)
        self.assertEqual(result["strata"]["trap"], {"cases": 6, "median_cost_ratio": 0.5, "within_cap": True})

    def test_more_escaped_defects_than_direct_fails(self):
        rows = pairs()
        rows[0]["workflow"] = arm(1.0, accepted=False, escaped=1)
        self.assertIn("more escaped defects than direct", gate(rows)["reasons"])

    def test_acceptance_drop_beyond_the_margin_fails(self):
        rows = pairs()
        for row in rows[:6]:
            row["workflow"] = arm(1.0, accepted=False)
        result = gate(rows)
        self.assertLess(result["acceptance_difference_lower_bound"], -5)
        self.assertEqual(result["reasons"], ["acceptance below the non-inferiority margin"])

    def test_usd_interval_must_be_above_zero(self):
        rows = pairs()
        for index, row in enumerate(rows):
            row["workflow"] = arm(0.5 if index % 2 else 3.5)
        result = gate(rows, release=False)
        low, high = result["usd_savings_95_percent_interval"]
        self.assertTrue(low < 0 < high)
        self.assertEqual(result["reasons"], ["usd savings interval includes zero"])
        self.assertTrue(gate(pairs(), release=False)["qualifies"])

    def test_costlier_candidate_is_reported_as_such(self):
        rows = [pair(index, workflow=arm(3.0)) for index in range(5)]
        self.assertEqual(gate(rows, release=False)["reasons"], ["usd cost higher than direct"])

    def test_expensive_stratum_fails_only_the_release_check(self):
        rows = pairs()
        for row in rows:
            if row["stratum"] == "tiny":
                row["workflow"] = arm(2.36)
        result = gate(rows)
        self.assertGreater(result["usd_savings_95_percent_interval"][0], 0)
        self.assertFalse(result["strata"]["tiny"]["within_cap"])
        self.assertEqual(result["reasons"], ["stratum tiny: median cost ratio 1.18 exceeds 1.10"])
        self.assertTrue(gate(rows, release=False)["qualifies"])

    def test_stratum_ratio_at_the_cap_passes_and_uses_case_totals(self):
        rows = pairs()
        for row in rows:
            if row["stratum"] == "tiny":
                row["baseline"], row["workflow"] = arm(0.3), arm(0.33)
        repeat = {**rows[0], "trial": "repeat", "baseline": arm(0.7), "workflow": arm(0.77)}
        stratum = gate(rows + [repeat])["strata"]["tiny"]
        self.assertEqual(stratum, {"cases": 6, "median_cost_ratio": 1.1, "within_cap": True})

    def test_zero_reference_cost_leaves_the_stratum_ratio_unknown(self):
        rows = pairs()
        rows[0]["baseline"] = arm(0)
        result = gate(rows)
        self.assertEqual(result["strata"]["tiny"]["median_cost_ratio"], None)
        self.assertEqual(result["reasons"], ["stratum tiny: median cost ratio unknown"])

    def test_release_needs_enough_cases_and_every_stratum(self):
        rows = pairs(23)
        self.assertEqual(gate(rows)["reasons"], ["fewer than 24 distinct holdout cases"])
        for row in rows:
            if row["stratum"] == "trap":
                row["stratum"] = "tiny"
        rows[0]["stratum"] = rows[1]["stratum"] = "trap"
        self.assertIn("stratum trap: 2 cases (needs 4)", gate(rows)["reasons"])

    def test_certification_needs_only_the_interval_minimum(self):
        rows = pairs(5)
        self.assertTrue(compare(rows, "claude")[0]["qualifies"])
        report = load(rows)
        self.assertTrue(report["groups"][0]["qualifies"])
        self.assertIn("fewer than 24 distinct holdout cases", report["release"]["reasons"])

    def test_old_format_loads_and_reports_unmeasured_usd(self):
        rows = pairs()
        for row in rows:
            del row["stratum"], row["baseline"]["usd"], row["workflow"]["usd"]
        self.assertIn("usd not measured", load(rows)["groups"][0]["reasons"])
        release = load([{**row, "mode": "e2e"} for row in rows])["release"]
        self.assertFalse(release["qualifies"])
        self.assertIn("usd not measured", release["reasons"])
        self.assertIsNone(release["usd_savings_95_percent_interval"])
        self.assertEqual(release["strata"], {})
        self.assertEqual(release["workflow"]["unknown_usd"], 24)

    def test_one_unknown_cost_voids_the_usd_metric(self):
        rows = pairs()
        rows[0]["workflow"] = arm(None)
        self.assertIsNone(measure([row["workflow"] for row in rows])["usd_per_accepted"])
        self.assertIsNone(confidence(rows, "usd_per_accepted"))

    def test_direct_experiment_comparison_applies_the_release_check(self):
        rows = [pair(index, variant=arm(0.5), experiment="compact") for index in range(5)]
        experiment, = compare_experiments(rows)
        self.assertIn("fewer than 24 distinct holdout cases", experiment["compared_to_direct"]["reasons"])
        self.assertTrue(experiment["compared_to_workflow"]["qualifies"])

    def test_validate_rejects_unknown_values(self):
        for change in ({"stratum": "huge"}, {"stratum": None}, {"mode": "manual"},
                       {"workflow": arm(-0.01)}, {"workflow": arm("1")}, {"workflow": arm(float("nan"))}):
            with self.subTest(change=change), self.assertRaises(WorkflowError):
                validate([pair(0, **change)], "claude")
        validate([pair(0, mode="e2e", workflow=arm(0))], "claude")

    def test_a_case_cannot_mix_strata(self):
        for other in ({"stratum": "function"}, {}):
            repeat = {**pair(0), "trial": "repeat", **other}
            if not other:
                del repeat["stratum"]
            with self.subTest(other=other), self.assertRaisesRegex(WorkflowError, "different strata"):
                validate([pair(0), repeat], "claude")
        validate([pair(0, mode="e2e", stratum=None)], "claude")

    def test_managed_and_e2e_pairs_are_never_pooled(self):
        rows = pairs(5)
        rows += [{**row, "trial": f"e2e-{row['trial']}", "mode": "e2e"} for row in rows]
        self.assertEqual([(group["mode"], group["pairs"]) for group in compare(rows, "claude")],
                         [("e2e", 5), ("managed", 5)])

    def test_release_uses_only_end_to_end_pairs(self):
        managed = load(pairs())["release"]
        self.assertEqual((managed["qualifies"], managed["pairs"]), (False, 0))
        self.assertIn("no end-to-end pairs", managed["reasons"])
        rows = [{**row, "mode": "e2e"} for row in pairs()]
        costly = []
        for row in pairs():
            managed = {**row, "trial": f"managed-{row['trial']}", "workflow": arm(9.0)}
            del managed["stratum"]
            costly.append(managed)
        release = load(rows + costly)["release"]
        self.assertEqual((release["qualifies"], release["pairs"], release["reasons"]), (True, 24, []))

    def test_command_prints_usd_savings_and_reasons(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(output), \
                patch.object(cmd_workflow.provider, "NAME", "claude"):
            path = Path(folder) / "pairs.json"
            path.write_text(json.dumps({"version": 1, "pairs": pairs(5)}), encoding="utf-8")
            self.assertEqual(cmd_workflow.main("benchmark", [str(path), "--release-check"]), 1)
        self.assertIn("  USD savings 50.0% · 95% interval [50.0, 50.0]", output.getvalue())
        self.assertIn("  not qualified: fewer than 24 distinct holdout cases\n", output.getvalue())

    def test_a_qualifying_experiment_does_not_pass_the_release_check(self):
        experiments = [{"compared_to_workflow": {}, "compared_to_direct": {}, "qualifies": True}]
        report = {"groups": [], "release": {"qualifies": False}, "experiments": experiments}
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()), \
                patch.object(cmd_workflow.provider, "NAME", "claude"), \
                patch("orquesta_benchmark.from_file", return_value=report):
            path = Path(folder) / "pairs.json"
            path.write_text("{}", encoding="utf-8")
            self.assertEqual(cmd_workflow.main("benchmark", [str(path), "--release-check", "--json"]), 1)


if __name__ == "__main__":
    unittest.main()
