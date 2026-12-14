import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

from support import OrquestaTestCase

import orquesta_policy as policy
import orquesta_rename_verify as verification


class RenameVerificationTests(OrquestaTestCase):
    """Run the public CLI against native project tests and an untracked API contract."""

    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(str(Path(self.tmp) / "project"), remote=False))
        self.env["ORQUESTA_PYTHON"] = sys.executable
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"
        self.write(".gitignore", "node_modules/\n__pycache__/\n")

    def write(self, name, contents):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(textwrap.dedent(contents).lstrip("\n").encode("utf-8"))

    def rename(self, location, *flags, expected=0):
        result = self.run_orquesta("rename", location, "--to", "quantity", "--json", *flags, cwd=self.repo)
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return json.loads(result.stdout)

    def test_python_contract(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Install Rope in the test interpreter to exercise the Python engine")
        self.write("model.py", "def total():\n    return 7\n")
        self.write("test_contract.py", """
            import ast
            import hashlib
            import pathlib
            import subprocess
            import unittest

            class PublishedAPI(unittest.TestCase):
                def test_contract(self):
                    root = pathlib.Path.cwd()
                    names = sorted(node.name for path in root.glob("*.py") if not path.name.startswith("test_")
                                   for node in ast.parse(path.read_text()).body if isinstance(node, ast.FunctionDef))
                    digest = hashlib.sha256(",".join(names).encode()).hexdigest()
                    self.assertEqual((root / "notes.txt").read_text().strip(), "working")
                    self.assertEqual(subprocess.check_output(["git", "show", ":notes.txt"]).strip(), b"staged")
                    (root / "check-was-here.log").write_text("project test ran")
                    self.assertIn(digest, (root / "supported.txt").read_text().splitlines(), "published API contract")
        """)
        self.exercise("model.py", ":1:5", ["python", "-m", "unittest", "discover"], b"# worktree change\n")

    def test_typescript_contract(self):
        package = os.environ.get("ORQUESTA_TEST_TYPESCRIPT")
        if not package or not shutil.which("node"):
            self.skipTest("Set ORQUESTA_TEST_TYPESCRIPT to a local TypeScript package and install Node")
        shutil.copytree(package, self.repo / "node_modules/typescript")
        self.write("tsconfig.json", json.dumps({"compilerOptions": {
            "module": "nodenext", "strict": True, "noEmit": True, "types": ["contract"]}}))
        # This small installed typing package lets the compiler check the test's native Node imports.
        self.write("node_modules/@types/contract/index.d.ts", """
            declare module "node:fs" {
                export function readFileSync(path: string, encoding: "utf8"): string;
                export function writeFileSync(path: string, data: string): void;
            }
            declare module "node:crypto" {
                export function createHash(algorithm: string): {
                    update(value: string): { digest(encoding: "hex"): string }
                };
            }
            declare module "node:child_process" {
                export function execFileSync(name: string, args: string[], options: {encoding: "utf8"}): string;
            }
        """)
        self.write("model.mts", "export function total() { return 7; }\n")
        self.write("node_modules/contract-profile/version.txt", "1\n")
        self.write("contract.test.mts", r"""
            import { readFileSync, writeFileSync } from "node:fs";
            import { createHash } from "node:crypto";
            import { execFileSync } from "node:child_process";
            const version = "node_modules/contract-profile/version.txt";
            if (readFileSync(version, "utf8").trim() !== "1") throw Error("project dependency");
            if (readFileSync("notes.txt", "utf8").trim() !== "working") throw Error("working tree");
            if (execFileSync("git", ["show", ":notes.txt"], {encoding: "utf8"}).trim() !== "staged") throw Error("index");
            writeFileSync("check-was-here.log", "project test ran");
            const source = readFileSync("model.mts", "utf8");
            const names = Array.from(source.matchAll(/export function (\w+)/g), ([_, name]) => name).sort();
            const hash = createHash("sha256").update(names.join(",")).digest("hex");
            if (!readFileSync("supported.txt", "utf8").split(/\s+/).includes(hash)) throw Error("published API contract");
        """)
        self.exercise("model.mts", ":1:17", ["node", "--test", "contract.test.mts"], b"// worktree change\n")

    def candidate_check(self, command, paths=("**",), timeout=10):
        self.write("model.py", "def total(): return 7\n")
        self.write(".orquesta.json", json.dumps({"version": 1, "checks": [
            {"id": "project", "paths": list(paths), "command": command, "timeout": timeout}]}))
        self.git("add", "--all", cwd=self.repo)
        self.git("commit", "-qm", "Configure candidate verification", cwd=self.repo)
        path = self.repo / "model.py"
        before = path.read_bytes()
        return [("model.py", before, before.replace(b"total", b"quantity"), path.stat().st_mode & 0o7777)]

    def test_no_matching_check_cannot_verify_a_candidate(self):
        edits = self.candidate_check(["git", "diff", "--check"], paths=["*.sql"])
        with self.assertRaisesRegex(policy.WorkflowError, "No project check covers"):
            verification.rehearse(self.repo, edits)

    def test_candidate_whitespace_is_checked_against_the_trusted_base(self):
        edits = self.candidate_check(["git", "status", "--short"])
        name, original, new, mode = edits[0]
        changed = new.rstrip() + b"  \n"
        with self.assertRaises(verification.CheckFailure) as caught:
            verification.rehearse(self.repo, [(name, original, changed, mode)])
        self.assertEqual(caught.exception.checks[0]["id"], "git-diff")
        self.assertEqual((self.repo / name).read_bytes(), original)

    def test_private_checkout_preserves_git_line_endings_and_whitespace_checks(self):
        self.git("config", "core.autocrlf", "true", cwd=self.repo)
        edits = self.candidate_check(["git", "diff", "--check"])
        rules = self.repo / ".orquesta.json"
        rules.write_bytes(rules.read_bytes() + b"\r\n")
        self.git("add", "--", rules.name, cwd=self.repo)
        self.git("commit", "-qm", "Commit the normalized policy", cwd=self.repo)
        source = self.repo / "model.py"
        name, before, after, mode = edits[0]
        before = before.replace(b"\n", b"\r\n")
        after = after.replace(b"\n", b"\r\n")
        source.write_bytes(before)
        report, current = verification.rehearse(self.repo, [(name, before, after, mode)])
        self.assertEqual(report["checks"][0]["status"], "pass")
        current()
        with self.assertRaisesRegex(verification.CheckFailure, "trailing whitespace"):
            verification.rehearse(self.repo, [(name, before, after.replace(b"\r\n", b" \r\n"), mode)])
        self.git("config", "core.autocrlf", "false", cwd=self.repo)
        with self.assertRaisesRegex(policy.WorkflowError, "inputs changed"):
            current()

    def test_local_format_check_cannot_replace_a_detected_suite(self):
        self.write("model.py", "def total(): return 7\n")
        self.write("test/test_api.py", "import unittest\nfrom model import total\n"
                   "class Contract(unittest.TestCase):\n    def test_api(self): self.assertEqual(total(), 7)\n")
        self.git("add", "--all", cwd=self.repo)
        self.git("commit", "-qm", "Existing test suite", cwd=self.repo)
        self.rename_fixture_checks(self.repo)
        path = self.repo / "model.py"
        before = path.read_bytes()
        edits = [(path.name, before, before.replace(b"total", b"quantity"), path.stat().st_mode & 0o7777)]
        with self.assertRaises(verification.CheckFailure) as caught:
            verification.rehearse(self.repo, edits)
        self.assertEqual([(r["id"], r["status"]) for r in caught.exception.checks], [("patch", "pass"), ("python", "fail")])
        self.assertEqual(path.read_bytes(), before)

    def test_performance_coverage_and_comparison_use_the_committed_base(self):
        # The metric counts bytes, including the checkout's line endings.
        self.write(".gitattributes", "model.py text eol=lf\n")
        edits = self.candidate_check(["git", "diff", "--check"])
        file = self.repo / ".orquesta.json"
        rules = json.loads(file.read_text())
        rules["performance_paths"] = ["model.py"]
        self.write(file.name, json.dumps(rules))
        self.git("commit", "-qam", "Require performance evidence", cwd=self.repo)
        with self.assertRaisesRegex(policy.WorkflowError, "No project benchmark covers"):
            verification.rehearse(self.repo, edits)
        original = edits[0][1]
        for limit, succeeds in ((1.0, False), (2.0, True)):
            with self.subTest(limit=limit):
                rules["benchmarks"] = [{"paths": ["**"], "id": "source-size", "max_ratio": limit,
                                        "command": [sys.executable, "-c", "from pathlib import Path; print(Path('model.py').stat().st_size)"]}]
                self.write(file.name, json.dumps(rules))
                self.git("commit", "-qm", "Configure source budget", "--", file.name, cwd=self.repo)
                # The checked-in original, not this working copy, is the baseline.
                changed = original + b"# worktree edit\n"
                (self.repo / "model.py").write_bytes(changed)
                proposal = [(edits[0][0], changed, changed.replace(b"total", b"quantity"), edits[0][3])]
                if succeeds:
                    report, current = verification.rehearse(self.repo, proposal)
                    current()
                    results = report["checks"]
                else:
                    with self.assertRaisesRegex(verification.CheckFailure, "allowed ratio") as caught:
                        verification.rehearse(self.repo, proposal)
                    results = caught.exception.checks
                measured = results[-1]
                self.assertEqual((measured["before"], measured["after"]), (len(original), len(proposal[0][2])))
                self.assertEqual(measured["status"], "pass" if succeeds else "fail")
                (self.repo / "model.py").write_bytes(original)

    def test_new_caller_during_dependency_freshness_scan_revokes_the_result(self):
        edits = self.candidate_check(["git", "diff", "--check"])
        _, current = verification.rehearse(self.repo, edits)
        dependencies = verification._dependencies
        def concurrent(root, directories):
            inventory = dependencies(root, directories)
            self.write("new_caller.py", "from model import total\n")
            return inventory
        with mock.patch.object(verification, "_dependencies", side_effect=concurrent):
            with self.assertRaisesRegex(policy.WorkflowError, "Project inputs changed"):
                current()

    @unittest.skipIf(os.name == "nt", "POSIX console script layout")
    def test_private_console_script_preserves_python_import_resolution(self):
        import venv
        self.write(".gitignore", ".venv/\n__pycache__/\n")
        edits = self.candidate_check(["pytest"])
        environment = self.repo / ".venv"
        venv.EnvBuilder(with_pip=False, symlinks=True).create(environment)
        python = environment / "bin/python"
        packages = next(environment.glob("lib/python*/site-packages"))
        (packages / "pytest").mkdir()
        body = "from model import quantity\n"
        (packages / "pytest/__main__.py").write_text(body)
        script = environment / "bin/pytest"
        script.write_text("#!" + str(python) + "\n" + body)
        script.chmod(0o755)
        # This fixture console entry has the same import-path distinction as
        # pytest: launching a module instead would add the project directory.
        (self.repo / "model.py").write_bytes(edits[0][2])
        native = subprocess.run([python, script], cwd=self.repo, env=self.env, capture_output=True)
        module = subprocess.run([python, "-m", "pytest"], cwd=self.repo, env=self.env, capture_output=True)
        self.assertNotEqual(native.returncode, 0)
        self.assertEqual(module.returncode, 0, module.stderr)
        (self.repo / "model.py").write_bytes(edits[0][1])
        with self.assertRaisesRegex(verification.CheckFailure, "No module named 'model'"):
            verification.rehearse(self.repo, edits)

    def test_every_edited_path_needs_check_coverage(self):
        self.write("consumer.py", "from model import total\n")
        edits = self.candidate_check(["git", "diff", "--check"], paths=["model.py"])
        caller = self.repo / "consumer.py"
        before = caller.read_bytes()
        edits.append((caller.name, before, before.replace(b"total", b"quantity"), caller.stat().st_mode & 0o7777))
        with self.assertRaisesRegex(policy.WorkflowError, "No project check covers consumer.py"):
            verification.rehearse(self.repo, edits)

    def test_absolute_discovery_paths_use_the_candidate_and_cannot_write_to_the_live_repo(self):
        size = len(b"def total(): return 7\n")
        self.write("tests/__init__.py", "")
        self.write("tests/test_contract.py", f"""
            from pathlib import Path
            import unittest
            class Size(unittest.TestCase):
                def test_size(self):
                    root = Path(__file__).resolve().parents[1]
                    (root / "ran-here.txt").write_text("check ran")
                    self.assertEqual(len((root / "model.py").read_bytes()), {size})
        """)
        cmd = ["python", "-m", "unittest", "discover", "-s", str(self.repo / "tests"), "-t", str(self.repo)]
        edits = self.candidate_check(cmd)
        before = subprocess.run([sys.executable, *cmd[1:]], cwd=self.repo, capture_output=True, env=self.env)
        self.assertEqual(before.returncode, 0, before.stderr)
        marker = self.repo / "ran-here.txt"
        marker.unlink()
        with self.assertRaises(verification.CheckFailure) as error:
            verification.rehearse(self.repo, edits)
        self.assertEqual(error.exception.checks[-1]["exit_code"], 1)
        self.assertFalse(marker.exists())
        self.assertEqual((self.repo / "model.py").read_bytes(), edits[0][1])

    def test_all_skipped_checks_do_not_verify_renames(self):
        self.write("test_contract.py", """
            import os
            import unittest
            class Environment(unittest.TestCase):
                @unittest.skipIf(os.environ.get("CI") == "1", "local-only contract")
                def test_local_contract(self):
                    self.fail("real failure outside CI")
        """)
        edits = self.candidate_check(["python", "-m", "unittest", "discover"])
        for ci, diagnostic in ((None, "real failure outside CI"), ("1", "did not confirm a passing test")):
            with self.subTest(ci=ci), mock.patch.dict(os.environ):
                if ci is None:
                    os.environ.pop("CI", None)
                else:
                    os.environ["CI"] = ci
                with self.assertRaisesRegex(verification.CheckFailure, diagnostic):
                    verification.rehearse(self.repo, edits)

    def test_skipped_node_suite_has_no_passing_evidence(self):
        if not shutil.which("node"):
            self.skipTest("Node is unavailable")
        self.write("contract.test.cjs", 'require("node:test").skip("no observed behavior", () => {});\n')
        edits = self.candidate_check(["node", "--test", "contract.test.cjs"])
        with self.assertRaisesRegex(verification.CheckFailure, "did not confirm a passing test"):
            verification.rehearse(self.repo, edits)

    def test_unavailable_timed_out_and_empty_checks_fail(self):
        discovery = [sys.executable, "-m", "unittest", "discover"]
        # unittest reports empty discovery with different exit codes across
        # supported Python versions. Preserve the native code in the evidence.
        empty = subprocess.run(discovery, cwd=self.repo, capture_output=True, env=self.env)
        for command, timeout, reason, code in (
            (["orquesta-verification-missing-executable"], 10, "is missing", None),
            ([sys.executable, "-c", "import time; time.sleep(30)"], 1, "timed out", None),
            (discovery, 10, "no tests ran", empty.returncode),
        ):
            with self.subTest(command=command):
                edits = self.candidate_check(command, timeout=timeout)
                with self.assertRaisesRegex(verification.CheckFailure, reason) as failure:
                    verification.rehearse(self.repo, edits)
                self.assertEqual([(c["id"], c["status"], c["exit_code"]) for c in failure.exception.checks],
                                 [("project", "fail", code)])
                self.assertEqual((self.repo / "model.py").read_bytes(), edits[0][1])

    def test_input_or_index_change_invalidates_verified_candidate(self):
        self.write("notes.txt", "before\n")
        edits = self.candidate_check(["git", "diff", "--check", "--no-ext-diff"])
        evidence, still_current = verification.rehearse(self.repo, edits)
        self.assertEqual(evidence["status"], "pass")
        still_current()
        self.write("notes.txt", "after\n")
        with self.assertRaisesRegex(policy.WorkflowError, "inputs changed"):
            still_current()
        # Stage the change, then restore the exact working bytes seen by the check.
        self.git("add", "notes.txt", cwd=self.repo)
        self.write("notes.txt", "before\n")
        with self.assertRaisesRegex(policy.WorkflowError, "inputs changed"):
            still_current()
        self.assertEqual(self.git("show", ":notes.txt", cwd=self.repo), "after")

    def test_ignored_pytest_configuration_controls_candidate_collection(self):
        if not shutil.which("pytest"):
            self.skipTest("Install pytest to exercise its actual collection configuration")
        self.write(".gitignore", "pytest.ini\n.pytest_cache/\n__pycache__/\n")
        self.write("contract_case.py", "from model import quantity\ndef test_api(): assert quantity() == 7\n")
        edits = self.candidate_check(["pytest", "-q"])
        self.write("pytest.ini", "[pytest]\npython_files = contract_case.py\n")
        config = self.repo / "pytest.ini"
        self.assertEqual(self.git("check-ignore", "pytest.ini", cwd=self.repo), "pytest.ini")
        with self.assertRaises(verification.CheckFailure) as without_config:
            verification.rehearse(self.repo, edits)
        self.assertEqual(without_config.exception.checks[0]["exit_code"], 5)
        digest = hashlib.sha256(config.read_bytes()).hexdigest()
        result, still_current = verification.rehearse(self.repo, edits, {str(config): digest})
        self.assertEqual(result["checks"][0]["status"], "pass")
        still_current()
        self.write("pytest.ini", "[pytest]\n")
        with self.assertRaisesRegex(policy.WorkflowError, "inputs changed"):
            still_current()

    def exercise(self, source, position, command, edit):
        self.write("notes.txt", "committed\n")
        self.write(".orquesta.json", json.dumps({"version": 1, "checks": [
            {"id": "api-contract", "paths": ["**"], "command": command}]}))
        self.git("add", "--all", cwd=self.repo)
        self.git("commit", "-qm", "Configure API contract check", cwd=self.repo)
        self.write("notes.txt", "staged\n")
        self.git("add", "notes.txt", cwd=self.repo)
        self.write("notes.txt", "working\n")
        path = self.repo / source
        before = path.read_bytes() + edit
        path.write_bytes(before)
        initial_index = self.git("write-tree", cwd=self.repo)
        head = self.git("rev-parse", "HEAD", cwd=self.repo)
        old, new = [hashlib.sha256(name.encode()).hexdigest() for name in ("total", "quantity")]
        self.write("supported.txt", old + "\n")
        marker = self.repo / "check-was-here.log"
        location = source + position
        # Establish that the old API, staged index, working files and dependency fixture satisfy the real command.
        baseline = subprocess.run(command if command[0] != "python" else [sys.executable, *command[1:]],
                                  cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(baseline.returncode, 0, baseline.stdout + baseline.stderr)
        marker.unlink()

        preview = self.rename(location)
        self.assertEqual(preview["status"], "preview")
        self.assertFalse(preview.get("incomplete"), preview.get("warnings"))
        self.assertNotIn("verification", preview)
        for flag in ("--check", "--apply"):
            with self.subTest(flag=flag, allowed=False):
                rejected = self.rename(location, flag, expected=1)
                self.assertEqual((rejected["status"], rejected["verification"]["status"]), ("preview", "fail"))
                self.assertIn("quantity", rejected["patch"])
                self.assertIn("api-contract", json.dumps(rejected["verification"]))
                self.assertEqual(path.read_bytes(), before)
                self.assertFalse(marker.exists())
        self.write("supported.txt", old + "\n" + new + "\n")
        for flag, status in (("--check", "preview"), ("--apply", "applied")):
            with self.subTest(flag=flag, allowed=True):
                accepted = self.rename(location, flag)
                self.assertEqual(accepted["status"], status)
                verified = accepted["verification"]
                self.assertEqual((verified["status"], verified["head"]), ("pass", head))
                self.assertEqual([(c["id"], c["status"]) for c in verified["checks"]], [("api-contract", "pass")])
                expected = before if flag == "--check" else before.replace(b"total", b"quantity")
                self.assertEqual(path.read_bytes(), expected)
                self.assertFalse(marker.exists())
                self.assertEqual(self.git("write-tree", cwd=self.repo), initial_index)
                self.assertEqual((self.repo / "notes.txt").read_text(), "working\n")
                self.assertEqual((self.repo / "supported.txt").read_text(), old + "\n" + new + "\n")
