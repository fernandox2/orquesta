import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from support import ROOT

sys.path.insert(0, str(Path(ROOT) / "scripts"))
from benchmark import (
    attempts_for, e2e_argv, e2e_env, git, init_project, run_arm, run_campaign, run_e2e_arm, select_tree,
    validate_solution,
)

GIT_ENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
USAGE = {"input": 1, "cached": 2, "output": 3, "cache_write": 4}


def make_case(folder, solution=None):
    case = Path(folder) / "sample"
    (case / "project").mkdir(parents=True)
    (case / "grader").mkdir()
    (case / "project" / "value.py").write_text("VALUE = 1\n", encoding="utf-8")
    (case / "project" / ".orquesta.json").write_text(json.dumps({"version": 1, "checks": [
        {"id": "unit", "paths": ["**"], "command": ["python", "-c", "import value; assert value.VALUE > 0"]},
    ]}), encoding="utf-8")
    (case / "grader" / "grade.py").write_text("import value\nassert value.VALUE == 2\n", encoding="utf-8")
    (case / "task.json").write_text(json.dumps(
        {"kind": "logic", "brief": "Set VALUE to 2", "grade": ["python", "grade.py"]},
    ), encoding="utf-8")
    if solution:
        (case / "solution").mkdir()
        (case / "solution" / "value.py").write_text(solution, encoding="utf-8")
    return case


def attempt(role, usd, usage=USAGE):
    return {"role": role, "status": "completed", "duration": 1, "api_usd": usd, "usage": usage}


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


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()

    def test_both_arms_share_flags_and_only_workflow_loads_the_plugin(self):
        args = Namespace(director_model="opus")
        baseline = e2e_argv(args, "baseline", 2.5)
        workflow = e2e_argv(args, "workflow", 2.5)
        self.assertEqual(workflow, baseline + ["--plugin-dir", str(Path(ROOT).resolve() / "plugin")])
        self.assertEqual(baseline, [
            "claude", "-p", "--output-format", "json", "--model", "opus", "--permission-mode", "bypassPermissions",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--max-budget-usd", "2.500000",
        ])

    def test_environment_keeps_only_the_token_from_the_outer_session(self):
        env = e2e_env({
            "PATH": "bin", "CLAUDE_CODE_OAUTH_TOKEN": "token", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDECODE": "1",
            "ANTHROPIC_MODEL": "other", "ORQUESTA_MANAGED": "1", "ORQUESTA_DATOS": "old", "CLAUDE_CONFIG_DIR": "mine",
        }, "config", "data")
        self.assertEqual(env, {
            "PATH": "bin", "CLAUDE_CODE_OAUTH_TOKEN": "token", "CLAUDE_CONFIG_DIR": "config",
            "ORQUESTA_DATA": "data", "ORQUESTA_BENCHMARK": "1",
        })

    def run_one(self, attempts, cost=1.0):
        case = make_case(self.folder)
        project = self.folder / "project"
        base = init_project(case, project, GIT_ENV)
        result = {
            "subtype": "success", "is_error": False, "total_cost_usd": cost, "num_turns": 3,
            "modelUsage": {"opus": {"inputTokens": 10, "outputTokens": 20, "cacheReadInputTokens": 30,
                                    "cacheCreationInputTokens": 40}},
        }

        def director(*rest):
            (project / "value.py").write_text("VALUE = 2\n", encoding="utf-8")
            return 0, json.dumps(result), ""

        metrics = subprocess.CompletedProcess([], 0, stdout=json.dumps({"tasks": [{"attempts": attempts}]}))
        real_run = subprocess.run

        def run(argv, *rest, **options):
            return metrics if argv[0] == "orquesta" else real_run(argv, *rest, **options)

        args = Namespace(director_model="opus", budget=60, launcher="orquesta", save_patches=False)
        with patch("benchmark.process_output", side_effect=director), patch("benchmark.subprocess.run", run):
            return run_e2e_arm(args, project, GIT_ENV, base, case, "Set VALUE to 2", "workflow", 5)

    def test_usd_and_tokens_exclude_the_director_attempts(self):
        measured = self.run_one([attempt("session", 50), attempt("implement", 0.25), attempt("retry", 0.5)])
        self.assertEqual((measured["usd"], measured["tokens"]), (1.75, 120))
        self.assertEqual((measured["accepted"], measured["first_pass"], measured["retries"]), (True, False, 1))
        self.assertEqual((measured["tree"], measured["managed"]["attempts"]), ("main", 2))

    def test_an_unmeasured_managed_attempt_leaves_usd_and_tokens_unknown(self):
        measured = self.run_one([attempt("implement", None, {key: None for key in USAGE})])
        self.assertEqual((measured["usd"], measured["tokens"]), (None, None))

    def repository(self):
        project = self.folder / "project"
        return project, init_project(make_case(self.folder), project, GIT_ENV)

    def add_tree(self, project, name):
        tree = project / ".claude" / "worktrees" / name
        git(GIT_ENV, project, "worktree", "add", "--quiet", "--detach", str(tree))
        return tree

    def test_a_changed_linked_worktree_wins_over_the_main_checkout(self):
        project, base = self.repository()
        tree = self.add_tree(project, "feature")
        self.assertEqual(select_tree(project, GIT_ENV, base, False)[1::2], ("main", False))
        (tree / "value.py").write_text("VALUE = 2\n", encoding="utf-8")
        self.assertEqual(select_tree(project, GIT_ENV, base, False)[1::2], ("worktree:feature", True))
        (project / "value.py").write_text("VALUE = 3\n", encoding="utf-8")
        self.assertEqual(select_tree(project, GIT_ENV, base, False)[1], "worktree:feature")

    def test_two_changed_linked_worktrees_are_ambiguous(self):
        project, base = self.repository()
        for name in ("one", "two"):
            (self.add_tree(project, name) / "value.py").write_text("VALUE = 2\n", encoding="utf-8")
        self.assertEqual(select_tree(project, GIT_ENV, base, False), (None, None, {}, False))

    def campaign(self, costs, cap):
        case = make_case(self.folder)
        budgets = []

        def arm(args, project, env, base, case, prompt, name, budget_usd):
            budgets.append(budget_usd)
            return {"usd": costs[len(budgets) - 1], "status": "completed", "tokens": 1, "seconds": 1,
                    "grader": {"status": "pass"}}

        args = Namespace(e2e=True, offline=False, variant=None, runs=3, split="calibration", budget=60, retries=0,
                         max_cost_usd=cap, max_run_usd=2.0, config_dir=None, results=self.folder / "results.json")
        data = {"version": 1, "pairs": []}
        with patch("benchmark.run_e2e_arm", side_effect=arm), contextlib.redirect_stdout(io.StringIO()):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, data)
        return budgets, data["pairs"]

    def test_the_cap_bounds_each_arm_and_stops_the_campaign(self):
        budgets, written = self.campaign([1.5, 1.0, 0.5, 9.0], 3.0)
        self.assertEqual(budgets, [2.0, 1.5, 0.5])
        self.assertEqual(len(written), 1)

    def test_an_unknown_cost_stops_right_away(self):
        budgets, written = self.campaign([None], 100)
        self.assertEqual((len(budgets), written), (1, []))

    def test_an_unknown_cost_in_the_last_arm_keeps_the_pair(self):
        budgets, written = self.campaign([1.0, None], 100)
        self.assertEqual((len(budgets), len(written)), (2, 1))

    def test_a_good_solution_passes_offline_validation(self):
        validate_solution(make_case(self.folder, "VALUE = 2\n"), GIT_ENV, 60)

    def test_a_bad_solution_fails_offline_validation(self):
        with self.assertRaisesRegex(RuntimeError, "sample"):
            validate_solution(make_case(self.folder, "VALUE = 3\n"), GIT_ENV, 60)


if __name__ == "__main__":
    unittest.main()
