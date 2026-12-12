import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import support  # Add the shared library directory to sys.path.
import orquesta_feedback as feedback


class FeedbackTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_unittest_discovery_in_sibling_directory_keeps_the_project_start(self):
        src, tests = self.root / "src", self.root / "tests"
        src.mkdir()
        tests.mkdir()
        source = src / "thing.py"
        source.touch()
        target = tests / "test_thing.py"
        target.write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n")
        for start in (str(tests), "../tests"):
            with self.subTest(start=start):
                full = [sys.executable, "-m", "unittest", "discover", "-s", start, "-p", "test_*.py"]
                entry = {"fast_feedback": "unittest", "command": full}
                focused = feedback.python_command(entry, src, [source], [target])
                command = focused if focused is not None else full
                self.assertEqual(command[command.index("-s") + 1], start)
                result = subprocess.run(command, cwd=src, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Ran 1 test", result.stderr)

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

    def test_vitest_preserves_the_runner_and_skips_custom_shell_wrappers(self):
        package = self.root / "package.json"
        package.write_text(json.dumps({"scripts": {"test": "vitest run"}}))
        test = self.root / "-example.test.ts"
        test.touch()
        entry = {"fast_feedback": "vitest", "command": ["pnpm", "exec", "vitest", "run"]}
        args = entry, self.root, [self.root / "-example.ts"], [test], self.root / "report.json"
        command = feedback.vitest_command(*args)
        self.assertEqual(command[:4], ["pnpm", "exec", "vitest", "run"])
        self.assertEqual(command[-1], "./-example.test.ts")
        entry["command"] = ["npm", "test"]
        with patch.object(feedback.policy, "run_check", return_value=(0, "11.17.0\n", 0)):
            self.assertEqual(feedback.vitest_command(*args)[:3], ["npm", "test", "--"])
        with patch.object(feedback.policy, "run_check", return_value=(0, "6.14.18\n", 0)):
            self.assertIsNone(feedback.vitest_command(*args))
        self.assertIsNone(feedback.vitest_command(entry, self.root, [self.root / "other.ts"], [test], self.root / "report.json"))
        package.write_text(json.dumps({"scripts": {"test": "setup && vitest run"}}))
        self.assertIsNone(feedback.vitest_command(*args))

    def test_real_vitest_observes_package_lifecycle_for_full_and_focused_runs(self):
        dependencies = Path(os.environ.get("ORQUESTA_TEST_VITEST_MODULES", "node_modules")).resolve()
        vitest = dependencies / "vitest"
        if not shutil.which("npm") or not (vitest / "vitest.mjs").is_file():
            self.skipTest("Set ORQUESTA_TEST_VITEST_MODULES to a node_modules directory with Vitest")
        if os.name == "nt":
            self.skipTest("This fixture links an installed Vitest executable")
        installed = self.root / "node_modules"
        (installed / ".bin").mkdir(parents=True)
        (installed / "vitest").symlink_to(vitest, target_is_directory=True)
        (installed / ".bin/vitest").symlink_to(vitest / "vitest.mjs")
        (self.root / "package.json").write_text(json.dumps({"name": "lifecycle-fixture", "scripts": {"test": "vitest run"}}))
        spec = self.root / "thing.test.ts"
        spec.write_text("import {expect,it} from 'vitest'; import fs from 'node:fs';\n"
                        "it('preserves script lifecycle',()=>{expect(process.env.npm_lifecycle_event).toBe('test');"
                        "const actual=[process.env.npm_lifecycle_script,process.env.npm_execpath,process.env.INIT_CWD];"
                        "if(fs.existsSync('baseline.json')) expect(JSON.stringify(actual)).toBe(fs.readFileSync('baseline.json','utf8'));"
                        "else fs.writeFileSync('baseline.json',JSON.stringify(actual));});")
        other = self.root / "other.test.ts"
        other.write_text("import {expect,it} from 'vitest'; it('unrelated',()=>expect(2).toBe(2));")
        report = self.root / "result.json"
        env = {k: v for k, v in os.environ.items() if not k.startswith("npm_")}
        npm_major = int(subprocess.check_output(["npm", "--version"], text=True).split(".", 1)[0])
        for manager in ("npm", "pnpm", "yarn"):
            if not shutil.which(manager):
                continue
            with self.subTest(manager=manager):
                command = [manager, "test"]
                full = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True)
                self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
                self.assertIn("2 passed", full.stdout)
                focused = feedback.vitest_command({"command": command}, self.root, [self.root / "thing.ts"], [spec, other], report)
                if manager != "npm" or npm_major < 7:
                    self.assertIsNone(focused)
                    repeat = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True)
                    self.assertEqual(repeat.returncode, 0, repeat.stdout + repeat.stderr)
                    self.assertIn("2 passed", repeat.stdout)
                    (self.root / "baseline.json").unlink()
                    continue
                result = subprocess.run(focused, cwd=self.root, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(report.read_text())["numPassedTests"], 1)
                report.unlink()
                (self.root / "baseline.json").unlink()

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
