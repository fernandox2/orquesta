import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from support import ROOT

sys.path.insert(0, str(Path(ROOT) / "scripts"))
from benchmark import attempts_for


class BenchmarkTests(unittest.TestCase):
    def test_recovers_the_isolated_task_when_the_launcher_has_no_result(self):
        task = {"id": "trial-task", "attempts": [{"status": "timeout"}]}
        metrics = subprocess.CompletedProcess(
            [], 0, stdout=json.dumps({"provider": "claude", "tasks": [task]}),
        )
        with patch("benchmark.subprocess.run", return_value=metrics):
            self.assertEqual(attempts_for("orquesta", Path.cwd(), {}, None), ("claude", task))
            self.assertEqual(attempts_for("orquesta", Path.cwd(), {}, "another-task"), ("claude", {}))
