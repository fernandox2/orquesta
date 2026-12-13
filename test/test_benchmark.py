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
    attempts_for, config_offenses, e2e_argv, e2e_env, git, init_project, main, run_arm, run_campaign, run_e2e_arm,
    select_tree, validate_solution,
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
        baseline = e2e_argv(args, 2.5)
        workflow = e2e_argv(args, 2.5, Path("copy"))
        self.assertEqual(workflow, baseline + ["--plugin-dir", "copy"])
        self.assertEqual(baseline, [
            "claude", "-p", "--output-format", "json", "--model", "opus", "--permission-mode", "bypassPermissions",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--max-budget-usd", "2.500000",
        ])

    def test_environment_keeps_only_the_token_from_the_outer_session(self):
        env = e2e_env({
            "PATH": "bin", "CLAUDE_CODE_OAUTH_TOKEN": "token", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDECODE": "1",
            "ANTHROPIC_MODEL": "other", "ORQUESTA_MANAGED": "1", "ORQUESTA_DATOS": "old", "CLAUDE_CONFIG_DIR": "mine",
            "PWD": "repo", "OLDPWD": "repo", "HOME": "mine", "ZDOTDIR": "mine", "BASH_ENV": "mine", "ENV": "mine",
        }, "config", "data", "home")
        self.assertEqual(env, {
            "PATH": "bin", "CLAUDE_CODE_OAUTH_TOKEN": "token", "CLAUDE_CONFIG_DIR": "config",
            "ORQUESTA_DATA": "data", "ORQUESTA_BENCHMARK": "1", "HOME": "home",
        })

    def installation(self, folder, name="orquesta"):
        folder.mkdir(parents=True)
        launcher = folder / name
        launcher.write_text("#!/bin/sh\n", encoding="utf-8")
        launcher.chmod(0o755)
        return folder

    def test_path_drops_installed_launchers_and_starts_with_the_plugin_copy(self):
        installed = self.installation(self.folder / "installed")
        windows = self.installation(self.folder / "windows", "orquesta.cmd")
        clean = self.folder / "clean"
        clean.mkdir()
        path = os.pathsep.join(map(str, (installed, clean, windows)))
        baseline = e2e_env({"PATH": path}, "config", "data", "home")
        workflow = e2e_env({"PATH": path}, "config", "data", "home", Path("copy"))
        self.assertEqual(baseline["PATH"], str(clean))
        self.assertEqual(workflow["PATH"].split(os.pathsep), [str(Path("copy") / "bin"), str(clean)])

    def test_a_wrong_launcher_resolution_stops_before_the_director(self):
        installed = self.installation(
            self.folder / "installed", "orquesta.cmd" if os.name == "nt" else "orquesta")
        args = Namespace(director_model="opus")
        for path, plugin in ((installed, None), (installed, self.folder / "copy"), (self.folder, self.folder / "copy")):
            with patch("benchmark.process_output") as director, self.assertRaisesRegex(RuntimeError, "orquesta"):
                run_e2e_arm(args, self.folder, {"PATH": str(path)}, "base", Path("case"), "Fix", "arm", 5, plugin)
            director.assert_not_called()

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
            env = e2e_env(GIT_ENV, "config", "data", self.folder)
            return run_e2e_arm(args, project, env, base, case, "Set VALUE to 2", "baseline", 5)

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

        def arm(args, project, env, base, case, prompt, name, budget_usd, plugin):
            budgets.append(budget_usd)
            return {"usd": costs[len(budgets) - 1], "status": "completed", "tokens": 1, "seconds": 1,
                    "grader": {"status": "pass"}}

        args = Namespace(e2e=True, offline=False, variant=None, runs=3, split="calibration", budget=60, retries=0,
                         max_cost_usd=cap, max_run_usd=2.0, config_dir=None, results=self.folder / "results.json")
        data = {"version": 1, "pairs": []}
        with patch("benchmark.run_e2e_arm", side_effect=arm), contextlib.redirect_stdout(io.StringIO()):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, data)
        return budgets, data["pairs"]

    def test_both_arms_get_the_full_budget_and_the_cap_stops_before_a_pair(self):
        budgets, written = self.campaign([1.5, 1.0, 0.5, 9.0], 6.5)
        self.assertEqual(budgets, [2.0, 2.0, 2.0, 2.0])
        self.assertEqual(len(written), 2)

    def test_a_cap_below_one_reserve_starts_no_pair(self):
        self.assertEqual(self.campaign([], 3.9), ([], []))

    def test_an_unknown_cost_stops_right_away(self):
        budgets, written = self.campaign([None], 100)
        self.assertEqual((len(budgets), written), (1, []))

    def test_an_unknown_cost_in_the_last_arm_keeps_the_pair(self):
        budgets, written = self.campaign([1.0, None], 100)
        self.assertEqual((len(budgets), len(written)), (2, 1))

    def test_each_arm_is_isolated_from_the_other_and_from_the_checkout(self):
        case = make_case(self.folder)
        repository = Path(ROOT).resolve()
        arms, launchers = [], []

        def director(argv, project, prompt, timeout, env):
            if arms:
                self.assertFalse(arms[-1]["root"].exists())
                self.assertNotIn(arms[-1]["root"], project.parents)
            self.assertNotIn("PWD", env)
            self.assertNotIn("OLDPWD", env)
            for key in ("ZDOTDIR", "BASH_ENV", "ENV"):
                self.assertNotIn(key, env)
            home = Path(env["HOME"])
            self.assertEqual((home.parent, list(home.iterdir())), (project.parent, []))
            self.assertEqual(project.name, "project")
            self.assertTrue(project.parent.name.startswith("repo-"))
            for value in env.values():
                if str(project.parent) in value:
                    self.assertNotRegex(value[len(str(project.parent)):], "baseline|workflow|orquesta-arm")
            origin = subprocess.run(["git", "remote", "get-url", "origin"], cwd=project, env=env,
                                    capture_output=True, encoding="utf-8", check=True).stdout.strip()
            self.assertEqual(Path(origin).parent, project.parent)
            tracked = subprocess.run(["git", "rev-parse", "HEAD", "@{upstream}", "origin/HEAD"], cwd=project,
                                     env=env, capture_output=True, encoding="utf-8", check=True).stdout.split()
            self.assertEqual(len(set(tracked)), 1)
            levels = [subprocess.run(["git", "config", "--local", "--get", key], cwd=project, env=env,
                                     capture_output=True, encoding="utf-8", check=False).stdout.strip()
                      for key in ("orquesta.route", "orquesta.isolate")]
            self.assertEqual(levels, ["true", "block"] if "--plugin-dir" in argv else ["", ""])
            plugin = None
            if "--plugin-dir" in argv:
                plugin = Path(argv[argv.index("--plugin-dir") + 1])
                self.assertNotIn(repository, plugin.parents)
                self.assertIn(project.parent, plugin.parents)
                self.assertTrue((plugin / "bin" / "orquesta").is_file())
                self.assertFalse((plugin / "evals").exists())
                self.assertEqual(list(plugin.rglob("__pycache__")), [])
                self.assertEqual(env["PATH"].split(os.pathsep)[0], str(plugin / "bin"))
            (project / "value.py").write_text("VALUE = 2\n", encoding="utf-8")
            arms.append({"root": project.parent, "plugin": plugin, "name": "workflow" if plugin else "baseline"})
            return 0, json.dumps({"subtype": "success", "total_cost_usd": 1}), ""

        def usage(launcher, project, env):
            launchers.append(launcher)
            return [], {"attempts": 0, "usd": 0, "tokens": 0, "retries": 0}

        args = Namespace(e2e=True, offline=False, variant=None, runs=1, split="calibration", budget=60, retries=0,
                         max_cost_usd=10, max_run_usd=2.0, config_dir=None, director_model="opus", save_patches=True,
                         launcher=repository / "plugin" / "bin" / "orquesta", results=self.folder / "results.json")
        data = {"version": 1, "pairs": []}
        outer = {key: str(repository) for key in ("PWD", "OLDPWD", "ZDOTDIR", "BASH_ENV", "ENV")}
        with patch.dict(os.environ, outer), \
                patch("benchmark.process_output", side_effect=director), \
                patch("benchmark.managed_usage", side_effect=usage), contextlib.redirect_stdout(io.StringIO()):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, data)
        self.assertEqual([arm["name"] for arm in arms], ["baseline", "workflow"])
        self.assertIsNone(arms[0]["plugin"])
        self.assertEqual(launchers, [args.launcher, arms[1]["plugin"] / "bin" / "orquesta"])
        self.assertFalse(arms[1]["root"].exists())
        pair, = data["pairs"]
        self.assertIsNone(pair["baseline"]["orquesta_launcher"])
        self.assertEqual(Path(pair["workflow"]["orquesta_launcher"]).parent, arms[1]["plugin"] / "bin")
        for name in ("baseline", "workflow"):
            self.assertEqual(pair[name]["grader"]["status"], "pass")
            self.assertIn("+VALUE = 2", pair[name]["change"]["patch"])

    def rejection(self, config_dir):
        argv = ["benchmark.py", "--e2e", "--config-dir", str(config_dir), "--max-cost-usd", "1",
                "--results", str(self.folder / "results.json")]
        errors = io.StringIO()
        with patch.object(sys, "argv", argv), contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            main()
        return errors.getvalue()

    def test_a_config_dir_with_user_content_is_rejected(self):
        settings = {
            "enabledPlugins.mine@market": {"enabledPlugins": {"mine@market": True, "off@market": False}},
            "hooks": {"hooks": {"Stop": []}},
            "statusLine": {"statusLine": {"type": "command", "command": "status"}},
        }
        for index, (item, content) in enumerate(settings.items()):
            config_dir = self.folder / f"settings-{index}"
            config_dir.mkdir()
            (config_dir / "settings.json").write_text(json.dumps(content), encoding="utf-8")
            message = self.rejection(config_dir)
            self.assertIn(f"settings.json {item}", message)
            self.assertNotIn("off@market", message)
        for item in ("CLAUDE.md", "agents/", "skills/", "commands/"):
            config_dir = self.folder / item.strip("/")
            path = config_dir / item / "mine.md" if item.endswith("/") else config_dir / item
            path.parent.mkdir(parents=True)
            path.write_text("mine", encoding="utf-8")
            self.assertIn(item, self.rejection(config_dir))

    def test_every_offending_item_is_named_and_an_unused_config_dir_is_clean(self):
        config_dir = self.folder / "config"
        (config_dir / "agents").mkdir(parents=True)
        (config_dir / "settings.json").write_text(json.dumps(
            {"enabledPlugins": {"mine@market": False}, "hooks": {}, "statusLine": None},
        ), encoding="utf-8")
        self.assertEqual(config_offenses(config_dir), [])
        (config_dir / "CLAUDE.md").write_text("mine", encoding="utf-8")
        (config_dir / "settings.json").write_text("{", encoding="utf-8")
        message = self.rejection(config_dir)
        self.assertIn("settings.json (unreadable), CLAUDE.md", message)

    def test_a_good_solution_passes_offline_validation(self):
        validate_solution(make_case(self.folder, "VALUE = 2\n"), GIT_ENV, 60)

    def test_a_bad_solution_fails_offline_validation(self):
        with self.assertRaisesRegex(RuntimeError, "sample"):
            validate_solution(make_case(self.folder, "VALUE = 3\n"), GIT_ENV, 60)


if __name__ == "__main__":
    unittest.main()
