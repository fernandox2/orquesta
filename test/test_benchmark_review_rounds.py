import json
import shutil
import subprocess
import sys
from pathlib import Path

from support import IS_WINDOWS, OrquestaTestCase, ROOT
from test_workflow import FAKE_CLAUDE, FAKE_CODEX

SCRIPT = Path(ROOT) / "scripts" / "benchmark_review_rounds.py"


class ReviewRoundsBenchmarkTests(OrquestaTestCase):
    def test_both_languages_have_a_changed_test_a_new_consumer_and_an_unrelated_control(self):
        cases = json.loads((Path(ROOT) / "benchmark/review-rounds/cases.json").read_bytes())
        for language in ("typescript", "python"):
            rows = [case for case in cases.values() if case["language"] == language]
            self.assertEqual(len(rows), 5)
            self.assertTrue(any(case.get("changed_test") in case["rounds"][1] for case in rows))
            self.assertTrue(any(case.get("new_consumer") in case["rounds"][1] for case in rows))
            self.assertTrue(any(all("copy" in path for path in case["rounds"][1]) for case in rows))

    def benchmark(self, *arguments):
        result = subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], env=self.env,
                                cwd=self.tmp, capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_offline_replays_the_held_out_matrix_deterministically(self):
        node = shutil.which("node")
        if node is None or tuple(map(int, subprocess.check_output([node, "--version"], text=True).strip()[1:].split("."))) < (22, 18):
            self.skipTest("TypeScript fixture replay requires Node.js 22.18+")
        for provider in ("claude", "codex"):
            self.fake(provider, "sys.exit(9)")
        stdout = self.benchmark("--offline")
        self.assertEqual(stdout, self.benchmark("--offline"))
        data = json.loads(stdout)
        self.assertEqual(data["source"], "synthetic-replay")
        self.assertEqual(data["human_measurements"], "unperformed")
        self.assertEqual(len(data["pairs"]), 20)
        for provider in ("claude", "codex"):
            self.assertFalse(self.fake_calls(provider))
            report = data["summary"][provider]
            for language in ("typescript", "python"):
                self.assertEqual(report[language]["full-pr"]["pairs"], 5)
            self.assertEqual(report["all"]["consumer_evidence"]["required"], 8)
        claude = data["summary"]["claude"]["all"]
        self.assertEqual(claude["full-pr"]["tokens_per_accepted"], 8500)
        self.assertEqual(claude["latest-diff"]["escaped_defects"], 5)
        self.assertEqual(claude["consumer_evidence"], {"required": 8, "delta_reported": 8, "linked": 8, "confirmed": 7})
        self.assertEqual(data["summary"]["codex"]["all"]["consumer_evidence"]["confirmed"], 8)

    def test_public_launchers_keep_review_bases_and_evidence_isolated(self):
        self.env["ORQUESTA_PYTHON"] = sys.executable
        claim = {"blocking": [], "claims": [{"statement": "The view calls minutes with seconds.",
                 "dependencies": [{"path": "view.py", "role": "consumer", "symbol": "render"}]}]}
        version = "if ARGV == ['--version']:\n    print('fake-cli 1.0')\n    sys.exit(0)\n"
        package = Path(self.tmp) / "marketplace"
        subprocess.run([sys.executable, str(Path(ROOT) / "scripts" / "build_codex.py"), "--output", str(package)],
                       check=True, capture_output=True, timeout=30)
        frozen_claude = Path(self.tmp) / "frozen-claude"
        shutil.copytree(Path(ROOT) / "plugin", frozen_claude)
        providers = (("claude", FAKE_CLAUDE, "claude-opus-fixture", frozen_claude, 110),
                     ("codex", FAKE_CODEX, "gpt-6.2-astra", package / "orquesta-codex", 110))
        for provider, fake, model, plugin, tokens in providers:
            with self.subTest(provider=provider):
                if provider == "codex":
                    (plugin / "lib" / "foreign_checkout.py").write_text("# Absent from the recorded revision\n", encoding="utf-8")
                self.fake(provider, version + fake.replace('result = json.dumps({"blocking": []})',
                                                           f"result = json.dumps({claim!r})"))
                launcher = plugin / "bin" / ("orquesta.cmd" if IS_WINDOWS else "orquesta")
                output = Path(self.tmp) / f"{provider}.json"
                self.benchmark("--provider", provider, "--launcher", launcher, "--model", model,
                               "--results", output, "--case", "py-time-units", "--timeout", "10")
                result = json.loads(output.read_text(encoding="utf-8"))
                if provider == "codex":
                    package_meta = result["provenance"]["runtime_package"]
                    self.assertEqual(package_meta["verification"], "unverified-collection")
                    self.assertIn("lib/foreign_checkout.py", package_meta["mismatched_files"])
                    self.assertIn("unverified-runtime-package", result["summary"][provider]["qualification"]["blockers"])
                pair, = result["pairs"]
                seed = pair["arms"]["full-pr"]["rounds"][0]
                self.assertEqual(seed["tokens"], tokens, seed)
                for name, arm in pair["arms"].items():
                    first, latest = arm["rounds"]
                    self.assertEqual(first["head"], seed["head"])
                    self.assertEqual(first["review_base"], pair["base"])
                    self.assertEqual(latest["review_base"], seed["head"] if name == "latest-diff" else pair["base"])
                    self.assertTrue(latest["escaped_defect"])
                    self.assertEqual("comparison" in latest["receipt"], name == "reusable-evidence")
                    self.assertIsNone(result["summary"][provider]["all"][name]["tokens_per_accepted"])
                self.assertTrue(pair["consumer_evidence"]["invalidation_confirmed"])
                self.assertEqual(pair["consumer_evidence"]["changed_dependencies"], 1)
                self.assertEqual(len([call for call in self.fake_calls(provider) if "--json" in call["argv"]
                                      or "--output-format" in call["argv"]]), 6)
