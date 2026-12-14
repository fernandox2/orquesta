import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from support import write_file
import orquesta_review_evidence as evidence
import test_workflow as fixtures


class SuccessiveReviewTests(unittest.TestCase):
    def checkout(self, provider, command=None, test_name=None):
        fixture = fixtures.WorkflowTests("test_standalone_packages_execute_and_use_only_their_own_provider")
        fixture.setUp()
        fixture.env.pop("PYTHONPATH", None)
        fixture.env["ORQUESTA_EXPERIMENTAL"] = "1"
        self.addCleanup(fixture.doCleanups)
        if provider == "codex":
            fixture.use_codex()
        python = provider == "claude"
        source = "quantity.py" if python else "quantity.ts"
        caller = "invoice.py" if python else "invoice.ts"
        test = test_name or ("test_invoice.py" if python else "invoice.test.ts")
        counter = Path(fixture.tmp) / "check.log"
        if python:
            original = (
                "def quantity():\n"
                f"    with Path({str(counter)!r}).open('a') as stream: stream.write('x')\n"
                "    assert not os.environ.get('FAIL_WITNESS')\n"
                "    if os.environ.get('MUTATE_WITNESS'): Path('invoice.py').write_text('value = 3\\n')\n"
                "    return 1\nfrom pathlib import Path\nimport os\n"
            )
        else:
            node = shutil.which("node")
            if not node or tuple(map(int, subprocess.check_output([node, "--version"], text=True).strip()[1:].split("."))) < (22, 18):
                self.skipTest("TypeScript test witnesses require Node.js 22.18+")
            original = (
                'export function quantity() { return 1 }\nimport { appendFileSync } from "node:fs";\n'
                f'appendFileSync({json.dumps(counter.as_posix())}, "x");\n'
            )
        usage = "from quantity import quantity\nvalue = quantity()\n" if python else (
            'import { quantity } from "./quantity.ts";\nexport const value = quantity();\n'
        )
        test_code = (
            "import unittest\nfrom quantity import quantity\n\n"
            "class InvoiceTests(unittest.TestCase):\n"
            "    def test_quantity(self):\n        self.assertEqual(quantity(), 0x2)\n"
        ) if python else (
            'import assert from "node:assert/strict";\nimport { quantity } from "./quantity.ts";\n'
            'import { test } from "node:test";\ntest("quantity", () => {\n  assert.equal(quantity(), 2);\n});\n'
        )
        for name, content in ((source, original), (caller, usage), (test, test_code)):
            write_file(fixture.root / name, content)
        fixture.policy["checks"][0]["command"] = command or (
            ["python", "-B", "-m", "unittest", test] if python else ["node", "--test", test]
        )
        fixture.commit_policy()
        fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
        write_file(fixture.root / source, original.replace("return 1", "return 2"))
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

    def edit_test_example(self, fixture, test):
        path = fixture.root / test
        # A different literal spelling with the same value still passes the full project check.
        write_file(path, path.read_text().replace("0x2", "2").replace("quantity(), 2);", "quantity(), 2.0);"))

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
                self.edit_test_example(fixture, test)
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
                                 {source: "unchanged", caller: "changed", test: "changed"})
                self.assertEqual(prior["witness_checks"], {"unit": "passed"})
                self.assertEqual(counter.read_text(), "xxxx" if provider == "claude" else "xx")
                self.assertNotEqual(second["session"], first["session"])
                self.assertEqual(len(fixture.fake_calls(provider)), 2)

    def test_cached_witness_runs_again_and_failed_replay_prevents_review(self):
        fixture, _, _, _, counter = self.checkout("claude")
        first = self.review(fixture)
        second = self.review(fixture)
        self.assertEqual(second["comparison"]["witness_checks"], {"unit": "replayed"})
        self.assertEqual(second["comparison"]["executed_test_files"], {"unit": "test_invoice.py"})
        self.assertEqual(counter.read_text(), "xxxx")
        self.assertNotEqual(first["session"], second["session"])
        failure = fixture.run_orquesta("review", "--incremental", "--brief", "-", cwd=fixture.root, input="Make quantity return two",
                                      env_extra={"FAIL_WITNESS": "yes"})
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("Review witness unit did not pass", failure.stderr)
        self.assertEqual(len(fixture.fake_calls("claude")), 2)
        failed = fixture.payload("verify", "--json", "--risk", "logic", status=1, env_extra={"FAIL_WITNESS": "yes"})
        self.assertEqual(next(row["status"] for row in failed["checks"] if row["id"] == "unit"), "fail")

    def test_fresh_and_cached_checks_leave_the_budget_for_full_review_when_python_observation_cannot_fit(self):
        fixture, source, _, _, _ = self.checkout("claude")
        log = Path(fixture.tmp) / "test-executions"
        file = fixture.root / source
        write_file(file, f"def quantity():\n    with open({str(log)!r}, 'a') as stream:\n"
                   "        stream.write('observed\\n' if sys.getprofile() else 'plain\\n')\n"
                   "    if sys.getprofile(): time.sleep(10)\n    return 2\nimport sys, time\n")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed function", cwd=fixture.root)
        for cached in (False, True):
            with self.subTest(cached=cached):
                result = fixture.payload("run", "--kind", "logic", "--incremental-review", "--budget", "7",
                                         "--base", fixture.review_base, "--brief", "-", "--json",
                                         input="Make quantity return two", env_extra={
                                             "ORQUESTA_TEST_EDIT":"code.py", "ORQUESTA_TEST_FIXED":"code.py"})
                self.assertEqual(result["status"], "accepted")
                report = result["verification"]
                check = next(row for row in report["checks"] if row["id"] == "unit")
                self.assertEqual((check["exit_code"], check.get("cached", False)), (0, cached))
                review = report["review"]
                self.assertEqual((review["mode"], review["test_executions"]), ("full", {}))
                if cached:
                    self.assertEqual(review["comparison"]["witness_checks"], {"unit": "insufficient-budget"})
                else:
                    self.assertEqual(check["test_observation"], "insufficient-budget")
                    self.assertNotIn("comparison", review)
                self.assertEqual(log.read_text().splitlines(), ["plain"])

    @unittest.skipIf(os.name == "nt", "POSIX signal return codes")
    def test_required_process_signal_revokes_a_cached_pass_but_observer_signal_only_removes_evidence(self):
        fixture, source, _, _, _ = self.checkout("claude")
        file = fixture.root / source
        write_file(file, "def quantity():\n"
                   "    if os.getenv('KILL_REQUIRED') or os.getenv('KILL_OBSERVER') and sys.getprofile():\n"
                   "        os.kill(os.getpid(), signal.SIGTERM)\n    return 2\nimport os, signal, sys\n")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Function used by the required check", cwd=fixture.root)
        self.review(fixture)
        observation = self.review(fixture, env_extra={"KILL_OBSERVER":"1"})
        self.assertEqual((observation["mode"], observation["test_executions"]), ("full", {}))
        self.assertEqual(observation["comparison"]["witness_checks"], {"unit": "replayed"})
        self.assertEqual(observation["comparison"]["observer_failures"],
                         {"unit": {"status": "signaled", "signal": int(signal.SIGTERM)}})
        failure = fixture.run_orquesta("review", "--incremental", "--base", fixture.review_base,
                                      "--brief", "-", cwd=fixture.root, input="Make quantity return two",
                                      env_extra={"KILL_REQUIRED":"1"})
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn(f"Process terminated by signal {int(signal.SIGTERM)}", failure.stderr)
        self.assertEqual(len(fixture.fake_calls("claude")), 2)
        fresh = fixture.payload("verify", "--base", fixture.review_base, "--json", status=1,
                                env_extra={"KILL_REQUIRED":"1"})
        check = next(row for row in fresh["checks"] if row["id"] == "unit")
        self.assertEqual((check["status"], check["exit_code"], check.get("cached", False)),
                         ("fail", -int(signal.SIGTERM), False))

    def test_a_cached_witness_uses_the_project_timeout_independently_of_the_reviewer(self):
        fixture, source, _, _, _ = self.checkout("claude")
        file = fixture.root / source
        code = file.read_text().replace("    return 2", "    time.sleep(float(os.environ.get('SLOW_REPLAY', 0)))\n    return 2")
        write_file(file, code.replace("return 2", "return 1") + "import time\n")
        fixture.policy["checks"][0]["timeout"] = 6
        fixture.commit_policy()
        fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
        write_file(file, code + "import time\n")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed function", cwd=fixture.root)
        self.review(fixture)
        replay = fixture.payload("review", "--incremental", "--timeout", "2", "--base", fixture.review_base, "--json",
                                 input="Make quantity return two", env_extra={"SLOW_REPLAY": "2.3"})
        self.assertEqual(replay["comparison"]["witness_checks"], {"unit": "replayed"})
        self.assertEqual(replay["mode"], "delta")
        cached = fixture.payload("verify", "--base", fixture.review_base, "--json")
        self.assertTrue(next(row["cached"] for row in cached["checks"] if row["id"] == "unit"))

        # The total run budget is separate. Both fake agent calls fit, but a
        # complete project replay does not; the cached gate remains valid.
        limited = fixture.payload("run", "--kind", "logic", "--incremental-review", "--budget", "8",
                                  "--base", fixture.review_base, "--brief", "-", "--json",
                                  input="Make quantity return two", env_extra={
                                      "ORQUESTA_TEST_EDIT": "code.py", "ORQUESTA_TEST_FIXED": "code.py"})
        self.assertEqual(limited["status"], "accepted")
        report = limited["verification"]
        self.assertTrue(next(row["cached"] for row in report["checks"] if row["id"] == "unit"))
        self.assertEqual(report["review"]["mode"], "full")
        comparison = report["review"]["comparison"]
        self.assertEqual((comparison["reason"], comparison["witness_checks"]),
                         ("witness-insufficient-budget", {"unit": "insufficient-budget"}))

    def test_optional_replay_without_a_project_exit_status_keeps_the_real_cached_pass(self):
        fixture, source, _, _, _ = self.checkout("claude")
        file = fixture.root / source
        code = file.read_text().replace("    return 2", "    time.sleep(float(os.environ.get('SLOW_REPLAY', 0)))\n    return 2")
        write_file(file, code.replace("return 2", "return 1") + "import time\n")
        fixture.policy["checks"][0]["timeout"] = 1
        fixture.commit_policy()
        fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
        write_file(file, code + "import time\n")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed function", cwd=fixture.root)
        self.review(fixture)
        replay = self.review(fixture, env_extra={"SLOW_REPLAY":"3"})
        self.assertEqual((replay["mode"], replay["comparison"]["reason"]), ("full", "witness-replay-unavailable"))
        self.assertEqual(replay["comparison"]["witness_checks"], {"unit": "replay-unavailable"})
        cached = fixture.payload("verify", "--base", fixture.review_base, "--json", env_extra={"SLOW_REPLAY":"3"})
        self.assertTrue(next(row["cached"] for row in cached["checks"] if row["id"] == "unit"))

    def test_successful_replay_that_edits_the_tree_stops_before_the_provider(self):
        fixture, _, caller, _, _ = self.checkout("claude")
        previous = self.review(fixture)
        history = fixture.root / ".git" / "orquesta" / "review-evidence.json"
        saved = history.read_bytes()
        result = fixture.run_orquesta("review", "--incremental", "--base", fixture.review_base, "--brief", "-",
                                      cwd=fixture.root, input="Make quantity return two",
                                      env_extra={"MUTATE_WITNESS": "yes"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("modified during replay", result.stderr)
        self.assertEqual((fixture.root / caller).read_text(), "value = 3\n")
        self.assertEqual(len(fixture.fake_calls("claude")), 1)
        self.assertEqual(history.read_bytes(), saved)
        self.assertEqual(json.loads(saved)["fingerprint"], previous["fingerprint"])

    def test_green_check_must_run_the_linked_test_from_the_base_policy(self):
        cases = {
            "unrelated-command": ["python", "-c", "pass", "test_invoice.py"],
            "different-file": ["python", "-B", "-m", "unittest", "test_other.py"],
            "skipped-test": ["python", "-B", "-m", "unittest", "test_invoice.py"],
        }
        for kind, command in cases.items():
            with self.subTest(check=kind):
                fixture, _, _, test, _ = self.checkout("claude", command=command)
                if kind == "different-file":
                    write_file(fixture.root / "test_other.py",
                               "import unittest\nclass OtherTest(unittest.TestCase):\n    def test_other(self): pass\n")
                    fixture.git("add", "test_other.py", cwd=fixture.root)
                    fixture.git("commit", "-qm", "Independent test", cwd=fixture.root)
                    fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
                elif kind == "skipped-test":
                    path = fixture.root / test
                    write_file(path, path.read_text().replace("    def test_quantity",
                               '    @unittest.skip("disabled")\n    def test_quantity'))
                fixture.git("add", "-A", cwd=fixture.root)
                fixture.git("commit", "-qm", "Reviewed first change", cwd=fixture.root)
                self.review(fixture)
                self.edit_test_example(fixture, test)
                second = self.review(fixture)
                self.assertEqual(second["comparison"]["witness_checks"], {"unit": "passed"})
                self.assertEqual(second["comparison"]["reason"], "unverified-test-command")
                self.assertEqual(second["mode"], "full")

    def test_optimized_bare_assert_never_counts_as_an_executed_witness(self):
        fixture, source, _, test, _ = self.checkout("claude")
        calls = Path(fixture.tmp) / "assertion-calls"
        write_file(fixture.root / source, f"from pathlib import Path\ndef quantity():\n"
                   f"    Path({str(calls)!r}).touch()\n    return 2\n")
        path = fixture.root / test
        write_file(path, path.read_text().replace("self.assertEqual(quantity(), 0x2)", "assert quantity() == 2"))
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed test with a bare assertion", cwd=fixture.root)
        optimized = {"PYTHONOPTIMIZE": "1"}
        self.review(fixture, env_extra=optimized)
        cached = self.review(fixture, env_extra=optimized)["comparison"]
        self.assertEqual((cached["scope"], cached["witness_checks"], cached["executed_test_files"]),
                         ("full", {"unit": "replayed"}, {}))
        write_file(path, path.read_text().replace("== 2", "== 999"))
        fresh = self.review(fixture, env_extra=optimized)["comparison"]
        self.assertEqual((fresh["scope"], fresh["witness_checks"], fresh["executed_test_files"]),
                         ("full", {"unit": "passed"}, {}))
        self.assertFalse(calls.exists())
        # The check launcher can select an optimized interpreter even if the parent
        # environment and the configured argv contain no optimization flag.
        fixture.fake("python", "os.execv(sys.executable, [sys.executable, '-O', *ARGV])")
        hidden = self.review(fixture, env_extra={"PYTHONOPTIMIZE": "0"})["comparison"]
        self.assertEqual((hidden["scope"], hidden["executed_test_files"]), ("full", {}))
        self.assertFalse(calls.exists())
        command = ["-B", "-m", "unittest", test]
        env = {k: v for k, v in os.environ.items() if k != "PYTHONOPTIMIZE"}
        flag = subprocess.run([sys.executable, "-O", *command], cwd=fixture.root, env=env, capture_output=True)
        self.assertEqual(flag.returncode, 0)
        self.assertIn(b"Ran 1 test", flag.stderr)
        self.assertFalse(calls.exists())
        plain = subprocess.run([sys.executable, *command], cwd=fixture.root, env=env, capture_output=True)
        self.assertNotEqual(plain.returncode, 0)
        self.assertTrue(calls.exists())
        self.assertIsNone(evidence.python_test_shape(path.read_text()))
        safe = path.read_text().replace("assert quantity() == 999", "self.assertEqual(quantity(), 999)")
        self.assertIsNotNone(evidence.python_test_shape(safe))
        write_file(path, safe)
        calls.unlink()
        safe_run = subprocess.run([sys.executable, "-O", *command], cwd=fixture.root, env=env, capture_output=True)
        self.assertNotEqual(safe_run.returncode, 0)
        self.assertTrue(calls.exists())

    def test_real_node_report_must_identify_the_declared_test_in_tap_and_spec(self):
        fixture, source, _, test, _ = self.checkout("codex")
        node = shutil.which("node")
        marker = Path(fixture.tmp) / "node-assertion-calls"
        write_file(fixture.root / source, 'import {appendFileSync} from "node:fs";\n'
                   f'export function quantity() {{ appendFileSync({json.dumps(marker.as_posix())},"x"); return 2; }}\n')
        src = fixture.root / test
        expected = evidence.policy.node_test_name(fixture.root, test)
        self.assertEqual(expected, "quantity")
        plain = {k:v for k,v in os.environ.items() if k not in ("NODE_OPTIONS", "NODE_PATH") and not k.startswith("NODE_TEST_")}
        for reporter in ("tap", "spec"):
            with self.subTest(reporter=reporter), mock.patch.dict(os.environ, plain, clear=True):
                command = [node, "--test", "--test-reporter=" + reporter, test]
                matched = subprocess.run(command, cwd=fixture.root, env=plain, text=True, encoding="utf-8",
                                         capture_output=True, check=True)
                self.assertTrue(evidence.policy.passed_single_test(test, matched.stdout, expected))
                marker.unlink()
                filtered = subprocess.run(command, cwd=fixture.root, env={**plain, "NODE_OPTIONS":"--test-name-pattern=unmatched"},
                                          text=True, encoding="utf-8", capture_output=True, check=True)
                # Some Node versions count the file as a passing test, others report zero matches.
                self.assertFalse(evidence.policy.passed_single_test(test, filtered.stdout, expected))
                self.assertFalse(marker.exists())
                self.assertFalse(evidence.policy.passed_single_test(test, filtered.stdout, test))
                with mock.patch.dict(os.environ, {"NODE_OPTIONS":"--test-name-pattern=unmatched"}):
                    self.assertFalse(evidence.policy.passed_single_test(test, matched.stdout, expected))
        write_file(src, src.read_text().replace('test("quantity"', f'test("{test}"'))
        self.assertIsNone(evidence.policy.node_test_name(fixture.root, test))

    def test_filtered_named_file_and_reporter_wrapper_cannot_supply_a_node_witness(self):
        fixture, source, _, test, _ = self.checkout("codex")
        marker = Path(fixture.tmp) / "node-assertion-calls"
        write_file(fixture.root / source, 'import {appendFileSync} from "node:fs";\n'
                   f'export function quantity() {{ appendFileSync({json.dumps(marker.as_posix())},"x"); return 2; }}\n')
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed working test", cwd=fixture.root)
        self.review(fixture)
        marker.unlink()
        path = fixture.root / test
        write_file(path, path.read_text().replace("quantity(), 2)", "quantity(), 999)"))
        filtered = {"NODE_OPTIONS": "--test-name-pattern=unmatched"}
        for check_state in ("passed", "replayed"):
            result = self.review(fixture, env_extra=filtered)["comparison"]
            self.assertEqual((result["scope"], result["witness_checks"], result["executed_test_files"]),
                             ("full", {"unit": check_state}, {}))
            self.assertFalse(marker.exists())
        forged = "✔ quantity (1ms)\n" + "\n".join("ℹ " + k + " " + str(v) for k,v in
            (("tests",1), ("suites",0), ("pass",1), ("fail",0), ("cancelled",0), ("skipped",0), ("todo",0)))
        fixture.fake("node", f"print({forged!r})")
        wrapped = self.review(fixture)["comparison"]
        self.assertEqual((wrapped["scope"], wrapped["executed_test_files"]), ("full", {}))
        self.assertFalse(marker.exists())

    def test_dotted_literal_is_an_unrelated_file_to_unittest(self):
        fixture, _, _, test, _ = self.checkout("claude", test_name="test_price.unit.py")
        nominal = fixture.root / test
        write_file(nominal, nominal.read_text().replace("0x2", "997"))
        marker = Path(fixture.tmp) / "actual-test"
        write_file(fixture.root / "test_price" / "__init__.py", "")
        write_file(fixture.root / "test_price" / "unit.py",
                   "import unittest\nfrom pathlib import Path\nclass InvoiceTests(unittest.TestCase):\n"
                   f"    def test_quantity(self): Path({str(marker)!r}).touch()\n")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Two paths with different tests", cwd=fixture.root)
        self.review(fixture)
        self.assertTrue(marker.is_file())
        for expected in ("replayed", "passed"):
            if expected == "passed":
                write_file(nominal, nominal.read_text().replace("997", "998"))
            marker.unlink()
            prior = self.review(fixture)["comparison"]
            self.assertEqual((prior["scope"], prior["witness_checks"], prior["executed_test_files"]),
                             ("full", {"unit":expected}, {}))
            self.assertTrue(marker.is_file())

    def test_python_method_proof_binds_package_and_cwd_and_rejects_external_import_resolution(self):
        fixture, _, _, _, _ = self.checkout("claude")
        root = fixture.root.resolve()
        expected = root / "checks" / "prices" / "test_unit.py"
        write_file(expected.parent / "__init__.py", "")
        marker = Path(fixture.tmp) / "observed"
        write_file(expected, "import unittest\nfrom pathlib import Path\nclass Invoice(unittest.TestCase):\n"
                   f"    def test_total(self): Path({str(marker)!r}).touch()\n")
        check = {"id": "unit", "cwd": "checks", "command": ["python", "-B", "-m", "unittest", "prices/test_unit.py"]}
        with fixture.patched_environ():
            code, _, _, target, name, _ = evidence.policy.run_test_check(root, check)
            self.assertEqual((code, target, name), (0, "checks/prices/test_unit.py", "prices.test_unit.Invoice.test_total"))
            self.assertTrue(marker.is_file())
            marker.unlink()
            with mock.patch.dict(os.environ, {"PYTHONPATH":str(root / "checks")}):
                code, _, _, target, name, _ = evidence.policy.run_test_check(root, check)
            self.assertEqual((code, target, name), (0, None, None))
            self.assertTrue(marker.is_file())
            # Redirect a package's import search path to a second module with the same
            # class and method name. The original method must never receive credit.
            shadow = root / "shadows"
            other = Path(fixture.tmp) / "shadow"
            write_file(shadow / "test_unit.py", expected.read_text().replace(repr(str(marker)), repr(str(other))))
            write_file(expected.parent / "__init__.py", f"__path__ = [{str(shadow)!r}]\n")
            marker.unlink()
            code, _, _, target, name, _ = evidence.policy.run_test_check(root, check)
            self.assertEqual((code, target, name), (0, None, None))
            self.assertTrue(other.is_file())
            self.assertFalse(marker.exists())
            fixture.fake("python", "print('Ran 1 test in 0.001s\\nOK', file=sys.stderr)")
            code, _, _, target, name, _ = evidence.policy.run_test_check(root, check)
            self.assertEqual((code, target, name), (0, None, None))

    def test_only_incremental_review_adds_one_observation_after_the_original_check(self):
        fixture, source, _, test, _ = self.checkout("claude")
        log = Path(fixture.tmp) / "inside-check"
        write_file(fixture.root / source, "from pathlib import Path\nimport os, sys\n"
                   f"def quantity():\n    with Path({str(log)!r}).open('a') as stream:\n"
                   "        stream.write('observed\\n' if sys.getprofile() else 'plain\\n')\n"
                   "    print('project check stdout')\n    return 9 if os.getenv('FAIL_CHECK') else 2\n")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed working change", cwd=fixture.root)
        fresh = {"ORQUESTA_BENCHMARK": "1"}
        full = ["review", "--full", "--base", fixture.review_base, "--brief", "-", "--json"]
        fixture.payload(*full, input="Make quantity return two", env_extra=fresh)
        verify = ["verify", "--base", fixture.review_base, "--json"]
        direct = fixture.run_orquesta(*verify, cwd=fixture.root, env_extra=fresh)
        self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
        verified = next(c for c in json.loads(direct.stdout)["checks"] if c["id"] == "unit")
        self.assertEqual(verified["exit_code"], 0)
        self.assertNotIn("executed_test_file", verified)
        fixture.payload(*full, "--incremental", input="Make quantity return two", env_extra=fresh)
        pilot = self.review(fixture, env_extra=fresh)
        self.assertEqual(pilot["comparison"]["executed_test_files"], {"unit": test})
        self.assertEqual(log.read_text().splitlines(), ["plain", "plain", "plain", "observed", "plain", "observed"])
        failure = fixture.run_orquesta(*verify, cwd=fixture.root, env_extra={**fresh, "FAIL_CHECK": "1"})
        self.assertNotEqual(failure.returncode, 0)
        failed = next(c for c in json.loads(failure.stdout)["checks"] if c["id"] == "unit")
        self.assertEqual(failed["exit_code"], 1)
        self.assertIn("project check stdout", failure.stderr)
        self.assertEqual(log.read_text().splitlines()[-2:], ["observed", "plain"])

    def test_observer_cannot_make_a_failing_required_command_green(self):
        fixture, _, _, test, _ = self.checkout("claude")
        path = fixture.root / test
        write_file(path, "import sys, unittest\nclass Failure(unittest.TestCase):\n"
                   "    @unittest.skipIf(sys.getprofile() is not None, 'skip profiled method')\n"
                   "    def test_fails(self): self.fail('verbatim gate')\n")
        # Older versions could cache a pass from the wrapped interpreter alone.
        snapshot = evidence.policy.snapshot(fixture.root.resolve(), fixture.review_base, fixture.policy)
        cache = fixture.root / ".git/orquesta/checks.json"
        write_file(cache, json.dumps({"version": 1, "checks": {"unit": {
            "fingerprint": snapshot["fingerprint"], "passed_at": time.time(), "generation": None}}}))
        for mode in (["--incremental"], ["--full", "--incremental"]):
            result = fixture.run_orquesta("review", *mode, "--base", fixture.review_base, cwd=fixture.root,
                                          input="Make quantity return two")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("verbatim gate", result.stderr)
        self.assertEqual(fixture.fake_calls("claude"), [])
        verified = fixture.payload("verify", "--base", fixture.review_base, "--json", status=1)
        row = next(r for r in verified["checks"] if r["id"] == "unit")
        self.assertEqual((row["exit_code"], row["status"], row.get("cached", False)), (1, "fail", False))

    def test_failed_supplementary_observation_does_not_fail_the_verbatim_gate_or_cache(self):
        fixture, source, _, test, _ = self.checkout("claude")
        write_file(fixture.root / source, "def quantity(): return 7 if sys.getprofile() else 2\nimport sys\n")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Function returns two in the configured environment", cwd=fixture.root)
        fresh = self.review(fixture)
        self.assertEqual(fresh["test_executions"], {})
        verified = fixture.payload("verify", "--base", fixture.review_base, "--json")
        gate = next(row for row in verified["checks"] if row["id"] == "unit")
        self.assertEqual((gate["status"], gate["cached"]), ("pass", True))
        replay = self.review(fixture)
        self.assertEqual(replay["comparison"]["witness_checks"], {"unit": "replayed"})
        self.assertEqual(replay["test_executions"], {})
        self.assertEqual(replay["mode"], "full")

    def test_python_conditional_export_can_call_different_functions_in_normal_and_observed_runs(self):
        fixture, source, _, test, _ = self.checkout("claude")
        log = Path(fixture.tmp) / "implementation"
        text = ("def quantity():\n    with open(LOG, 'a') as f: f.write('declared\\n')\n    return 2\n"
                "def alternate():\n    with open(LOG, 'a') as f: f.write('other\\n')\n    return 2\n"
                f"LOG = {str(log)!r}\nimport sys\n"
                "if sys.getprofile() is None: quantity = alternate\n")
        write_file(fixture.root / source, text)
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Conditional helper binding", cwd=fixture.root)
        self.review(fixture)
        self.edit_test_example(fixture, test)
        review = self.review(fixture)
        self.assertEqual(log.read_text().splitlines(), ["other", "declared"] * 2)
        self.assertEqual((review["mode"], review["comparison"]["reason"]), ("full", "unverified-source-witness"))

    def test_python_consumer_resolves_from_the_repository_or_its_explicit_package(self):
        for relative in (False, True):
            with self.subTest(relative=relative):
                fixture, source, caller, test, _ = self.checkout("claude")
                package = fixture.root / "pkg"
                write_file(package / "__init__.py", "")
                for path in (source, caller, test):
                    (fixture.root / path).rename(package / path)
                write_file(fixture.root / source, "def quantity(): return 77\n")
                if relative:
                    write_file(package / caller, "from .quantity import quantity\nvalue = quantity()\n")
                file = package / source
                current = file.read_text()
                write_file(file, current.replace("return 2", "return 1"))
                fixture.policy["checks"][0]["cwd"] = "pkg"
                fixture.commit_policy()
                fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
                write_file(file, current)
                fixture.git("add", "-A", cwd=fixture.root)
                fixture.git("commit", "-qm", "Nested quantity now returns two", cwd=fixture.root)
                script = Path(fixture.bin) / "claude.py"
                body = script.read_text()
                for path in (source, caller, test):
                    body = body.replace("'path': " + repr(path), "'path': " + repr("pkg/" + path))
                write_file(script, body)
                from_repo = subprocess.check_output([sys.executable, "-B", "-c", "import pkg.invoice; print(pkg.invoice.value)"],
                                                    cwd=fixture.root, text=True)
                self.assertEqual(int(from_repo), 2 if relative else 77)
                seed = self.review(fixture)
                self.assertEqual(seed["test_executions"]["unit"]["called_sources"],
                                 [{"symbol": "quantity", "path": "pkg/quantity.py", "line": 1}])
                self.edit_test_example(fixture, "pkg/" + test)
                replay = self.review(fixture)
                self.assertEqual((replay["mode"], replay["comparison"]["reason"]),
                                 ("delta", "validated-delta") if relative else ("full", "unverified-consumer"))

    def test_unrelated_homonym_cannot_supply_an_executed_source_or_consumer(self):
        for provider in ("claude", "codex"):
            for mismatch in ("test", "consumer", "reexport", "alias"):
                with self.subTest(provider=provider, mismatch=mismatch):
                    fixture, source, caller, test, _ = self.checkout(provider)
                    python = provider == "claude"
                    legacy = "legacy.py" if python else "legacy.ts"
                    write_file(fixture.root / legacy, "def quantity(): return 2\n" if python
                               else "export function quantity() { return 2; }\n")
                    fixture.git("add", legacy, cwd=fixture.root)
                    fixture.git("commit", "-qm", "Existing independent implementation", cwd=fixture.root)
                    fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
                    if mismatch == "reexport":
                        write_file(fixture.root / source, "from legacy import quantity\n" if python
                                   else 'export { quantity } from "./legacy.ts";\n')
                    else:
                        file = fixture.root / (caller if mismatch == "consumer" else test)
                        content = file.read_text()
                        if mismatch == "alias":
                            content = (content.replace("from quantity import quantity", "from quantity import quantity as price")
                                       if python else content.replace("import { quantity }", "import { quantity as price }"))
                            content = content.replace("quantity(),", "price(),")
                        else:
                            content = content.replace("from quantity import quantity", "from legacy import quantity")
                            content = content.replace('"./quantity.ts"', '"./legacy.ts"')
                        write_file(file, content)
                    fixture.git("add", "-A", cwd=fixture.root)
                    fixture.git("commit", "-qm", "Two source modules export the same function name", cwd=fixture.root)
                    self.review(fixture)
                    changed = fixture.root / test
                    write_file(changed, changed.read_text().replace("0x2", "2").replace(", 2);", ", 2.0);"))
                    checked = self.review(fixture)
                    self.assertEqual(checked["mode"], "full")
                    reason = "unverified-consumer" if mismatch == "consumer" else "unverified-source-witness"
                    self.assertEqual(checked["comparison"]["reason"], reason)

    def test_unittest_load_tests_hook_can_replace_the_named_suite(self):
        fixture, _, _, test, _ = self.checkout("claude")
        path = fixture.root / test
        write_file(path, path.read_text().replace("class InvoiceTests", "from selection import choose as load_tests\n\n"
                                                  "class InvoiceTests"))
        write_file(fixture.root / "selection.py", "import unittest\n"
                   "def choose(loader, standard_tests, pattern):\n"
                   "    return unittest.TestSuite([unittest.FunctionTestCase(lambda: None)])\n")
        fixture.git("add", "selection.py", test, cwd=fixture.root)
        fixture.git("commit", "-qm", "One alternative test in this suite", cwd=fixture.root)
        fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed change", cwd=fixture.root)
        self.review(fixture)
        # The ignored test now has a false assertion, yet the runner still exits 0.
        write_file(path, path.read_text().replace("0x2", "999"))
        second = self.review(fixture)
        self.assertEqual(second["comparison"]["witness_checks"], {"unit": "passed"})
        self.assertFalse(second["comparison"]["executed_test_files"])
        self.assertEqual(second["mode"], "full")

    def test_local_policy_test_is_observed_but_needs_full_review(self):
        fixture, _, _, test, _ = self.checkout("claude")
        fixture.git("rm", ".orquesta.json", cwd=fixture.root)
        fixture.git("commit", "-qm", "Use a local project check", cwd=fixture.root)
        fixture.review_base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
        write_file(fixture.root / ".git" / "orquesta" / "policy.json", json.dumps(fixture.policy))
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Reviewed change", cwd=fixture.root)
        self.review(fixture)
        self.edit_test_example(fixture, test)
        second = self.review(fixture)
        self.assertEqual(second["comparison"]["executed_test_files"], {"unit": test})
        self.assertEqual(second["comparison"]["reason"], "unverified-test-command")
        self.assertEqual(second["mode"], "full")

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
                with (fixture.root / source).open("a", encoding="utf-8", newline="\n") as stream:
                    stream.write("\n" + "\n".join(f"{marker} {i}" for i in range(250)) + "\n")
                fixture.git("add", "-A", cwd=fixture.root)
                fixture.git("commit", "-qm", "Reviewed change", cwd=fixture.root)
                seed = self.review(fixture)
                self.assertEqual(seed["reviewed_commit"], seed["head"])
                self.edit_test_example(fixture, test)
                narrowed = self.review(fixture)
                prompt = Path(fixture.tmp) / "last-prompt"
                narrow_body = prompt.read_text()
                self.assertEqual(narrowed["comparison"]["scope"], "delta")
                self.assertEqual(narrowed["comparison"]["executed_test_files"], {"unit": test})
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

    def test_seed_and_current_round_must_both_execute_the_same_named_test(self):
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider):
                fixture, source, _, test, _ = self.checkout(provider)
                marker = Path(fixture.tmp) / "called-helper"
                if provider == "claude":
                    write_file(fixture.root / source, "def quantity():\n"
                               f"    Path({str(marker)!r}).touch()\n    return 2\nfrom pathlib import Path\n")
                    shadow = Path(fixture.tmp) / "test-selector"
                    write_file(shadow / "sitecustomize.py", "import sys, types, unittest\n"
                               "module = types.ModuleType('test_invoice')\n"
                               "class Alternate(unittest.TestCase):\n    def test_other(self): pass\n"
                               "module.Alternate = Alternate\nsys.modules['test_invoice'] = module\n")
                    filtered = {"PYTHONPATH":str(shadow)}
                else:
                    write_file(fixture.root / source, f'export function quantity() {{ writeFileSync({json.dumps(marker.as_posix())}, "x"); return 2; }}\n'
                               'import { writeFileSync } from "node:fs";\n')
                    filtered = {"NODE_OPTIONS":"--test-name-pattern=unmatched"}
                fixture.git("add", "-A", cwd=fixture.root)
                fixture.git("commit", "-qm", "Seed reviewed with a test filter", cwd=fixture.root)
                seed = fixture.payload("review", "--full", "--incremental", "--base", fixture.review_base, "--json",
                                       input="Make quantity return two", env_extra=filtered)
                self.assertFalse(marker.exists())
                self.assertTrue(seed["claims"])
                self.assertEqual(seed["test_executions"], {})
                self.edit_test_example(fixture, test)
                fixture.git("add", "-A", cwd=fixture.root)
                fixture.git("commit", "-qm", "Test example uses an equivalent literal", cwd=fixture.root)
                current = self.review(fixture)
                self.assertTrue(marker.is_file())
                self.assertEqual((current["mode"], current["comparison"]["reason"]), ("full", "unverified-seed-test"))
                proof = current["test_executions"]["unit"]
                self.assertEqual((proof["fingerprint"], proof["head"], proof["path"], proof["cwd"]),
                                 (current["fingerprint"], current["head"], test, "."))
                self.assertEqual(proof["command"], fixture.policy["checks"][0]["command"])
                self.assertEqual(proof["called_sources"], [{"path": source, "symbol": "quantity", "line": 1}])
                expected_name = "test_invoice.InvoiceTests.test_quantity" if provider == "claude" else "quantity"
                self.assertEqual(proof["name"], expected_name)
                path = fixture.root / test
                text = path.read_text()
                write_file(path, text.replace("quantity(), 2)", "quantity(), 0b10)") if provider == "claude"
                           else text.replace("quantity(), 2.0);", "quantity(), 2.00);"))
                latest = self.review(fixture)
                self.assertEqual(latest["mode"], "delta", latest.get("comparison", {}).get("reason"))
                self.assertNotEqual(latest["test_executions"]["unit"]["source_sha256"], proof["source_sha256"])

    def test_legacy_or_mismatched_seed_proofs_and_generic_cached_seed_are_ineligible(self):
        fixture, _, _, test, _ = self.checkout("claude")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "Seed candidate", cwd=fixture.root)
        args = ["review", "--full", "--base", fixture.review_base, "--json"]
        brief = "Make quantity return two"
        fixture.payload(*args, input=brief)
        cached_seed = fixture.payload(*args, "--incremental", input=brief)
        self.assertEqual(cached_seed["test_executions"], {})
        seed = fixture.payload(*args, "--incremental", input=brief, env_extra={"ORQUESTA_BENCHMARK":"1"})
        self.assertIn("unit", seed["test_executions"])
        tree = evidence.policy.snapshot(fixture.root.resolve(), fixture.review_base, fixture.policy)
        response = {"blocking": [], "test_executions": seed["test_executions"], "claims": [
            {**seed["claims"][0], "executed_test_file": test, "executed_test_name": seed["test_executions"]["unit"]["name"]}]}
        without_observation = {**tree, "head": seed["head"], "checks": [{"id": "unit", "status": "pass"}]}
        fabricated = evidence.capture(fixture.root.resolve(), tree, fixture.policy, brief, response, without_observation)
        self.assertEqual(fabricated["test_executions"], {})
        self.edit_test_example(fixture, test)
        history = fixture.root / ".git/orquesta/review-evidence.json"
        for field, value in ((None, None), ("path", "test_other.py"), ("name", "test_other.Other.test_case"),
                             ("command", ["python", "-c", "pass"]), ("cwd", "sub"), ("fingerprint", "wrong"),
                             ("source_sha256", "wrong"), ("head", fixture.review_base), ("called_sources", [])):
            changed = json.loads(json.dumps(seed))
            if field is None:
                del changed["test_executions"]
                changed["claims"][0]["test_executions"] = seed["test_executions"]
            else:
                changed["test_executions"]["unit"][field] = value
            write_file(history, json.dumps(changed))
            review = self.review(fixture)
            self.assertEqual((review["mode"], review["comparison"]["reason"]), ("full", "unverified-seed-test"), field)
        write_file(history, json.dumps(seed))
        admitted = self.review(fixture)
        self.assertEqual(admitted["mode"], "delta")
        self.assertEqual(admitted["comparison"]["witness_checks"], {"unit": "replayed"})
        self.assertEqual(admitted["test_executions"]["unit"]["fingerprint"], admitted["fingerprint"])

    def test_blocking_full_review_invalidates_an_older_clean_seed(self):
        fixture, _, _, _, _ = self.checkout("claude")
        self.review(fixture)
        rejected = fixture.payload("review", "--full", "--base", fixture.review_base, "--brief", "-", "--json",
                                   status=1, env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"},
                                   input="Make quantity return two")
        self.assertTrue(rejected["blocking"])
        self.assertNotIn("comparison", self.review(fixture))

    def test_reviewer_can_reopen_full_diff_after_receiving_a_delta(self):
        fixture, source, _, test, _ = self.checkout("claude")
        fixture.git("add", "-A", cwd=fixture.root)
        fixture.git("commit", "-qm", "First round", cwd=fixture.root)
        self.review(fixture)
        self.edit_test_example(fixture, test)
        result = self.review(fixture, env_extra={"ORQUESTA_TEST_NEEDS_CONTEXT": "1"})
        self.assertEqual(result["mode"], "full-fallback")
        self.assertEqual(result["comparison"]["scope"], "full")
        self.assertEqual(result["comparison"]["reason"], "additional-context")
        self.assertIn("diff --git a/" + source, (Path(fixture.tmp) / "last-prompt").read_text())
        self.assertEqual(len(fixture.fake_calls("claude")), 3)

    def test_exported_constants_fixture_bodies_and_module_calls_require_full_review(self):
        cases = {
            "claude": {
                "export": "\nSHARED = (\n    2\n)\n",
                "fixture": "\n    def setUp(self):\n        self.limit = 2\n",
                "module-effect": "\nobserved = []\nobserved.append(2)\n",
            },
            "codex": {
                "export": "\nexport const shared = (\n  2\n);\n",
                "fixture": '\nimport { beforeEach } from "node:test";\nlet limit;\nbeforeEach(() => {\n  limit = 2;\n});\n',
                "module-effect": "\nconst observed = [];\nobserved.push(2);\n",
            },
        }
        for provider, variants in cases.items():
            for label, tail in variants.items():
                with self.subTest(provider=provider, edit=label):
                    fixture, _, _, test, _ = self.checkout(provider)
                    path = fixture.root / test
                    original = path.read_text()
                    write_file(path, original + tail)
                    fixture.git("add", "-A", cwd=fixture.root)
                    fixture.git("commit", "-qm", "Seed reviewed witnesses", cwd=fixture.root)
                    self.review(fixture)
                    write_file(path, original + tail.replace("2", "3"))
                    result = self.review(fixture)
                    self.assertEqual(result["mode"], "full")
                    self.assertEqual(result["comparison"]["reason"], "dependency-surface-changed")

    def test_symbol_budget_stops_before_read_and_groups_repeated_locations(self):
        comparison = {
            "changed_paths": ["preview.py"],
            "claims": [{"dependencies": [{"path": "quantity.py", "role": "source", "state": "unchanged",
                                          "symbol": "quantity", "line": line} for line in range(1, 7)]}],
        }
        with mock.patch.object(evidence, "read_source", return_value="# unavailable\n" * 6) as read:
            evidence.new_symbol_links(Path.cwd(), comparison, lambda: 0.01)
            self.assertEqual(comparison["symbol_lookup"]["reason"], "time-budget")
            read.assert_not_called()
            evidence.new_symbol_links(Path.cwd(), comparison, lambda: 60)
            self.assertEqual(read.call_count, 1)

    def test_expired_symbol_budget_stops_before_next_file_or_process(self):
        comparison = {
            "changed_paths": ["preview.ts"],
            "claims": [{"dependencies": [{"path": path, "role": "source", "state": "unchanged",
                                          "symbol": "quantity", "line": 1}
                                         for path in ("first.ts", "second.ts")]}],
        }
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(evidence.time, "monotonic", side_effect=[0.0, 0.0, 2.1]))
            read = stack.enter_context(mock.patch.object(evidence, "read_source", return_value="quantity\n"))
            launch = stack.enter_context(mock.patch.object(evidence, "process_output"))
            evidence.new_symbol_links(Path.cwd(), comparison, lambda: 60)
        self.assertEqual(comparison["symbol_lookup"]["reason"], "time-budget")
        self.assertEqual(read.call_count, 1)
        launch.assert_not_called()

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

    def test_precheck_cannot_switch_policy_head_or_tree_before_either_reviewer(self):
        for entrypoint in ("review", "run"):
            for mutation in ("policy", "head", "tree"):
                with self.subTest(entrypoint=entrypoint, mutation=mutation):
                    fixture, _, _, _, _ = self.checkout("claude")
                    fixture.git("rm", ".orquesta.json", cwd=fixture.root)
                    fixture.git("commit", "-qm", "Use the local verification policy", cwd=fixture.root)
                    base = fixture.git("rev-parse", "HEAD", cwd=fixture.root)
                    local = fixture.root / ".git" / "orquesta" / "policy.json"
                    replacement = {"version": 1, "checks": [], "critical_paths": ["code.py", "quantity.py"]}
                    edits = {
                        "policy": f"from pathlib import Path; Path({str(local)!r}).write_text({json.dumps(replacement)!r})",
                        "head": "import subprocess; subprocess.run(['git','commit','--allow-empty','-qm','New HEAD'],check=True)",
                        "tree": "from pathlib import Path; Path('invoice.py').write_text('value = 17\\n')",
                    }
                    fixture.policy["checks"][0]["command"] = ["python", "-c", edits[mutation]]
                    write_file(local, json.dumps(fixture.policy))
                    args = ["review", "--risk", "logic"] if entrypoint == "review" else ["run", "--kind", "logic"]
                    result = fixture.run_orquesta(*args, "--base", base, "--brief", "-", "--json",
                                                  cwd=fixture.root, input="Make quantity return two")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(len(fixture.fake_calls("claude")), 0 if entrypoint == "review" else 1)
                    self.assertFalse((local.parent / "review.json").exists())
                    self.assertFalse((local.parent / "checks.json").exists())
                    if mutation == "policy":
                        self.assertEqual(json.loads(local.read_text()), replacement)
                    elif mutation == "head":
                        self.assertNotEqual(fixture.git("rev-parse", "HEAD", cwd=fixture.root), base)
                    else:
                        self.assertEqual((fixture.root / "invoice.py").read_text(), "value = 17\n")

    def test_failed_compact_reviewer_cannot_retry_full_review_on_a_different_head(self):
        fixture, _, _, _, _ = self.checkout("claude")
        change_head = (
            "if '--tools' in ARGV and not ARGV[ARGV.index('--tools') + 1]:\n"
            "    import subprocess\n"
            "    subprocess.run(['git', 'commit', '--allow-empty', '-qm', 'New HEAD'], check=True)\n"
            "    sys.exit(1)\n"
        )
        fixture.fake("claude", fixtures.FAKE_CLAUDE.replace("brief = sys.stdin.read()", change_head + "brief = sys.stdin.read()"))
        display = Path(fixture.tmp) / "receipt.json"
        result = fixture.run_orquesta("review", "--base", fixture.review_base, "--brief", "-", "--output", str(display),
                                      cwd=fixture.root, input="Make quantity return two")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("modified before review", result.stderr)
        self.assertEqual(len(fixture.fake_calls("claude")), 1)
        self.assertNotEqual(fixture.git("rev-parse", "HEAD", cwd=fixture.root), fixture.review_base)
        self.assertFalse(display.exists())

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
        real_node = shutil.which("node")
        fixture.fake("node", f"if ARGV[:1] == ['--test']: os.execv({real_node!r}, [{real_node!r}, *ARGV])\n" + """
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
