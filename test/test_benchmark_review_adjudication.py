import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import benchmark_review_rounds as bench


class ReviewAdjudicationTests(unittest.TestCase):
    def test_aggregate_tie_cannot_hide_a_new_miss_and_pending_is_inconclusive(self):
        cases = bench.read_fixture("cases.json")
        oracles = bench.read_fixture("oracles.json")
        pairs = []
        for name, case in cases.items():
            arms = {}
            for arm in bench.ARMS:
                rounds = []
                for i, oracle in enumerate(("approve", oracles[name]["latest"])):
                    miss = i == 1 and (name, arm) in (
                        ("ts-price-units", "full-pr"), ("ts-archive-alias", "reusable-evidence"))
                    blocked = oracle == "block" and not miss
                    receipt = {"version": 1, "provider": "claude", "base": "base", "head": str(i), "mode": "full",
                               "session": "review", "fingerprint": "fp", "blocking": [{}] if blocked else []}
                    review = bench.score_round("claude", "base", str(i), oracle,
                                               {"receipt": receipt, "exit_code": int(blocked), "model_verified": True,
                                                "attempts": [{"status": "passed"}],
                                                "tokens": 100 if arm == "full-pr" else 60}, "fp")
                    if blocked:
                        self.assertEqual(review["defect_detection"], "pending")
                        review["defect_detection"] = "detected"
                    rounds.append(review)
                arms[arm] = {"rounds": rounds}
            pairs.append({"provider": "claude", "case": name, "language": case["language"], "iteration": 1,
                          "arms": arms, "consumer_evidence": {"expected": True, "comparison_bound_to_seed": True,
                              "invalidation_confirmed": True, "latest_paths_reported": True, "linked_dependencies": 1,
                              "delta_applied": True}})
        args = SimpleNamespace(offline=False, runs=1)

        package = bench.review_runtime.identify(ROOT / "plugin", "claude")
        revision = "a" * 40
        package.update(verification="verified-at-collection", revision=revision)
        def summary():
            return bench.make_report(args, ["claude"], pairs, {"cases": list(cases), "revision": revision,
                                                               "runtime_package": package})["summary"]["claude"]

        result = summary()
        self.assertEqual(result["qualification"], {"complete": True, "reduction_percent": 40, "blockers": [],
                                                   "meets_target": False})
        delta = result["typescript"]["compared_to_full_pr"]["reusable-evidence"]
        self.assertEqual((delta["escaped_defects_delta"], delta["new_misses"]), (0, 1))
        self.assertEqual([row["case"] for row in delta["paired_quality"] if row["new_miss"]], ["ts-archive-alias"])
        pair = next(p for p in pairs if p["case"] == "ts-archive-alias")
        # Total defect escapes are tied, but the candidate newly lets this specific
        # defective head through even when the control's blocking explanation was unsupported.
        control_review = pair["arms"]["full-pr"]["rounds"][-1]
        control_review["defect_detection"] = "unsupported"
        result = summary()
        compared = result["all"]["compared_to_full_pr"]["reusable-evidence"]
        self.assertEqual((compared["escaped_defects_delta"], compared["new_misses"],
                          compared["new_false_approvals"], compared["new_review_errors"]), (0, 0, 1, 0))
        regression = next(r for r in compared["paired_quality"] if r["case"] == pair["case"])
        self.assertEqual(regression["new_false_approval_rounds"], [2])
        self.assertFalse(result["qualification"]["meets_target"])
        candidate_review = pair["arms"]["reusable-evidence"]["rounds"][-1]
        candidate_review["receipt_current"] = False
        compared = summary()["all"]["compared_to_full_pr"]["reusable-evidence"]
        self.assertEqual((compared["new_review_errors"], compared["new_false_approvals"]), (1, 0))
        self.assertIsNone(summary()["qualification"]["meets_target"])
        candidate_review["receipt_current"] = True
        control_review["defect_detection"] = "detected"
        for p in pairs:
            if p["language"] == "typescript":
                p["consumer_evidence"]["delta_applied"] = False
        result = summary()["qualification"]
        self.assertIsNone(result["meets_target"])
        self.assertIn("typescript:no-applied-delta", result["blockers"])
        pair["consumer_evidence"].update(delta_applied=True, invalidation_confirmed=False)
        self.assertIn("typescript:required-invalidation-unconfirmed", summary()["qualification"]["blockers"])
        pair["consumer_evidence"]["invalidation_confirmed"] = True
        pair["arms"]["full-pr"]["rounds"][-1]["defect_detection"] = "pending"
        self.assertIsNone(summary()["qualification"]["meets_target"])
        pair["arms"]["full-pr"]["rounds"][-1]["defect_detection"] = "detected"
        aborted = pair["arms"]["latest-diff"]["rounds"][0]
        aborted.update(attempts=[], tokens=0)
        self.assertIsNone(summary()["qualification"]["meets_target"])
        aborted.update(model_verified=None, verdict="error", receipt_current=False, diagnostic="Quota exhausted")
        result = summary()
        self.assertIsNone(result["qualification"]["meets_target"])
        self.assertIsNone(result["qualification"]["reduction_percent"])
        self.assertEqual(result["all"]["latest-diff"]["rounds_without_attempts"], 1)

    def test_nonempty_fingerprint_for_different_scope_cannot_earn_acceptance(self):
        receipt = {"version": 1, "provider": "codex", "base": "b", "head": "h", "session": "s",
                   "mode": "full", "blocking": [], "fingerprint": "wrong-fingerprint"}
        review = bench.score_round("codex", "b", "h", "approve", {"receipt": receipt, "exit_code": 0}, "correct-scope")
        self.assertEqual(review["verdict"], "approve")
        self.assertFalse(review["receipt_current"])
        self.assertFalse(review["accepted"])

    def test_legacy_runtime_needs_matching_frozen_contents_and_revision_for_both_packages(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / "repo"
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            files = {".gitattributes": "*.cmd text eol=crlf\n", "plugin/bin/orquesta": "entry", "plugin/bin/orquesta.cmd": "entry-cmd\n",
                     "plugin/lib/orquesta_main.py": "main", "plugin/lib/common.cjs": "helper",
                     "plugin/lib/orquesta_provider.py": "claude",
                     "plugin/.claude-plugin/plugin.json": '{"name":"orquesta","version":"1"}',
                     "codex-plugin/lib/orquesta_provider.py": "codex",
                     "codex-plugin/.codex-plugin/plugin.json": '{"name":"orquesta-codex","version":"2"}',
                     "scripts/build_codex.py": 'COMMON_LIBRARIES = ("orquesta_main.py", "common.cjs")'}
            revision = bench.commit(repo, bench.git_environment(), files, "archive")
            for provider in bench.PROVIDERS:
                package = root / provider
                shutil.copytree(repo / ("plugin" if provider == "claude" else "codex-plugin"), package)
                if provider == "codex":
                    shutil.copytree(repo / "plugin" / "bin", package / "bin")
                    for shared in ("orquesta_main.py", "common.cjs"):
                        shutil.copyfile(repo / "plugin" / "lib" / shared, package / "lib" / shared)
                (package / "bin" / "orquesta.cmd").write_bytes(b"entry-cmd\r\n")
                manifest = bench.review_runtime.identify(package, provider)
                baseline = {"revision": revision, "launcher_sha256": manifest["files"]["bin/orquesta"]}
                self.assertFalse(bench.review_runtime.verified(baseline, provider))
                verified = dict(baseline)
                bench.review_runtime.bind_package(verified, package, provider, repo)
                self.assertTrue(bench.review_runtime.verified(verified, provider), verified)
                collected = dict(baseline)
                bench.review_runtime.bind_package(collected, package, provider, repo, at_collection=True)
                self.assertEqual(collected["runtime_package"]["verification"], "verified-at-collection")
                self.assertTrue(bench.review_runtime.verified(collected, provider))
                collecting_legacy = {**baseline, "runtime_package": {**manifest, "verification": "recorded-at-collection"}}
                self.assertFalse(bench.review_runtime.verified(collecting_legacy, provider))
                (package / "lib" / "cmd_follow.py").write_text("foreign checkout module", encoding="utf-8")
                divergent = dict(baseline)
                bench.review_runtime.bind_package(divergent, package, provider, repo, at_collection=True)
                self.assertFalse(bench.review_runtime.verified(divergent, provider))
                self.assertEqual(divergent["runtime_package"]["mismatched_files"], ["lib/cmd_follow.py"])
                (package / "lib" / "common.cjs").write_text("different helper", encoding="utf-8")
                leaked = dict(baseline)
                bench.review_runtime.bind_package(leaked, package, provider, repo)
                self.assertFalse(bench.review_runtime.verified(leaked, provider))
                self.assertNotEqual(verified["runtime_package"]["sha256"], leaked["runtime_package"]["sha256"])

    def test_old_receipts_can_be_blinded_adjudicated_and_rescored_without_models(self):
        cli = [sys.executable, "-B", str(ROOT / "scripts" / "benchmark_review_rounds.py")]
        with tempfile.TemporaryDirectory() as folder:
            raw, sheet, graded = [Path(folder) / f"{name}.json" for name in ("raw", "sheet", "graded")]
            subprocess.run([*cli, "--offline", "--case", "py-time-units", "--results", str(raw)], check=True)
            prior = json.loads(raw.read_bytes())
            prior["version"] = 1
            for pair in prior["pairs"]:
                for arm in bench.ARMS:
                    review = pair["arms"][arm]["rounds"][-1]
                    review.pop("defect_detection")
                    review["exit_code"] = 1
                    finding = ({"path": "job_clock.py", "line": 4, "message": "Dividing seconds by 60 here rounds twice."}
                               if arm == "full-pr" else {"path": "view.py", "line": 1, "message": "Reorder imports."})
                    finding["dependencies"] = [{"path": "view.py", "role": "consumer"}]
                    finding["check"] = "smoke"
                    review["receipt"]["blocking"] = [finding]
            raw.write_text(json.dumps(prior), encoding="utf-8")
            subprocess.run([*cli, "--rescore", str(raw), "--export-adjudication", str(sheet)], check=True)
            packet = json.loads(sheet.read_bytes())
            self.assertEqual(packet["version"], 2)
            self.assertEqual(len(packet["entries"]), 2)
            self.assertIn({"input": 61, "expected": 2, "observed": 1}, packet["cases"]["py-time-units"]["witnesses"])
            packet["assessor"] = "test-assessor"
            for card in packet["entries"]:
                self.assertNotIn("provider", card)
                self.assertNotIn("arm", card)
                self.assertEqual(set(card["findings"][0]), {"path", "line", "message"})
                correct = card["findings"][0]["path"] == "job_clock.py"
                card.update(decision="detected" if correct else "unsupported",
                            reason="Identifies the extra division." if correct else "Import order cannot affect rounding.")
                if correct:
                    card.update(finding=1, witness=1)
            sheet.write_text(json.dumps(packet), encoding="utf-8")
            subprocess.run([*cli, "--rescore", str(raw), "--adjudication", str(sheet), "--results", str(graded)], check=True)
            result = json.loads(graded.read_bytes())
            for provider in bench.PROVIDERS:
                report = result["summary"][provider]["python"]
                self.assertEqual(report["full-pr"]["confirmed_detections"], 1)
                self.assertEqual(report["reusable-evidence"]["unsupported_blocks"], 1)
                self.assertEqual(report["compared_to_full_pr"]["reusable-evidence"]["known_misses_delta"], 1)
                self.assertEqual(report["compared_to_full_pr"]["reusable-evidence"]["new_misses"], 1)
            # Receipts keep the provider metadata, so historical sheet IDs still identify the same raw evidence.
            packet["version"] = 1
            for card in packet["entries"]:
                card["findings"][0].update(dependencies=[{"path": "view.py", "role": "consumer"}], check="smoke")
            sheet.write_text(json.dumps(packet), encoding="utf-8")
            legacy = Path(folder) / "legacy-graded.json"
            subprocess.run([*cli, "--rescore", str(raw), "--adjudication", str(sheet), "--results", str(legacy)], check=True)
            self.assertEqual(result["summary"], json.loads(legacy.read_bytes())["summary"])

    def test_replace_only_named_complete_pairs_and_label_mixed_sources(self):
        def document(revision, names):
            return {"source": "live", "provenance": {"cases": names, "runs": 1, "revision": revision,
                    "fixture_sha256": {"cases.json": revision}, "model": "review-model"},
                    "pairs": [{"provider": "codex", "case": name, "iteration": 1, "value": revision} for name in names]}
        old = document("old", ["a", "b", "c"])
        rerun = document("new", ["b", "c"])
        combined = bench.replace_pairs(old, rerun, ["b"], "old-file-hash", "new-file-hash")
        self.assertEqual([p["source_sha256"] for p in combined["pairs"]], ["old-file-hash", "new-file-hash", "old-file-hash"])
        composition = combined["provenance"]["composition"]
        self.assertTrue(composition["mixed"])
        self.assertEqual(composition["differing_fields"], ["fixture_sha256", "revision"])
        self.assertEqual(composition["sources"]["old-file-hash"]["revision"], "old")
        self.assertEqual(combined["provenance"]["scoring_fixture_sha256"], rerun["provenance"]["fixture_sha256"])
        self.assertNotIn("revision", combined["provenance"])
        with self.assertRaisesRegex(ValueError, "complete pair"):
            bench.replace_pairs(old, rerun, ["a"], "old-file-hash", "new-file-hash")
