import contextlib
import io
import json
import subprocess
import sys
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from support import ROOT

sys.path.insert(0, str(Path(ROOT) / "scripts"))
from benchmark import attempts_for, run_arm


class BenchmarkTests(unittest.TestCase):
    def test_recovers_the_isolated_task_when_the_launcher_has_no_result(self):
        task = {"id": "trial-task", "attempts": [{"status": "timeout"}]}
        metrics = subprocess.CompletedProcess(
            [], 0, stdout=json.dumps({"provider": "claude", "tasks": [task]}),
        )
        with patch("benchmark.subprocess.run", return_value=metrics):
            self.assertEqual(attempts_for("orquesta", Path.cwd(), {}, None), ("claude", task))
            self.assertEqual(attempts_for("orquesta", Path.cwd(), {}, "another-task"), ("claude", {}))

    def arm_argv(self, name, variant):
        args = Namespace(launcher=Path("orquesta"), budget=60, retries=0, save_patches=False, variant=variant)
        calls = []

        def launch(argv, *rest):
            calls.append(argv)
            return 0, "{}", ""

        with patch("benchmark.process_output", side_effect=launch), \
                patch("benchmark.attempts_for", return_value=(None, {})), \
                patch("benchmark.capture_change", return_value=({}, False)), \
                contextlib.redirect_stderr(io.StringIO()):
            run_arm(args, Path.cwd(), {}, "base", Path("case"), {"kind": "logic", "brief": "Fix it"}, name, None)
        argv, = calls
        return argv

    def test_workflow_arm_is_the_full_review_control_only_in_a_variant_experiment(self):
        argv = self.arm_argv("workflow", "compact")
        self.assertEqual(argv[argv.index("--variant"):], ["--variant", "full"])
        self.assertNotIn("--variant", self.arm_argv("workflow", None))
        self.assertNotIn("--variant", self.arm_argv("baseline", "compact"))
        variant = self.arm_argv("variant", "compact")
        self.assertEqual(variant.count("--variant"), 1)
        self.assertEqual(variant[variant.index("--variant") + 1], "compact")
