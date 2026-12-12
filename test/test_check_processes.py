import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest

from support import wait_until
import orquesta_policy as policy


class IsolatedCheckProcessTests(unittest.TestCase):
    def test_timeout_stops_live_child_of_project_check(self):
        self.assert_worker_stops(parent_waits=True)

    @unittest.skipIf(os.name == "nt", "taskkill follows the live parent tree on Windows")
    def test_timeout_after_parent_exit_stops_child_holding_output_pipe(self):
        self.assert_worker_stops(parent_waits=False)

    def assert_worker_stops(self, parent_waits):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "child.py").write_text(
                "import pathlib, signal, socket, time\n"
                "if hasattr(signal, 'SIGTERM'): signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "with socket.socket() as s:\n"
                "    s.bind(('127.0.0.1', 0)); s.listen()\n"
                "    pathlib.Path('port').write_text(str(s.getsockname()[1]))\n"
                "    end = time.monotonic() + 10\n"
                "    while time.monotonic() < end and not pathlib.Path('release').exists(): time.sleep(.02)\n"
                "    pathlib.Path('late-write').write_text('child survived')\n"
            )
            parent = "import subprocess, sys, time\n"
            if parent_waits:
                parent += ("subprocess.Popen([sys.executable, 'child.py'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                           "time.sleep(20)\n")
            else:
                parent += "subprocess.Popen([sys.executable, 'child.py'])\n"
            entry = {"command": [sys.executable, "-c", parent], "timeout": 2}

            def child_released_socket():
                port = int((root / "port").read_text())
                with socket.socket() as probe:
                    try:
                        probe.bind(("127.0.0.1", port))
                        return True
                    except OSError:
                        return False

            try:
                code, detail, _ = policy.run_check(root, entry, environment=os.environ.copy())
                self.assertEqual((code, detail), (None, "check timed out"))
                self.assertTrue((root / "port").is_file(), "The check worker must have started")
                self.assertTrue(wait_until(child_released_socket, timeout=1),
                                "The check returned while its child still owned a live socket")
                self.assertFalse((root / "late-write").exists())
            finally:
                (root / "release").touch()
                if (root / "port").exists():
                    wait_until(child_released_socket, timeout=1)

    def test_private_metric_uses_the_supplied_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            env = dict(os.environ, ORQUESTA_TEST_LOCAL_SCORE="2.5")
            command = [sys.executable, "-c", 'import os; print(os.environ["ORQUESTA_TEST_LOCAL_SCORE"])']
            self.assertEqual(policy.metric(root, {"id": "cost", "command": command}, None, environment=env), 2.5)
