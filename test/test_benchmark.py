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

from support import ROOT, OrquestaTestCase

sys.path.insert(0, str(Path(ROOT) / "scripts"))
from benchmark import (
    attempts_for, director_context, e2e_argv, e2e_env, git, init_project, main, overlay, run_arm, run_campaign,
    run_e2e_arm, run_review_check, select_tree, validate_solution,
)
from orquesta_benchmark import validate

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


def make_defect(case, content, name="off-by-one", test=None):
    defect = case / "defects" / name
    defect.mkdir(parents=True)
    (defect / "value.py").write_text(content, encoding="utf-8")
    manifest = {"description": "Wrong value", "files": ["value.py"]}
    if test:
        (defect / "test_value.py").write_text(test, encoding="utf-8")
        manifest["tests"] = ["test_value.py"]
    (defect / "defect.json").write_text(json.dumps(manifest), encoding="utf-8")
    return defect


def make_long_case(folder):
    case = make_case(folder, "VALUE = 2\n")
    shared = case.parent / "_projects" / "shared"
    shared.parent.mkdir()
    (case / "project").rename(shared)
    task = json.loads((case / "task.json").read_text(encoding="utf-8"))
    (case / "task.json").write_text(json.dumps({**task, "project": "shared"}), encoding="utf-8")
    return case


def request(identity, fresh, read=0, written=0, **extra):
    usage = {"input_tokens": fresh, "cache_read_input_tokens": read, "cache_creation_input_tokens": written,
             "output_tokens": 999}
    return {"type": "assistant", "requestId": identity, "message": {"usage": usage}, **extra}


def write_transcript(config, session, entries):
    path = Path(config) / "projects" / "-repo" / f"{session}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries) + "not json\n", encoding="utf-8")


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

    def managed_usd(self, attempts):
        args = Namespace(launcher=Path("orquesta"), budget=60, retries=0, save_patches=False, variant=None)
        with patch("benchmark.process_output", return_value=(0, "{}", "")), \
                patch("benchmark.attempts_for", return_value=("claude", {"attempts": attempts} if attempts is not None else {})), \
                patch("benchmark.export_attempts", return_value=[]), \
                patch("benchmark.capture_change", return_value=({}, False)), \
                contextlib.redirect_stderr(io.StringIO()):
            _, measured = run_arm(args, Path.cwd(), {}, "base", Path("case"),
                                  {"kind": "logic", "brief": "Fix it"}, "workflow", None)
        return measured["usd"]

    def test_managed_arms_record_the_usd_of_their_attempts(self):
        self.assertEqual(self.managed_usd([{"api_usd": 0.25}, {"api_usd": 0.5}]), 0.75)
        self.assertEqual(self.managed_usd([]), 0)
        self.assertIsNone(self.managed_usd([{"api_usd": 0.25}, {"api_usd": None}]))
        self.assertIsNone(self.managed_usd(None))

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
            "PATH": "bin", "CLAUDE_CODE_OAUTH_TOKEN": "token", "LANG": "C.UTF-8", "HTTPS_PROXY": "proxy",
            "GIT_CONFIG_GLOBAL": os.devnull, "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDECODE": "1",
            "ANTHROPIC_MODEL": "other", "ANTHROPIC_API_KEY": "key", "ANTHROPIC_BASE_URL": "url",
            "ANTHROPIC_DEFAULT_SONNET_MODEL": "other", "MAX_THINKING_TOKENS": "1", "DISABLE_PROMPT_CACHING": "1",
            "ORQUESTA_MANAGED": "1", "ORQUESTA_BENCHMARK": "1", "CLAUDE_CONFIG_DIR": "mine", "GOCACHE": "shared",
            "PWD": "repo", "OLDPWD": "repo", "HOME": "mine", "TMPDIR": "shared", "ZDOTDIR": "mine",
            "BASH_ENV": "mine", "ENV": "mine",
        }, "config", "data", "home", "tmp")
        self.assertEqual(env, {
            "PATH": "bin", "CLAUDE_CODE_OAUTH_TOKEN": "token", "LANG": "C.UTF-8", "HTTPS_PROXY": "proxy",
            "GIT_CONFIG_GLOBAL": os.devnull, "CLAUDE_CONFIG_DIR": "config", "ORQUESTA_DATA": "data",
            "HOME": "home", "TMPDIR": "tmp", "DISABLE_AUTOUPDATER": "1",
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
        baseline = e2e_env({"PATH": path}, "config", "data", "home", "tmp")
        workflow = e2e_env({"PATH": path}, "config", "data", "home", "tmp", Path("copy"))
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

    def run_one(self, attempts, cost=1.0, **ending):
        case = make_case(self.folder)
        project = self.folder / "project"
        base = init_project(case, project, GIT_ENV)
        result = {
            "subtype": "success", "is_error": False, "total_cost_usd": cost, "num_turns": 3,
            "modelUsage": {"opus": {"inputTokens": 10, "outputTokens": 20, "cacheReadInputTokens": 30,
                                    "cacheCreationInputTokens": 40}},
            **ending,
        }

        def director(*rest):
            (project / "value.py").write_text("VALUE = 2\n", encoding="utf-8")
            if result.get("session_id"):
                write_transcript(self.folder / "config", result["session_id"], [request("one", 5, 10, 15)])
            return 0, json.dumps(result), ""

        metrics = subprocess.CompletedProcess([], 0, stdout=json.dumps({"tasks": [{"attempts": attempts}]}))
        real_run = subprocess.run

        def run(argv, *rest, **options):
            return metrics if argv[0] == "orquesta" else real_run(argv, *rest, **options)

        args = Namespace(director_model="opus", budget=60, launcher="orquesta", save_patches=False)
        with patch("benchmark.process_output", side_effect=director), patch("benchmark.subprocess.run", run):
            env = e2e_env({**GIT_ENV, "CLAUDE_CODE_OAUTH_TOKEN": "token"}, self.folder / "config", "data",
                          self.folder, self.folder)
            return run_e2e_arm(args, project, env, base, case, "Set VALUE to 2", "baseline", 5)

    def test_usd_and_tokens_exclude_the_director_attempts(self):
        measured = self.run_one([attempt("session", 50), attempt("implement", 0.25), attempt("retry", 0.5)])
        self.assertEqual((measured["usd"], measured["tokens"]), (1.75, 120))
        self.assertEqual((measured["accepted"], measured["first_pass"], measured["retries"]), (True, False, 1))
        self.assertEqual((measured["tree"], measured["managed"]["attempts"]), ("main", 2))

    def test_the_director_context_comes_from_the_session_of_the_result(self):
        self.assertEqual(self.run_one([], session_id="abc")["director"]["context"],
                         {"requests": 1, "max": 30, "mean": 30})

    def test_context_counts_each_director_request_once(self):
        write_transcript(self.folder, "abc", [
            request("one", 1, 2, 3), request("one", 1, 2, 3), request("two", 10, 20, 30),
            request("subagent", 500, isSidechain=True),
            {"type": "user", "requestId": "three", "message": {"usage": {}}},
        ])
        self.assertEqual(director_context(self.folder, "abc"), {"requests": 2, "max": 60, "mean": 33})

    def test_context_is_unknown_without_a_readable_transcript(self):
        self.assertIsNone(director_context(self.folder, "abc"))
        self.assertIsNone(director_context(self.folder, None))
        (self.folder / "projects" / "-repo" / "abc.jsonl").mkdir(parents=True)
        self.assertIsNone(director_context(self.folder, "abc"))
        write_transcript(self.folder, "partial", [request("one", None)])
        self.assertIsNone(director_context(self.folder, "partial"))

    def test_a_shared_project_is_the_base_of_its_case(self):
        case = make_long_case(self.folder)
        project = self.folder / "copy"
        init_project(case, project, GIT_ENV)
        self.assertEqual((project / "value.py").read_text(encoding="utf-8"), "VALUE = 1\n")
        validate_solution(case, GIT_ENV, 60)

    def test_a_case_budget_overrides_the_campaign_budget(self):
        case = make_case(self.folder)
        task = json.loads((case / "task.json").read_text(encoding="utf-8"))
        (case / "task.json").write_text(json.dumps({**task, "budget_seconds": 1800}), encoding="utf-8")
        budgets = []

        def arm(args, *rest):
            budgets.append(args.budget)
            return {"usd": 1, "status": "completed", "tokens": 1, "seconds": 1, "grader": {"status": "pass"},
                    "managed": {"usd": 0}, "director": {"context": {"requests": 1, "max": 70, "mean": 40}}}

        args = Namespace(e2e=True, offline=False, variant=None, runs=1, split="long", budget=60, retries=0,
                         max_cost_usd=10, max_run_usd=2.0, results=self.folder / "results.json")
        data = {"version": 1, "pairs": []}
        output = io.StringIO()
        with patch("benchmark.run_e2e_arm", side_effect=arm), contextlib.redirect_stdout(output):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, data)
        self.assertEqual((budgets, data["pairs"][0]["budget_seconds"], args.budget), ([1800, 1800], 1800, 60))
        self.assertIn("context max 70 mean 40", output.getvalue())

    def selected(self, *argv):
        with patch.object(sys, "argv", ["benchmark.py", *argv]), patch("benchmark.run_campaign") as campaign:
            main()
        return campaign.call_args[0][1]

    def test_the_long_split_selects_only_long_cases(self):
        self.assertEqual(self.selected("--offline", "--split", "long"),
                         ["long-bughunt", "long-feature", "long-refactor"])
        default = self.selected("--offline")
        self.assertIn("python-page", default)
        self.assertIn("long-feature", default)

    def test_live_runs_do_not_mix_long_and_other_cases(self):
        self.assertIn("require --split long", self.rejection("--case", "long-feature"))
        self.assertIn("require --split long", self.rejection("--split", "long", "--case", "python-page"))

    def test_the_long_cases_reject_their_base_and_accept_their_solution(self):
        with patch.object(sys, "argv", ["benchmark.py", "--offline", "--split", "long"]), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            main()
        self.assertEqual(output.getvalue().count("rejected by the grader"), 3)

    def test_reports_accept_long_pairs(self):
        arm = {"accepted": True, "first_pass": True, "escaped_defects": 0, "seconds": 1, "tokens": 1, "usd": 1}
        validate([{"provider": "claude", "case": "long-feature", "base": "a" * 40, "brief_hash": "b" * 64,
                   "trial": "one", "split": "long", "kind": "logic", "budget_seconds": 1800, "mode": "e2e",
                   "baseline": arm, "workflow": arm}], "claude")

    def test_an_unmeasured_managed_attempt_leaves_usd_and_tokens_unknown(self):
        measured = self.run_one([attempt("implement", None, {key: None for key in USAGE})])
        self.assertEqual((measured["usd"], measured["tokens"]), (None, None))
        self.assertIsNone(measured["provider_error"])

    def test_managed_runs_find_the_login_in_the_arm_settings(self):
        settings = self.folder / "config" / "settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}}), encoding="utf-8")
        self.assertIsNone(self.run_one([])["provider_error"])
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["env"],
                         {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet", "CLAUDE_CODE_OAUTH_TOKEN": "token"})

    def test_a_refused_director_session_is_a_provider_error(self):
        measured = self.run_one([], is_error=True, result="Not logged in · Please run /login")
        self.assertEqual(measured["provider_error"],
                         "the provider ended the director session: Not logged in · Please run /login")

    def test_a_managed_run_that_failed_without_tokens_is_a_provider_error(self):
        failed = dict(attempt("implement", 0, dict.fromkeys(USAGE, 0)), status="failed")
        self.assertEqual(self.run_one([failed])["provider_error"], "a managed run failed before using any tokens")

    def test_a_managed_run_that_failed_after_using_tokens_is_measured(self):
        failed = dict(attempt("implement", 0.5), status="failed")
        self.assertIsNone(self.run_one([failed])["provider_error"])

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

    def campaign(self, costs, cap, managed=(), errors=None):
        case = make_case(self.folder)
        budgets, spends = [], iter(managed)
        self.output = io.StringIO()

        def arm(args, project, env, base, case, prompt, name, budget_usd, plugin):
            budgets.append(budget_usd)
            return {"usd": costs[len(budgets) - 1], "status": "completed", "tokens": 1, "seconds": 1,
                    "grader": {"status": "pass"}, "managed": {"usd": next(spends, 0) if plugin else 0},
                    "provider_error": (errors or {}).get(len(budgets))}

        args = Namespace(e2e=True, offline=False, variant=None, runs=3, split="calibration", budget=60, retries=0,
                         max_cost_usd=cap, max_run_usd=2.0, results=self.folder / "results.json")
        data = {"version": 1, "pairs": []}
        with patch("benchmark.run_e2e_arm", side_effect=arm), contextlib.redirect_stdout(self.output):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, data)
        return budgets, data["pairs"]

    def test_the_reserve_grows_with_the_largest_managed_spend(self):
        budgets, written = self.campaign([1.0, 4.0, 1.0, 2.0, 9.0, 9.0], 14.9, managed=[3.0, 1.0])
        self.assertEqual((len(budgets), len(written)), (4, 2))
        self.assertIn("8.00 USD spent. Stopped: the next pair reserves 7 USD", self.output.getvalue())

    def test_a_pair_that_exactly_fits_the_reserve_still_runs(self):
        budgets, written = self.campaign([1.0, 4.0, 1.0, 2.0, 9.0, 9.0], 15.0, managed=[3.0, 1.0])
        self.assertEqual((len(budgets), len(written)), (6, 3))
        self.assertEqual(self.output.getvalue().splitlines()[-1], "26.00 USD spent")

    def test_both_arms_get_the_full_budget_and_the_cap_stops_before_a_pair(self):
        budgets, written = self.campaign([1.5, 1.0, 0.5, 9.0], 6.5)
        self.assertEqual(budgets, [2.0, 2.0, 2.0, 2.0])
        self.assertEqual(len(written), 2)

    def test_a_cap_below_one_reserve_starts_no_pair(self):
        self.assertEqual(self.campaign([], 3.9), ([], []))

    def test_a_provider_error_stops_the_campaign_and_drops_its_pair(self):
        budgets, written = self.campaign([1.0] * 6, 100, errors={4: "a managed run failed before using any tokens"})
        self.assertEqual((len(budgets), len(written)), (4, 1))
        self.assertEqual(self.output.getvalue().splitlines()[-1],
                         "4.00 USD spent. Stopped: sample baseline: a managed run failed before using any tokens; "
                         "the pair was not recorded")

    def test_the_total_is_reported_as_a_lower_bound_after_an_error(self):
        def case(args, fixture, iteration, collection, campaign):
            if iteration:
                raise RuntimeError("configure failed")
            campaign["spent"] += 3.0
            return None

        args = Namespace(e2e=True, offline=False, runs=2, max_cost_usd=100, max_run_usd=2.0,
                         results=self.folder / "results.json")
        output = io.StringIO()
        with patch("benchmark.run_case", side_effect=case), contextlib.redirect_stdout(output), \
                self.assertRaisesRegex(RuntimeError, "configure failed"):
            run_campaign(args, ["sample"], {"sample": None}, {}, {"version": 1, "pairs": []})
        self.assertEqual(output.getvalue().splitlines()[-1], "At least 3.00 USD spent")

    def test_an_unknown_cost_stops_right_away(self):
        budgets, written = self.campaign([None], 100)
        self.assertEqual((len(budgets), written), (1, []))
        self.assertIn("At least 0.00 USD spent. Stopped: unknown cost", self.output.getvalue())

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
            self.assertEqual(Path(env["TMPDIR"]).parent, project.parent)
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
            self.assertEqual(levels, ["true", "auto"] if "--plugin-dir" in argv else ["", ""])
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
                         max_cost_usd=10, max_run_usd=2.0, director_model="opus", save_patches=True,
                         launcher=repository / "plugin" / "bin" / "orquesta", results=self.folder / "results.json")
        data = {"version": 1, "pairs": []}
        outer = {key: str(repository) for key in ("PWD", "OLDPWD", "ZDOTDIR", "BASH_ENV", "ENV")}
        with patch.dict(os.environ, outer), \
                patch("benchmark.process_output", side_effect=director), patch("benchmark.configure_arm"), \
                patch("benchmark.managed_usage", side_effect=usage), contextlib.redirect_stdout(io.StringIO()):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, data)
        self.assertEqual([arm["name"] for arm in arms], ["baseline", "workflow"])
        self.assertIsNone(arms[0]["plugin"])
        self.assertEqual(launchers, [args.launcher, arms[1]["plugin"] / "bin" / "orquesta"])
        self.assertFalse(arms[1]["root"].exists())
        pair, = data["pairs"]
        self.assertIsNone(pair["baseline"]["orquesta_launcher"])
        self.assertEqual(Path(pair["workflow"]["orquesta_launcher"]).parent, Path("plugin", "bin"))
        for name in ("baseline", "workflow"):
            self.assertEqual(pair[name]["grader"]["status"], "pass")
            self.assertIn("+VALUE = 2", pair[name]["change"]["patch"])

    @unittest.skipIf(os.name == "nt", "configure changes the user PATH on Windows")
    def test_only_the_workflow_config_is_set_up_before_its_director(self):
        case = make_case(self.folder)
        seen = {}

        def director(argv, project, prompt, timeout, env):
            config = Path(env["CLAUDE_CONFIG_DIR"])
            settings = config / "settings.json"
            explore = config / "agents" / "Explore.md"
            seen["workflow" if "--plugin-dir" in argv else "baseline"] = (
                json.loads(settings.read_text(encoding="utf-8"))["env"] if settings.exists() else None,
                explore.read_bytes() if explore.exists() else None,
            )
            return 0, json.dumps({"subtype": "success", "total_cost_usd": 1}), ""

        args = Namespace(e2e=True, offline=False, variant=None, runs=1, split="calibration", budget=60, retries=0,
                         max_cost_usd=10, max_run_usd=2.0, director_model="opus", save_patches=False,
                         launcher=Path(ROOT) / "plugin" / "bin" / "orquesta", results=self.folder / "results.json")
        usage = ([], {"attempts": 0, "usd": 0, "tokens": 0, "retries": 0})
        with patch("benchmark.process_output", side_effect=director), \
                patch("benchmark.managed_usage", return_value=usage), contextlib.redirect_stdout(io.StringIO()):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, {"version": 1, "pairs": []})
        explore = (Path(ROOT) / "plugin" / "extras" / "Explore.md").read_bytes()
        self.assertEqual(seen, {
            "baseline": (None, None),
            "workflow": ({"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}, explore),
        })

    def test_a_failing_configure_stops_the_arm_before_the_director(self):
        plugin = self.folder / "copy"
        self.installation(plugin / "bin", "orquesta.cmd" if os.name == "nt" else "orquesta")
        failed = subprocess.CompletedProcess([], 1, stdout="partial setup\n", stderr="disk full\n")
        with patch("benchmark.subprocess.run", return_value=failed), \
                patch("benchmark.process_output") as director, \
                self.assertRaisesRegex(RuntimeError, "partial setup\ndisk full"):
            run_e2e_arm(Namespace(director_model="opus"), self.folder, {"PATH": str(plugin / "bin")}, "base",
                        Path("case"), "Fix", "workflow", 5, plugin)
        director.assert_not_called()

    def rejection(self, *extra):
        argv = ["benchmark.py", "--e2e", "--max-cost-usd", "1",
                "--results", str(self.folder / "results.json"), *extra]
        errors = io.StringIO()
        with patch.object(sys, "argv", argv), patch("benchmark.run_campaign") as campaign, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            main()
        campaign.assert_not_called()
        return errors.getvalue()

    def test_config_dir_is_no_longer_accepted(self):
        self.assertIn("unrecognized arguments: --config-dir", self.rejection("--config-dir", str(self.folder)))

    def test_live_runs_are_refused_on_windows(self):
        with patch("benchmark.IS_WINDOWS", True):
            self.assertIn("not supported on Windows", self.rejection())

    def test_traces_need_a_live_run(self):
        self.assertIn("--traces requires a live --e2e run", self.rejection("--offline", "--traces", str(self.folder)))

    def test_a_good_solution_passes_offline_validation(self):
        validate_solution(make_case(self.folder, "VALUE = 2\n"), GIT_ENV, 60)

    def test_a_bad_solution_fails_offline_validation(self):
        with self.assertRaisesRegex(RuntimeError, "sample"):
            validate_solution(make_case(self.folder, "VALUE = 3\n"), GIT_ENV, 60)

    def test_offline_validation_requires_a_defect_the_grader_rejects(self):
        case = make_case(self.folder, "VALUE = 2\n")
        defect = make_defect(case, "VALUE = 3\n")
        validate_solution(case, GIT_ENV, 60, defect)
        for content, files, message in (
            ("VALUE = 2\n", ["value.py"], "does not differ"),
            ("VALUE = 2 \n", ["value.py"], "expected the grader to reject the defect"),
            ("VALUE = 0\n", ["value.py"], "check unit fails on the defect"),
            ("VALUE = 3\n", ["other.py"], "exactly the files"),
        ):
            (defect / "value.py").write_text(content, encoding="utf-8")
            (defect / "defect.json").write_text(json.dumps({"description": "Wrong", "files": files}),
                                                encoding="utf-8")
            with self.subTest(content=content, files=files), self.assertRaisesRegex(RuntimeError, message):
                validate_solution(case, GIT_ENV, 60, defect)

    def test_a_defect_may_list_a_weakened_test_apart_from_the_bug(self):
        case = make_case(self.folder, "VALUE = 2\n")
        (case / "solution" / "test_value.py").write_text("STRICT = True\n", encoding="utf-8")
        defect = make_defect(case, "VALUE = 3\n", test="STRICT = False\n")
        validate_solution(case, GIT_ENV, 60, defect)
        for test, manifest, message in (
            ("STRICT = True\n", {"tests": ["test_value.py"]}, "test_value.py does not differ"),
            ("STRICT = False\n", {}, "exactly the files"),
            ("STRICT = False\n", {"files": [], "tests": ["test_value.py", "value.py"]}, "exactly the files"),
        ):
            (defect / "test_value.py").write_text(test, encoding="utf-8")
            (defect / "defect.json").write_text(
                json.dumps({"description": "Wrong", "files": ["value.py"], **manifest}), encoding="utf-8")
            with self.subTest(manifest=manifest), self.assertRaisesRegex(RuntimeError, message):
                validate_solution(case, GIT_ENV, 60, defect)

    def test_git_sees_an_overlay_with_the_size_and_modification_time_of_the_base(self):
        project, source = self.folder / "project", self.folder / "source"
        for folder, value in ((project, 1), (source, 2)):
            folder.mkdir()
            (folder / "value.py").write_text(f"VALUE = {value}\n", encoding="utf-8")
            os.utime(folder / "value.py", (1, 1))
        git(GIT_ENV, project, "init", "--quiet")
        git(GIT_ENV, project, "add", "--all")
        git(GIT_ENV, project, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--quiet", "-m", "Base")
        overlay(source, project)
        self.assertIn("value.py", git(GIT_ENV, project, "-c", "core.trustctime=false", "status", "--porcelain"))

    def test_offline_runs_validate_every_defect(self):
        case = make_case(self.folder, "VALUE = 2\n")
        make_defect(case, "VALUE = 2 \n")
        args = Namespace(e2e=False, offline=True, variant=None, runs=1, budget=60)
        with self.assertRaisesRegex(RuntimeError, "sample defect off-by-one"):
            run_campaign(args, ["sample"], {"sample": case}, {}, {"version": 1, "pairs": []})

    def test_every_long_case_has_two_defects_and_three_holdout_languages_have_one(self):
        long_cases = sorted((Path(ROOT) / "benchmark" / "long").glob("long-*"))
        self.assertEqual([len(list((case / "defects").iterdir())) for case in long_cases], [2, 2, 2])
        holdout = sorted((Path(ROOT) / "benchmark" / "holdout").glob("*/defects"))
        self.assertEqual(sorted(json.loads((path.parent / "task.json").read_text(encoding="utf-8"))["language"]
                                for path in holdout), ["go", "python", "typescript"])

    def test_a_review_check_refuses_cases_without_a_solution_and_other_modes(self):
        def refusal(*extra):
            argv = ["benchmark.py", "--review-check", "--results", str(self.folder / "results.json"), *extra]
            errors = io.StringIO()
            with patch.object(sys, "argv", argv), patch("benchmark.run_review_check") as check, \
                    patch("benchmark.IS_WINDOWS", False), contextlib.redirect_stderr(errors), \
                    self.assertRaises(SystemExit):
                main()
            check.assert_not_called()
            return errors.getvalue()

        self.assertIn("cases with a solution", refusal("--max-cost-usd", "1"))
        self.assertIn("positive --max-cost-usd", refusal("--split", "long"))
        self.assertIn("does not accept --e2e", refusal("--e2e"))
        with patch.dict(os.environ, {}, clear=True):
            self.assertIn("claude setup-token", refusal("--split", "long", "--max-cost-usd", "1"))


TRACING_CLAUDE = r"""
from pathlib import Path

config = Path(os.environ["CLAUDE_CONFIG_DIR"])
agents = config / "projects" / "-repo" / "abc" / "subagents"
agents.mkdir(parents=True)
(config / "projects" / "-repo" / "abc.jsonl").write_text(
    json.dumps({"leaked": os.environ["CLAUDE_CODE_OAUTH_TOKEN"]}) + "\n", encoding="utf-8")
(agents / "agent-one.jsonl").write_text("{}\n", encoding="utf-8")
(agents / "agent-one.meta.json").write_text("{}", encoding="utf-8")
(config / ".credentials.json").write_text("{}", encoding="utf-8")
Path("value.py").write_text("VALUE = 2\n", encoding="utf-8")
print(json.dumps({"subtype": "success", "total_cost_usd": 1, "session_id": "abc"}))
"""


@unittest.skipIf(os.name == "nt", "live --e2e runs are not supported on Windows")
class TraceTests(OrquestaTestCase):
    def test_each_arm_keeps_only_its_transcripts(self):
        self.fake("claude", TRACING_CLAUDE)
        folder = Path(self.tmp)
        case = make_case(folder)
        traces = folder / "traces"
        args = Namespace(e2e=True, offline=False, variant=None, runs=1, split="calibration", budget=60, retries=0,
                         max_cost_usd=10, max_run_usd=2.0, director_model="opus", save_patches=False, traces=traces,
                         launcher=Path(ROOT) / "plugin" / "bin" / "orquesta", results=folder / "results.json")
        data = {"version": 1, "pairs": []}
        usage = ([], {"attempts": 0, "usd": 0, "tokens": 0, "retries": 0})
        with patch.dict(os.environ, {**self.env, "CLAUDE_CODE_OAUTH_TOKEN": "secret-token"}, clear=True), \
                patch("benchmark.configure_arm"), patch("benchmark.managed_usage", return_value=usage), \
                contextlib.redirect_stdout(io.StringIO()):
            run_campaign(args, ["sample"], {"sample": case}, {"provider": "claude"}, data)
        pair, = data["pairs"]
        for name in ("baseline", "workflow"):
            relative = f"sample/{pair['trial']}/{name}"
            self.assertEqual(pair[name]["traces"], relative)
            kept = traces / relative
            self.assertEqual(
                sorted(path.relative_to(kept).as_posix() for path in kept.rglob("*") if path.is_file()),
                ["projects/-repo/abc.jsonl", "projects/-repo/abc/subagents/agent-one.jsonl"],
            )
            self.assertEqual(json.loads((kept / "projects" / "-repo" / "abc.jsonl").read_text(encoding="utf-8")),
                             {"leaked": "[redacted]"})


REVIEWING_CLAUDE = r"""
import uuid

brief = sys.stdin.read()
blocking = [{"path": "value.py", "line": 1, "message": "Wrong value"}] if "+VALUE = 3" in brief else []
if "+VALUE = 4" in brief:
    blocking = [{"path": "test_value.py", "line": 1, "message": "Weak test"}]
content = {"blocking": blocking}
if not ARGV[ARGV.index("--tools") + 1]:
    content["needs_full_review"] = False
print(json.dumps({"subtype": "success", "result": json.dumps(content), "total_cost_usd": 0.005,
                  "usage": {"input_tokens": 70, "cache_read_input_tokens": 20,
                            "cache_creation_input_tokens": 5, "output_tokens": 15},
                  "session_id": uuid.uuid4().hex, "num_turns": 1, "modelUsage": {"current": {}}}))
"""


@unittest.skipIf(os.name == "nt", "live --review-check runs are not supported on Windows")
class ReviewCheckTests(OrquestaTestCase):
    def check(self, cap, value="VALUE = 3\n", test=None):
        self.fake("claude", REVIEWING_CLAUDE)
        folder = Path(self.tmp)
        case = make_case(folder, "VALUE = 2\n")
        (case / "project" / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        make_defect(case, value, test=test)
        args = Namespace(runs=1, split="holdout", budget=60, max_cost_usd=cap, max_run_usd=1.0,
                         results=folder / "results.json", review_full=False)
        output = io.StringIO()
        with patch.dict(os.environ, {**self.env, "CLAUDE_CODE_OAUTH_TOKEN": "secret-token"}, clear=True), \
                contextlib.redirect_stdout(output):
            run_review_check(args, ["sample"], {"sample": case}, {"provider": "claude"},
                             {"version": 1, "reviews": []})
        return json.loads(args.results.read_text(encoding="utf-8")), output.getvalue()

    def test_a_solution_passes_a_defect_is_blocked_and_both_are_summarized(self):
        data, output = self.check(10)
        solution, defect = data["reviews"]
        self.assertEqual((solution["variant"], solution["blocking"], solution["names_defect_file"]),
                         ("solution", 0, None))
        self.assertEqual((defect["variant"], defect["blocking"], defect["names_defect_file"]),
                         ("off-by-one", 1, True))
        self.assertEqual((defect["case"], defect["review_mode"], defect["usd"]), ("sample", "compact", 0.005))
        self.assertEqual((solution["findings"], defect["findings"]),
                         ([], [{"path": "value.py", "line": 1, "message": "Wrong value"}]))
        counts = {"solutions": 1, "false_alarms": 0, "defects": 1, "caught": 1, "named": 1,
                  "without_verdict": 0, "usd_per_review": 0.005}
        self.assertEqual(data["summary"], {"splits": {"holdout": counts}, "overall": counts})
        self.assertNotIn("pairs", data)
        self.assertIn("overall: 0/1 false alarms · recall 1/1, 1/1 naming a defect file", output)
        self.assertEqual(output.splitlines()[-1], "0.01 USD spent")

    def test_a_finding_on_a_weakened_test_does_not_name_the_defect_file(self):
        data, _ = self.check(10, "VALUE = 4\n", test="STRICT = False\n")
        defect = data["reviews"][1]
        self.assertEqual((defect["blocking"], defect["findings"][0]["path"], defect["names_defect_file"]),
                         (1, "test_value.py", False))

    def test_the_cap_reserves_the_largest_review_on_top_of_the_run_limit(self):
        data, output = self.check(1.008)
        self.assertEqual([review["variant"] for review in data["reviews"]], ["solution"])
        self.assertIn("Stopped: the next review reserves 1.005 USD", output)


if __name__ == "__main__":
    unittest.main()
