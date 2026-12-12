import json
import os
import shutil
import subprocess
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
        other = test.with_name("test_other.py")
        other.touch()
        self.assertEqual(feedback.python_command(entry, self.root, [source], [source, test, other]),
                         ["python3", "-m", "pytest", "-q", "--ignore=tests/test_other.py"])
        entry["command"].extend(["-m", "integration"])
        self.assertIsNone(feedback.python_command(entry, self.root, [source], [test]))

    def test_real_pytest_focused_run_intersects_the_projects_effective_selection(self):
        pytest = shutil.which("pytest")
        if not pytest:
            self.skipTest("pytest is not installed")
        (self.root / "pytest.ini").write_text(
            "[pytest]\ntestpaths = tests\naddopts = -k 'not integration' --ignore=tests/omit\n")
        source = self.root / "code.py"
        source.touch()
        modules = {
            "tests/test_code.py": "def test_unit(): pass\ndef test_integration(): assert False\n",
            "tests/test_other.py": "def test_other(): pass\n",
            "tests/omit/test_code.py": "def test_ignored(): assert False\n",
            "outside/test_code.py": "def test_outside(): assert False\n",
        }
        files = [source]
        for name, contents in modules.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
            files.append(path)
        entry = {"fast_feedback": "pytest", "command": [pytest, "-q"]}
        focused = feedback.python_command(entry, self.root, [source], files)
        env = {**os.environ, "PYTEST_ADDOPTS": "", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
        for command, expected in [(entry["command"], "2 passed"), (focused, "1 passed")]:
            result = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(expected, result.stdout)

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
