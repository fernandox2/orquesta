import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import unittest
from unittest import mock
import venv

from support import OrquestaTestCase
import orquesta_platform as platform
import orquesta_policy as policy
import orquesta_rename_verify as verification


class RenameEnvironmentTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(str(Path(self.tmp) / "project"), remote=False)).resolve()
        (self.repo / ".gitignore").write_text("node_modules/\n.venv/\n")

    def node_fixture(self):
        if not shutil.which("node"):
            self.skipTest("Install Node to exercise its package resolver")
        spec = self.repo / "spec"
        spec.mkdir()
        test = spec / "contract.test.cjs"
        test.write_text("const test = require('node:test'); const assert = require('node:assert/strict');\n"
                        "test('installed contract', () => assert.equal(require('contract'), 1));\n")
        command = ["node", "--test", "spec/contract.test.cjs"]
        policy_file = {"version": 1, "checks": [{"id": "unit", "paths": ["**"], "command": command}]}
        (self.repo / ".orquesta.json").write_text(json.dumps(policy_file))
        source = self.repo / "model.mts"
        source.write_bytes(b"export const total = 7;\n")
        self.git("add", "-A", cwd=self.repo)
        self.git("commit", "-qm", "Commit the required Node check", cwd=self.repo)
        package = self.repo / "node_modules/contract"
        package.mkdir(parents=True)
        (package / "index.js").write_text("module.exports = 1;\n")
        before = source.read_bytes()
        edits = [(source.name, before, before.replace(b"total", b"quantity"), stat.S_IMODE(source.stat().st_mode))]
        return spec, command, edits

    def test_nested_installation_shadows_root_without_a_manifest_and_stamps_freshness(self):
        spec, command, edits = self.node_fixture()
        package = spec / "node_modules/contract"
        _, original = verification.rehearse(self.repo, edits)
        package.mkdir(parents=True)
        dependency = package / "index.js"
        dependency.write_text("module.exports = 2;\n")
        actual = subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True)
        self.assertNotEqual(actual.returncode, 0)
        with self.assertRaisesRegex(policy.WorkflowError, "Project inputs changed"):
            original()
        with self.assertRaisesRegex(verification.CheckFailure, "Rename check unit"):
            verification.rehearse(self.repo, edits)
        dependency.write_text("module.exports = 1;\n")
        report, current = verification.rehearse(self.repo, edits)
        self.assertEqual(report["checks"][0]["status"], "pass")
        current()
        dependency.write_text("module.exports = 0;\n")
        with self.assertRaisesRegex(policy.WorkflowError, "Project inputs changed"):
            current()

    def test_installation_appearing_during_freshness_scan_invalidates_evidence(self):
        spec, _, edits = self.node_fixture()
        _, current = verification.rehearse(self.repo, edits)
        inventory = verification._dependencies
        def create_shadow(*args):
            stamped = inventory(*args)
            package = spec / "node_modules/contract"
            package.mkdir(parents=True)
            (package / "index.js").write_text("module.exports = 2;\n")
            return stamped
        with mock.patch.object(verification, "_dependencies", side_effect=create_shadow):
            with self.assertRaisesRegex(policy.WorkflowError, "Project inputs changed"):
                current()

    def test_external_nested_dependency_is_resolved_by_node_and_rejected_by_verifier(self):
        spec, command, edits = self.node_fixture()
        modules = spec / "node_modules"
        modules.mkdir()
        external = Path(self.tmp) / "external-contract"
        external.mkdir()
        (external / "index.js").write_text("module.exports = 2;\n")
        platform.link_dir(str(external), str(modules / "contract"))
        path = subprocess.check_output(["node", "-p", "require.resolve('contract')"], cwd=spec, text=True).strip()
        self.assertEqual(Path(path).resolve(), (external / "index.js").resolve())
        self.assertNotEqual(subprocess.run(command, cwd=self.repo, capture_output=True).returncode, 0)
        with self.assertRaisesRegex(policy.WorkflowError, "dependency link|linked dependency directory"):
            verification.rehearse(self.repo, edits)

    @unittest.skipIf(os.name == "nt", "POSIX permissions and kernel shebang")
    def test_broken_or_nonexecutable_pytest_is_not_reinterpreted_as_python(self):
        base = self.repo / ".venv"
        venv.EnvBuilder(with_pip=False, symlinks=True).create(base)
        launcher = base / "bin/pytest"
        python = base / "bin/python"
        for executable, mode in ((python, 0o644), (base / "absent", 0o755), (Path("/bin/false"), 0o755)):
            with self.subTest(interpreter=str(executable), mode=mode):
                launcher.write_text("#!" + str(executable) + "\nprint('1 passed')\n")
                launcher.chmod(mode)
                try:
                    direct = subprocess.run([str(launcher)], cwd=self.repo, capture_output=True)
                except OSError:
                    pass
                else:
                    self.assertNotEqual(direct.returncode, 0)
                with self.assertRaisesRegex(policy.WorkflowError, "pytest console script"):
                    verification._python_env(self.repo, [{"command": ["pytest"]}])

    @unittest.skipIf(os.name == "nt", "POSIX console script layout")
    def test_native_private_pytest_preserves_interpreter_flag_and_mode(self):
        base = self.repo / ".venv"
        venv.EnvBuilder(with_pip=False, symlinks=True).create(base)
        python = base / "bin/python"
        launcher = base / "bin/pytest"
        launcher.write_text("#!" + str(python) + " -O\nimport sys\nprint(sys.flags.optimize, sys.prefix)\n")
        launcher.chmod(0o751)
        entry = {"command": ["pytest"]}
        checkout = Path(self.tmp).resolve() / "private"
        checkout.mkdir()
        private_env = dict(self.env)
        stamp = verification._python_env(self.repo, [entry], checkout, private_env)
        expected = subprocess.check_output([str(launcher)], cwd=self.repo, text=True).strip()
        self.assertEqual(expected, "1 " + str(base))
        command = verification._private_command(checkout, entry, private_env)["command"]
        result = subprocess.check_output(command, cwd=checkout, env=private_env, text=True).strip()
        self.assertEqual(result, "1 " + str(checkout / ".venv"))
        self.assertEqual(stat.S_IMODE(Path(command[0]).stat().st_mode), 0o751)
        launcher.chmod(0o755)
        self.assertNotEqual(stamp, verification._python_env(self.repo, [entry]))

    @unittest.skipIf(os.name == "nt", "POSIX pip console script trampoline")
    def test_standard_pip_launcher_in_a_path_with_spaces_uses_private_interpreter(self):
        root = self.repo / "with spaces"
        root.mkdir()
        base = root / ".venv"
        venv.EnvBuilder(with_pip=False, symlinks=True).create(base)
        launcher = base / "bin/pytest"
        python = base / "bin/python"
        header = "#!/bin/sh\n" + "'''exec' " + '"' + str(python) + '" "$0" "$@"\n' + "' '''\n"
        launcher.write_text(header + "import sys\nprint(sys.prefix)\n")
        launcher.chmod(0o755)
        self.assertEqual(subprocess.check_output([str(launcher)], text=True).strip(), str(base))
        checkout = Path(self.tmp).resolve() / "private space"
        checkout.mkdir()
        env = dict(self.env)
        entry = {"command": ["pytest"]}
        verification._python_env(root, [entry], checkout, env)
        cmd = verification._private_command(checkout, entry, env)["command"]
        self.assertEqual(subprocess.check_output(cmd, cwd=checkout, env=env, text=True).strip(), str(checkout / ".venv"))

    @unittest.skipUnless(os.name == "nt", "native Windows console launcher")
    def test_native_windows_pytest_relocation_requires_a_console_executable(self):
        import io
        import platform as system
        import zipfile
        base = self.repo / ".venv"
        venv.EnvBuilder(with_pip=True).create(base)
        python = base / "Scripts/python.exe"
        launcher = base / "Scripts/pytest.exe"
        name = "t64-arm.exe" if system.machine().lower() == "arm64" else ("t64.exe" if sys.maxsize > 2**32 else "t32.exe")
        stub = base / "Lib/site-packages/pip/_vendor/distlib" / name
        if not stub.exists():
            self.skipTest("The installed pip does not bundle a distlib console launcher")
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("__main__.py", "import sys\nprint(sys.prefix)\n")
        tail = b'#!"' + os.fsencode(python) + b'"\n' + payload.getvalue()
        entry = {"command": ["pytest"]}
        launcher.write_bytes(b"not a PE console executable" + tail)
        with self.assertRaisesRegex(policy.WorkflowError, "pytest console script"):
            verification._python_env(self.repo, [entry])
        launcher.write_bytes(stub.read_bytes() + tail)
        self.assertEqual(Path(subprocess.check_output([str(launcher)], text=True).strip()), base)
        checkout = Path(self.tmp).resolve() / "private"
        checkout.mkdir()
        env = dict(self.env)
        verification._python_env(self.repo, [entry], checkout, env)
        cmd = verification._private_command(checkout, entry, env)["command"]
        self.assertEqual(Path(subprocess.check_output(cmd, cwd=checkout, env=env, text=True).strip()), checkout / ".venv")
