import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import support  # Add the shared library directory to sys.path.
import orquesta_feedback as feedback


class FeedbackTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_pytest_preserves_default_collection_and_unrelated_tests_are_excluded(self):
        source = self.root / "code.py"
        test = self.root / "tests" / "test_code.py"
        test.parent.mkdir()
        test.touch()
        entry = {"fast_feedback": "pytest", "command": ["python3", "-m", "pytest", "-q"]}
        self.assertEqual(feedback.python_command(entry, self.root, [source], [source, test]),
                         ["python3", "-m", "pytest", "-q", "-k", "test_code"])
        entry["command"].extend(["-m", "integration"])
        self.assertIsNone(feedback.python_command(entry, self.root, [source], [test]))

    def test_vitest_uses_the_installed_runner_and_skips_custom_shell_wrappers(self):
        package = self.root / "package.json"
        package.write_text(json.dumps({"scripts": {"test": "vitest run"}}))
        executable = self.root / "node_modules" / "vitest" / "vitest.mjs"
        executable.parent.mkdir(parents=True)
        executable.touch()
        entry = {"fast_feedback": "vitest", "command": ["pnpm", "run", "test"]}
        args = entry, self.root, self.root, [self.root / "-example.ts"], self.root / "report.json"
        command = feedback.vitest_command(*args)
        self.assertEqual(command[:3], ["node", str(executable), "related"])
        self.assertEqual(command[-1], "./-example.ts")
        package.write_text(json.dumps({"scripts": {"test": "setup && vitest run"}}))
        self.assertIsNone(feedback.vitest_command(*args))

    def test_failed_test_evidence_is_required_to_skip_the_full_suite(self):
        report = self.root / "result.json"
        self.assertFalse(feedback.failed_tests("vitest", 1, "configuration failure", report))
        report.write_text(json.dumps({"testResults": [{"assertionResults": [
            {"fullName": "accepts zero", "failureMessages": ["expected 0"], "status": "failed"}]}]}))
        self.assertIn("accepts zero", feedback.failed_tests("vitest", 1, "", report))
        self.assertFalse(feedback.failed_tests("pytest", 5, "no tests collected", report))
        self.assertFalse(feedback.failed_tests("unittest", 1, "ERROR: unittest.loader._FailedTest.test_x", report))
        self.assertFalse(feedback.saw_passing_tests("unittest", "Ran 0 tests in 0.0s\nOK", report))
        self.assertFalse(feedback.saw_passing_tests("unittest", "Ran 1 test in 0.0s\nOK (skipped=1)", report))
        self.assertFalse(feedback.saw_passing_tests("pytest", "14 deselected", report))
