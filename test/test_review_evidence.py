import json
import unittest
from pathlib import Path

from support import write_file
import test_workflow as fixtures


class SuccessiveReviewTests(unittest.TestCase):
    def checkout(self, provider):
        fixture = fixtures.WorkflowTests("test_standalone_packages_execute_and_use_only_their_own_provider")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        if provider == "codex":
            fixture.use_codex()
        python = provider == "claude"
        source = "quantity.py" if python else "quantity.ts"
        caller = "invoice.py" if python else "invoice.ts"
        test = "test_invoice.py" if python else "invoice.test.ts"
        original = "def quantity(): return 1\n" if python else "export function quantity() { return 1 }\n"
        usage = "from quantity import quantity\nvalue = quantity()\n" if python else (
            'import { quantity } from "./quantity";\nexport const value = quantity();\n'
        )
        for name, content in ((source, original), (caller, usage), (test, usage)):
            write_file(fixture.root / name, content)
        counter = Path(fixture.tmp) / "check.log"
        fixture.policy["checks"][0]["command"] = ["python", "-c",
            f"from pathlib import Path; p = Path({str(counter)!r}); "
            "p.write_text((p.read_text() if p.exists() else '') + 'x'); "
            "import os; assert not os.environ.get('FAIL_WITNESS')"]
        fixture.commit_policy()
        fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
        write_file(fixture.root / source, original.replace("1", "2"))
        claim = {
            "statement": "The invoice obtains its value from quantity.",
            "dependencies": [{"role": role, "path": name, "symbol": "quantity", "line": 1 if role == "source" else 2}
                             for role, name in (("source", source), ("consumer", caller), ("test", test))],
            "check": "unit", "input": "quantity()",
        }
        result = {"blocking": [], "claims": [claim], "needs_full_review": False}
        fake = fixtures.FAKE_CLAUDE if python else fixtures.FAKE_CODEX
        fake = fake.replace('result = json.dumps({"blocking": []})', f"result = json.dumps({result!r})")
        fake = fake.replace("brief = sys.stdin.read()", "brief = sys.stdin.read()\n" +
                            f"Path({str(Path(fixture.tmp) / 'last-prompt')!r}).write_text(brief)")
        fixture.fake(provider, fake)
        return fixture, source, caller, test, counter

    def review(self, fixture, brief="Make quantity return two", **kwargs):
        return fixture.payload("review", "--incremental", "--base", fixture.review_base, "--brief", "-", "--json", input=brief, **kwargs)

    def test_changed_callers_and_tests_are_invalidated_for_both_providers(self):
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider):
                fixture, source, caller, test, counter = self.checkout(provider)
                fixture.git("add", "-A", cwd=fixture.root)
                fixture.git("commit", "-qm", "Previously reviewed change", cwd=fixture.root)
                first = self.review(fixture)
                self.assertNotIn("comparison", first)
                self.assertEqual(len(first["claims"]), 1)
                write_file(fixture.root / caller, (fixture.root / caller).read_text().replace("quantity()", "42"))
                (fixture.root / test).unlink()
                added = "new_" + caller
                write_file(fixture.root / added, (fixture.root / caller).read_text())
                second = self.review(fixture)
                prior = second["comparison"]
                self.assertEqual(prior["previous_fingerprint"], first["fingerprint"])
                self.assertEqual(prior["scope"], "full")
                self.assertEqual(second["mode"], "full")
                self.assertEqual(prior["reason"], "contract-or-consumer-changed")
                self.assertEqual(set(prior["changed_paths"]), {caller, test, added})
                item, = prior["claims"]
                self.assertEqual(item["input"], "quantity()")
                self.assertEqual({ref["path"]: ref["state"] for ref in item["dependencies"]},
                                 {source: "unchanged", caller: "changed", test: "unavailable"})
                self.assertEqual(prior["witness_checks"], {"unit": "passed"})
                self.assertEqual(counter.read_text(), "xx")
                self.assertNotEqual(second["session"], first["session"])
                self.assertEqual(len(fixture.fake_calls(provider)), 2)

    def test_cached_witness_runs_again_and_failed_replay_prevents_review(self):
        fixture, _, _, _, counter = self.checkout("claude")
        first = self.review(fixture)
        second = self.review(fixture)
        self.assertEqual(second["comparison"]["witness_checks"], {"unit": "replayed"})
        self.assertEqual(counter.read_text(), "xx")
        self.assertNotEqual(first["session"], second["session"])
        failure = fixture.run_orquesta("review", "--incremental", "--brief", "-", cwd=fixture.root, input="Make quantity return two",
                                      env_extra={"FAIL_WITNESS": "yes"})
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("Review witness unit did not pass", failure.stderr)
        self.assertEqual(len(fixture.fake_calls("claude")), 2)
        failed = fixture.payload("verify", "--json", "--risk", "logic", status=1, env_extra={"FAIL_WITNESS": "yes"})
        self.assertEqual(next(row["status"] for row in failed["checks"] if row["id"] == "unit"), "fail")

    def test_distinct_requirements_and_critical_reviews_do_not_load_prior_claims(self):
        fixture, _, _, _, _ = self.checkout("claude")
        self.review(fixture)
        self.assertNotIn("comparison", self.review(fixture, brief="Raise a different limit"))
        critical = fixture.payload("review", "--incremental", "--risk", "critical", "--brief", "-", "--json",
                                   input="Raise a different limit")
        self.assertEqual(critical["mode"], "full")
        self.assertIn("claims", critical)
        self.assertEqual(critical["comparison"]["scope"], "full")

    def test_previous_findings_are_context_for_a_new_verdict(self):
        fixture, _, _, _, _ = self.checkout("claude")
        old = self.review(fixture, status=1, env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"})
        new = self.review(fixture)
        prior, = new["comparison"]["claims"]
        self.assertEqual((prior["kind"], prior["statement"]), ("finding", old["blocking"][0]["message"]))
        self.assertEqual(new["blocking"], [])

    def test_incremental_test_patch_is_smaller_and_full_control_includes_original_code(self):
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider):
                fixture, source, _, test, _ = self.checkout(provider)
                marker = "# retained implementation" if provider == "claude" else "// retained implementation"
                with (fixture.root / source).open("a") as stream:
                    stream.write("\n" + "\n".join(f"{marker} {i}" for i in range(250)) + "\n")
                fixture.git("add", "-A", cwd=fixture.root)
                fixture.git("commit", "-qm", "Reviewed change", cwd=fixture.root)
                seed = self.review(fixture)
                self.assertEqual(seed["reviewed_commit"], seed["head"])
                with (fixture.root / test).open("a") as stream:
                    stream.write("assert value == 2\n" if provider == "claude" else "if (value !== 2) throw Error();\n")
                narrowed = self.review(fixture)
                prompt = Path(fixture.tmp) / "last-prompt"
                narrow_body = prompt.read_text()
                self.assertEqual(narrowed["comparison"]["scope"], "delta")
                self.assertEqual(narrowed["mode"], "delta")
                counts = fixture.payload("metrics", "report", "--json")["reviews"]
                self.assertEqual((counts["delta"]["attempts"], counts["delta"]["tokens"]), (1, 110))
                self.assertEqual(narrowed["comparison"]["previous_head"], seed["head"])
                self.assertIn("Changes since that commit", narrow_body)
                self.assertNotIn(f"{marker} 240", narrow_body)
                full = fixture.payload("review", "--full", "--base", fixture.review_base, "--brief", "-", "--json",
                                       input="Make quantity return two")
                self.assertEqual(full["mode"], "full")
                self.assertNotIn("claims", full)
                self.assertNotIn("comparison", full)
                self.assertIn(f"{marker} 240", prompt.read_text())
                self.assertLess(len(narrow_body), len(prompt.read_text()))
                self.assertNotEqual(full["session"], narrowed["session"])
                self.assertEqual(full["blocking"], narrowed["blocking"])

    def test_reviewer_can_reopen_full_diff_after_receiving_a_delta(self):
        fixture, source, _, test, _ = self.checkout("claude")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "First round", cwd=fixture.root)
        self.review(fixture)
        with (fixture.root / test).open("a") as stream:
            stream.write("assert value == 2\n")
        result = self.review(fixture, env_extra={"ORQUESTA_TEST_NEEDS_CONTEXT": "1"})
        self.assertEqual(result["mode"], "full-fallback")
        self.assertEqual(result["comparison"]["scope"], "full")
        self.assertEqual(result["comparison"]["reason"], "additional-context")
        self.assertIn("diff --git a/" + source, (Path(fixture.tmp) / "last-prompt").read_text())
        self.assertEqual(len(fixture.fake_calls("claude")), 3)

    def test_a_different_provider_reads_history_and_issues_its_own_verdict(self):
        fixture, _, _, _, _ = self.checkout("claude")
        previous = self.review(fixture)
        fixture.use_codex()
        fresh = self.review(fixture)
        self.assertEqual(fresh["provider"], "codex")
        self.assertEqual(fresh["comparison"]["previous_provider"], "claude")
        self.assertEqual(fresh["comparison"]["previous_fingerprint"], previous["fingerprint"])
        self.assertNotEqual(previous["session"], fresh["session"])
        self.assertEqual(len(fixture.fake_calls("codex")), 1)

    def test_codex_run_reserves_time_for_a_second_reviewer_call(self):
        fixture, _, _, _, _ = self.checkout("codex")
        lease = Path(fixture.tmp) / "remaining"
        capture = (
            "import sqlite3, time\n"
            "with sqlite3.connect(Path(os.environ['ORQUESTA_DATA'])/'workflows.sqlite3') as db:\n"
            f"    Path({str(lease)!r}).write_text(str(db.execute('SELECT max(expires) FROM leases').fetchone()[0]-time.time()))\n"
        )
        fixture.fake("codex", fixtures.FAKE_CODEX.replace("brief = sys.stdin.read()", capture + "brief = sys.stdin.read()"))
        durations = {}
        for risk in ("logic", "critical"):
            fixture.payload("run", "--incremental-review", "--base", fixture.review_base, "--kind", risk, "--timeout", "100",
                            "--json", input="Make quantity return two")
            durations[risk] = float(lease.read_text())
        self.assertAlmostEqual(durations["logic"] - durations["critical"], 130, delta=5)

    def test_local_risk_policy_changed_during_review_prevents_a_receipt(self):
        fixture, _, _, _, _ = self.checkout("claude")
        fixture.git("rm", ".orquesta.json", cwd=fixture.root)
        fixture.git("commit", "-qm", "Use a local policy", cwd=fixture.root)
        fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
        local = fixture.root / ".git" / "orquesta" / "policy.json"
        write_file(local, json.dumps(fixture.policy))
        escalated = {**fixture.policy, "critical_paths": ["quantity.py"]}
        mutation = f"Path({str(local)!r}).write_text({json.dumps(escalated)!r})\n"
        fixture.fake("claude", fixtures.FAKE_CLAUDE.replace("brief = sys.stdin.read()", mutation + "brief = sys.stdin.read()"))
        result = fixture.run_orquesta("review", "--base", fixture.review_base, "--brief", "-", cwd=fixture.root,
                                      input="Make quantity return two")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("modified during review", result.stderr)
        self.assertFalse((local.parent / "review.json").exists())

    def test_evidence_is_opt_in_and_full_incremental_can_seed_without_reading_history(self):
        fixture, _, _, _, _ = self.checkout("codex")
        history = fixture.root / ".git" / "orquesta" / "review-evidence.json"
        prompt = Path(fixture.tmp) / "last-prompt"
        def run(*flags):
            return fixture.payload("review", *flags, "--base", fixture.review_base, "--json", input="Make quantity return two")
        control = run()
        self.assertFalse(history.exists())
        self.assertNotIn("claims", control)
        self.assertNotIn("Optionally report", prompt.read_text())
        seed = run("--full", "--incremental")
        self.assertIn("claims", seed)
        self.assertNotIn("comparison", seed)
        self.assertIn("Optionally report", prompt.read_text())
        previous_history = history.read_bytes()
        control = run("--full")
        self.assertNotIn("comparison", control)
        self.assertNotIn("Optionally report", prompt.read_text())
        self.assertEqual(history.read_bytes(), previous_history)
        second_seed = run("--full", "--incremental")
        self.assertIn("claims", second_seed)
        self.assertNotIn("comparison", second_seed)
        self.assertNotIn("Previous review observations", prompt.read_text())
        default_run = fixture.payload("run", "--base", fixture.review_base, "--json", input="Make quantity return two")
        self.assertNotIn("claims", default_run["verification"]["review"])
        pilot_run = fixture.payload("run", "--incremental-review", "--base", fixture.review_base, "--json",
                                    input="Make quantity return two")
        self.assertIn("comparison", pilot_run["verification"]["review"])

    def test_symbol_reference_in_a_new_consumer_only_supplements_full_review(self):
        fixture, _, caller, _, _ = self.checkout("codex")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed change", cwd=fixture.root)
        self.review(fixture)
        new_caller = "extra.ts"
        write_file(fixture.root / new_caller, (fixture.root / caller).read_text())
        fixture.fake("node", """
request = json.load(sys.stdin)
assert request["file"] == "quantity.ts" and request["to"] is None and "extra.ts" in request["files"]
print(json.dumps({"engine": "typescript", "version": "fixture", "symbol": "quantity",
                  "references": [{"path": "quantity.ts", "line": 1, "column": 17, "kind": "definition"},
                                 {"path": "extra.ts", "line": 2, "column": 22, "kind": "reference"}],
                  "warnings": [], "incomplete": False}))
""")
        second = self.review(fixture)
        prior = second["comparison"]
        self.assertEqual((prior["scope"], second["mode"]), ("full", "full"))
        self.assertEqual(prior["symbol_lookup"]["status"], "observed")
        self.assertEqual(prior["claims"][0]["new_references"], [
            {"path": new_caller, "line": 2, "column": 22, "role": "consumer"}])
        self.assertIn("new_references", (Path(fixture.tmp) / "last-prompt").read_text())
