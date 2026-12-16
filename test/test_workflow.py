import datetime
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from support import OrquestaTestCase, ROOT, remove_tree, write_file

import orquesta_ledger as ledger
import orquesta_route as router
from orquesta_benchmark import compare
from orquesta_cuenta import trial_arm
from orquesta_policy import WorkflowError


# Both fakes preserve the fixture's LF endings for Git's whitespace check.
FAKE_CLAUDE = r"""
from pathlib import Path
import uuid

brief = sys.stdin.read()
prompt_option = next(arg for arg in ARGV if arg.startswith(("--system-prompt", "--append-system-prompt")))
role = ARGV[ARGV.index(prompt_option) + 1]
if prompt_option.endswith("-file"):
    role = Path(role).read_text(encoding="utf-8")
usage = {"input_tokens": 70, "cache_read_input_tokens": 20,
         "cache_creation_input_tokens": 5, "output_tokens": 15}
model = ARGV[ARGV.index("--model") + 1] if "--model" in ARGV else "current"
if os.environ.get("ORQUESTA_TEST_RETIRED") == model:
    print(json.dumps({"subtype": "success", "is_error": True,
                      "result": "not_found_error: model is unavailable", "usage": usage}))
    sys.exit(1)
if os.environ.get("ORQUESTA_TEST_BRIEFS"):
    if "Independently review" in role:
        label = "review-compact" if prompt_option.startswith("--system-prompt") else "review"
    elif "Implement" in role:
        label = "retry" if "Fix the current diff" in brief else "implement"
    else:
        label = "other"
    Path(os.environ["ORQUESTA_TEST_BRIEFS"], label + ".txt").write_text(brief, encoding="utf-8")
if os.environ.get("ORQUESTA_TEST_LEASE") and "Independently review" in role:
    import sqlite3
    import time
    with sqlite3.connect(Path(os.environ["ORQUESTA_DATA"]) / "workflows.sqlite3") as db:
        remaining = max(row[0] for row in db.execute("SELECT expires FROM leases")) - time.time()
    Path(os.environ["ORQUESTA_TEST_LEASE"]).write_text(str(remaining), encoding="utf-8")
if os.environ.get("ORQUESTA_TEST_HOOKS") and "Implement" in role:
    import sqlite3
    import subprocess
    spec = json.loads(os.environ["ORQUESTA_TEST_HOOKS"])
    env = {key: value for key, value in os.environ.items() if key != "ORQUESTA_MANAGED"}
    for event in spec["events"]:
        subprocess.run(spec["command"] + [event], input=spec["payload"], env=env, check=True,
                       capture_output=True, text=True)
    with sqlite3.connect(Path(os.environ["ORQUESTA_DATA"]) / "workflows.sqlite3") as db:
        rows = db.execute("SELECT id, status, ended, session FROM tasks").fetchall()
    Path(spec["snapshot"]).write_text(json.dumps(rows), encoding="utf-8")
    if spec["later"]:
        with open(spec["transcript"], "a", encoding="utf-8") as stream:
            stream.write(spec["later"] + "\n")
if "Independently review" in role:
    if os.environ.get("ORQUESTA_TEST_REVIEW_BLOCK"):
        result = json.dumps({"blocking": [{"path": "code.py", "line": 1, "message": "Confirmed issue"}]})
    else:
        result = json.dumps({"blocking": []})
    tools = ARGV[ARGV.index("--tools") + 1]
    assert "Edit" not in tools
    if not tools:
        assert "Fingerprint:" in brief and "Checks:" in brief
        content = json.loads(result)
        content["needs_full_review"] = bool(os.environ.get("ORQUESTA_TEST_NEEDS_CONTEXT"))
        result = json.dumps(content)
elif "Implement" in role:
    if os.environ.get("ORQUESTA_TEST_FOCUS"):
        assert "Start with these files" in brief and '"code.py"' in brief
        assert "Orquesta will run the listed project checks" in brief
    fail_first = os.environ.get("ORQUESTA_TEST_FAIL_FIRST") and "Fix the current diff" not in brief
    if os.environ.get("ORQUESTA_TEST_EDIT"):
        patch = os.environ["ORQUESTA_TEST_BROKEN" if fail_first else "ORQUESTA_TEST_FIXED"]
        Path(os.environ["ORQUESTA_TEST_EDIT"]).write_bytes(Path(patch).read_bytes())
    else:
        Path("code.py").write_bytes(b"ANSWER = 41\n" if fail_first else b"ANSWER = 42\n")
    if os.environ.get("ORQUESTA_TEST_NEW_FILE"):
        Path("new.py").write_bytes(b"NEW = True\n")
    result = "Implemented."
else:
    result = "Read-only result."
print(json.dumps({"subtype": "success", "result": result, "usage": usage, "total_cost_usd": 0.005,
                  "session_id": os.environ.get("ORQUESTA_TEST_SESSION") or uuid.uuid4().hex,
                  "num_turns": 1, "modelUsage": {model: {}}}))
"""

FAKE_CODEX = r"""
from pathlib import Path
import uuid

brief = sys.stdin.read()
if "--sandbox" not in ARGV:
    sys.exit(0)
mode = ARGV[ARGV.index("--sandbox") + 1]
if "Independently review" in brief:
    assert mode == "read-only"
    result = json.dumps({"blocking": []})
else:
    assert mode == "workspace-write"
    Path("code.py").write_bytes(b"ANSWER = 42\n")
    result = "Implemented."
print(json.dumps({"type": "thread.started", "thread_id": uuid.uuid4().hex}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": result}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 25,
                                                       "output_tokens": 10}}))
"""


class WorkflowTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.git_repo(os.path.join(self.tmp, "project with spaces"), remote=False))
        self.env["ORQUESTA_PYTHON"] = sys.executable
        self.env["CLAUDE_CONFIG_DIR"] = str(Path(self.home) / ".claude")
        self.env["CODEX_HOME"] = str(Path(self.home) / ".codex")
        self.policy = {"version": 1, "review_threshold": {"files": 0, "lines": 0}, "checks": [{
            "id": "unit", "paths": ["**"], "command": ["python", "-c", "import code; assert code.ANSWER == 42"],
        }]}
        write_file(self.root / ".gitignore", "__pycache__/\n")
        write_file(self.root / "code.py", "ANSWER = 0\n")
        self.commit_policy()
        self.start = self.git("rev-parse", "HEAD", cwd=self.root)
        self.git("config", "orquesta.route", "true", cwd=self.root)
        self.fake("claude", FAKE_CLAUDE)
        self.fake("codex", FAKE_CODEX)

    def commit_policy(self):
        write_file(self.root / ".orquesta.json", json.dumps(self.policy) + "\n")
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "policy", cwd=self.root)

    def call(self, *args, status=0, gate=False, **kwargs):
        if args[:2] == ("track", "stop") and not gate and kwargs.get("input"):
            kwargs["input"] = json.dumps({**json.loads(kwargs["input"]), "stop_hook_active": True})
        result = self.run_orquesta(*args, cwd=self.root, **kwargs)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result

    def payload(self, *args, **kwargs):
        return json.loads(self.call(*args, **kwargs).stdout)

    def use_codex(self):
        package = Path(self.tmp) / "marketplace"
        subprocess.run([sys.executable, str(Path(ROOT) / "scripts" / "build_codex.py"), "--output", str(package)],
                       check=True, capture_output=True)
        self.plugin_root = str(package / "orquesta-codex")
        models = ("gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna")
        write_file(Path(self.env["CODEX_HOME"]) / "models_cache.json", json.dumps({
            "models": [{"slug": model, "visibility": "list"} for model in models],
        }))

    def claude_quota(self, used, age=0):
        now = time.time()
        write_file(Path(self.env["CLAUDE_CONFIG_DIR"]) / "orquesta-cuota.json", json.dumps({
            "five_hour": {"used_percentage": used, "resets_at": now + 3600},
            "seven_day": {"used_percentage": used, "resets_at": now + 86400},
            "actualizado": now - age,
        }))

    def test_standalone_packages_execute_and_use_only_their_own_provider(self):
        self.git("config", "orquesta.mode", "mixed", cwd=self.root)
        self.git("config", "orquesta.modo", "mixto", cwd=self.root)
        result = self.payload("run", "--json", "--brief", "-", input="Set the answer to 42")
        self.assertEqual(result["status"], "accepted")
        self.assertEqual([c["id"] for c in result["verification"]["checks"]],
                         ["git-diff", "unit", "independent-review"])
        self.assertEqual(len(self.fake_calls("claude")), 2)
        self.assertFalse(self.fake_calls("codex"))
        report = self.payload("metrics", "report", "--json")
        self.assertEqual(report["workflow"]["tokens_per_accepted"], 220)
        self.assertEqual(report["workflow"]["api_usd"], 0.010)
        self.assertIsNone(report["workflow"]["billed_usd"])
        self.assertEqual(self.call("codex", status=64).stdout, "")
        self.use_codex()
        self.assertFalse((Path(self.plugin_root) / "lib" / "orquesta_cuenta.py").exists())
        self.assertEqual(self.payload("metrics", "report", "--json")["tasks"], [])
        write_file(self.root / "code.py", "ANSWER = 0\n")
        result = self.payload("run", "--json", "--brief", "-", input="Set the answer to 42")
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(len(self.fake_calls("claude")), 2)
        self.assertEqual(len(self.fake_calls("codex")), 2)
        self.assertEqual(self.payload("metrics", "report", "--json")["workflow"]["tokens_per_accepted"], 220)

    def test_codex_rebuild_removes_manifest_that_shadows_native_hooks(self):
        previous = Path(self.tmp) / "marketplace" / "orquesta-codex" / "plugin.json"
        write_file(previous, '{"name":"orquesta-codex"}')
        self.use_codex()
        package = Path(self.plugin_root)
        self.assertFalse(previous.exists())
        self.assertTrue((package / ".codex-plugin" / "plugin.json").is_file())
        hooks = json.loads((package / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(set(hooks["hooks"]), {"SessionStart", "UserPromptSubmit", "Stop", "Interrupt", "SessionEnd"})

    def test_codex_package_lists_and_bundles_tasks_clean_and_wait_ci(self):
        self.use_codex()
        help_text = self.call("--help").stdout
        for name in ("tasks", "clean", "wait-ci"):
            self.assertRegex(help_text, r"(?m)^  %s\s" % name)
            self.assertTrue((Path(self.plugin_root) / "lib" / ("cmd_%s.py" % name.replace("-", "_"))).is_file())
        self.assertEqual(self.call("tasks", "--json").stdout.strip(), "[]")

    def test_review_receipt_survives_commit_and_rejects_changed_content_and_policy_downgrade(self):
        write_file(self.root / "code.py", "ANSWER = 42\n")
        write_file(self.root / "new.py", "ADDED = 1\n")
        output = Path(self.tmp) / "receipt.json"
        receipt = self.payload("review", "--brief", "-", "--output", str(output), "--json", input="Fix the answer")
        self.assertFalse(receipt["blocking"])
        local = self.payload("verify", "--json", "--base", self.start)
        self.assertEqual(local["status"], "pass")
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "answer", cwd=self.root)
        result = self.payload("verify", "--ci", "--base", self.start, "--review-receipt", str(output), "--json")
        self.assertEqual(result["fingerprint"], local["fingerprint"])
        write_file(self.root / "new.py", "ADDED = 2\n")
        write_file(self.root / ".orquesta.json", '{"version":1,"checks":[]}')
        report = self.payload("verify", "--base", self.start, "--json", status=1)
        self.assertEqual(report["risk"], "critical")
        self.assertEqual({item["id"]: item["status"] for item in report["checks"]}["unit"], "pass")
        self.assertEqual(report["checks"][-1]["status"], "pending")
        self.assertIn("clean committed checkout", self.call("verify", "--ci", "--base", self.start, status=1).stderr)

    def routed_task(self):
        with self.patched_environ():
            import orquesta_workflow
            root = self.root.resolve()
            task = ledger.start_task("claude", orquesta_workflow.identity(root), root, "unclassified")
        self.call("route", "--task", task, "--json")
        write_file(self.root / "code.py", "ANSWER = 42\n")
        return task

    def test_review_and_verify_accept_another_base_with_the_routed_tree(self):
        task = self.routed_task()
        self.git("commit", "--allow-empty", "-qm", "same tree", cwd=self.root)
        other = self.git("rev-parse", "HEAD", cwd=self.root)
        receipt = self.payload("review", "--task", task, "--base", other, "--brief", "-", "--json", input="Fix it")
        self.assertEqual((receipt["blocking"], receipt["base"]), ([], self.start))
        report = self.payload("verify", "--task", task, "--base", other, "--json")
        self.assertEqual(report["status"], "pass")

    def test_review_and_verify_refuse_a_base_with_another_tree_before_any_work(self):
        task = self.routed_task()
        write_file(self.root / "other.txt", "other\n")
        self.git("add", "other.txt", cwd=self.root)
        self.git("commit", "-qm", "another tree", cwd=self.root)
        other = self.git("rev-parse", "HEAD", cwd=self.root)
        for command in (("review", "--brief", "-"), ("verify",)):
            with self.subTest(command=command[0]):
                result = self.call(*command, "--task", task, "--base", "HEAD", input="Fix it", status=1)
                for expected in (other, self.start, "--base HEAD", "omit --base"):
                    self.assertIn(expected, result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertFalse(self.fake_calls("claude"))

    def test_failed_or_missing_checks_and_blocking_review_stop_acceptance(self):
        result = self.payload("run", "--json", "--brief", "-", input="Fix it",
                              env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)
        self.assertEqual((result["status"], result["verification"]["checks"][-1]["findings"]), ("unverified", 1))
        self.policy["checks"][0]["command"] = ["not-a-real-executable"]
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 43\n")
        report = self.payload("verify", "--json", status=1)
        self.assertEqual({entry["id"]: entry["status"] for entry in report["checks"]}["unit"], "pending")

    def guard_checkout(self, level="block"):
        self.git("remote", "add", "origin", "file:///unused-orquesta-test", cwd=self.root)
        self.git("config", "orquesta.isolate", level, cwd=self.root)

    def test_run_creates_a_worktree_unless_isolation_is_off(self):
        self.guard_checkout()
        for level in ("block", "ask", "auto", "off"):
            with self.subTest(level=level):
                self.git("config", "orquesta.isolate", level, cwd=self.root)
                result = self.payload("run", "--brief", "-", "--json", input="Fix it")
                self.assertEqual(result["status"], "accepted")
                if level == "off":
                    self.assertNotIn("worktree", result)
                    self.assertEqual((self.root / "code.py").read_text(), "ANSWER = 42\n")
                    continue
                worktree = Path(result["worktree"])
                suffix = worktree.name[len("orquesta-"):]
                self.assertEqual(worktree.parent, (self.root / ".claude" / "worktrees").resolve())
                self.assertEqual(len(suffix), 8)
                self.assertEqual(self.git("branch", "--show-current", cwd=worktree), f"orquesta/{suffix}")
                self.assertEqual((worktree / "code.py").read_text(), "ANSWER = 42\n")
                self.assertEqual((self.root / "code.py").read_text(), "ANSWER = 0\n")
                self.assertEqual(self.git("status", "--porcelain", cwd=self.root), "")
        exclude = (self.root / ".git" / "info" / "exclude").read_text()
        self.assertEqual(exclude.splitlines().count("/.claude/worktrees/"), 1)

    def test_route_reports_the_isolation_decision(self):
        self.assertNotIn("isolation", self.payload("route", "--json"))
        self.guard_checkout()
        for level in ("block", "ask"):
            with self.subTest(level=level):
                self.git("config", "orquesta.isolate", level, cwd=self.root)
                self.assertEqual(self.payload("route", "--json")["isolation"],
                                 {"decision": "worktree", "reason": None})
                self.assertIn("Isolation: worktree", self.call("route").stdout.splitlines())
        self.git("config", "orquesta.isolate", "off", cwd=self.root)
        self.assertNotIn("isolation", self.payload("route", "--json"))
        self.assertNotIn("Isolation", self.call("route", "--explain").stdout)
        self.git("config", "orquesta.isolate", "auto", cwd=self.root)
        with self.patched_environ():
            import orquesta_workflow
            root = self.root.resolve()
            repo = orquesta_workflow.identity(root)
            other = ledger.start_task("claude", repo, root, "unclassified", session="other")
            mine = ledger.start_task("claude", repo, root, "unclassified", session="mine")
            self.assertIsNone(ledger.isolation_reason("claude", "other", repo, root, claim=True))
        reason = "another session is editing this main checkout"
        for args, env in ((("--task", mine), {}), ((), {"CLAUDE_CODE_SESSION_ID": "mine"})):
            with self.subTest(args=args):
                decision = self.payload("route", "--json", *args, env_extra=env)
                self.assertEqual(decision["isolation"], {"decision": "worktree", "reason": reason})
                for flags in ((), ("--explain",)):
                    lines = self.call("route", *flags, *args, env_extra=env).stdout.splitlines()
                    self.assertIn(f"Isolation: worktree ({reason})", lines)
        with self.patched_environ():
            ledger.finish_task(other, "claude", "abandoned")
            with ledger.connect() as db, db:
                db.execute("UPDATE tasks SET ended=ended-3600 WHERE id=?", (other,))
        self.assertEqual(self.payload("route", "--json", "--task", mine)["isolation"],
                         {"decision": "in-place", "reason": None})
        for flags in ((), ("--explain",)):
            self.assertIn("Isolation: in place", self.call("route", *flags, "--task", mine).stdout.splitlines())
        with self.patched_environ(), ledger.connect() as db:
            self.assertEqual([row["session"] for row in db.execute("SELECT session FROM checkout_claims")], ["other"])
        critical = self.payload("route", "--json", "--kind", "critical", "--task", mine)
        self.assertEqual(critical["isolation"], {"decision": "worktree", "reason": "the current task is critical"})

    def test_run_reuses_the_worktree_of_its_task(self):
        self.guard_checkout()
        with self.patched_environ():
            import orquesta_workflow
            repo = orquesta_workflow.identity(self.root.resolve())
            task = ledger.start_task("claude", repo, self.root.resolve(), "unclassified")
        first = self.payload("run", "--task", task, "--brief", "-", "--json", input="Fix it")
        second = self.call("run", "--task", task, "--brief", "-", input="Fix it").stdout
        self.assertEqual(Path(first["worktree"]).name, f"orquesta-{task[:8]}")
        self.assertIn(f"Worktree: {first['worktree']}\n", second.replace("\r\n", "\n"))

    def test_run_refuses_to_leave_tracked_changes_behind(self):
        self.guard_checkout()
        write_file(self.root / "code.py", "ANSWER = 1\n")
        result = self.run_orquesta("run", "--brief", "-", input="Fix it", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("linked Git worktree", result.stderr)
        self.assertFalse((self.root / ".claude" / "worktrees").exists())
        self.assertFalse(self.fake_calls("claude"))

    def test_run_refuses_an_untracked_policy_before_creating_a_worktree(self):
        self.guard_checkout()
        self.git("rm", "-q", "--cached", ".orquesta.json", cwd=self.root)
        self.git("commit", "-qm", "untrack policy", cwd=self.root)
        result = self.call("run", "--brief", "-", input="Fix it", status=1)
        self.assertIn("Commit .orquesta.json before orquesta run creates the task worktree, or keep it out of "
                      "the repository with orquesta prepare --local", result.stderr)
        self.assertFalse((self.root / ".claude" / "worktrees").exists())
        self.assertFalse(self.fake_calls("claude"))

    def test_run_names_the_worktree_when_its_policy_is_invalid(self):
        self.guard_checkout()
        write_file(self.root / ".orquesta.json", "{not json")
        self.git("commit", "-qam", "break policy", cwd=self.root)
        result = self.call("run", "--brief", "-", input="Fix it", status=1)
        worktree, = (self.root / ".claude" / "worktrees").iterdir()
        self.assertIn("Invalid .orquesta.json", result.stderr)
        self.assertIn(f"(worktree: {worktree.resolve()})", result.stderr)
        self.assertFalse(self.fake_calls("claude"))

    def test_query_runs_in_the_guarded_checkout(self):
        self.guard_checkout()
        result = self.payload("run", "--kind", "query", "--brief", "-", "--json", input="What is the answer?")
        self.assertEqual(result["status"], "answered")
        self.assertNotIn("worktree", result)
        self.assertFalse((self.root / ".claude" / "worktrees").exists())

    def test_implementer_is_told_that_orquesta_runs_the_checks(self):
        self.payload("run", "--brief", "-", "--json", input="Fix it")
        implement = next(call["argv"] for call in self.fake_calls("claude")
                         if call["argv"][call["argv"].index("--permission-mode") + 1] == "acceptEdits")
        option = next(arg for arg in implement if arg.startswith("--append-system-prompt"))
        if option.endswith("-file"):
            self.skipTest("cmd.exe launchers receive the instructions in a temporary file")
        instructions = implement[implement.index(option) + 1]
        self.assertIn("You cannot run commands.", instructions)
        self.assertIn("Orquesta runs the project's checks", instructions)

    def test_capacity_counts_the_windows_the_account_reports(self):
        def windows(*pairs):
            return [{"window": name, "used": used} for name, used in pairs]
        cases = (
            ((), 1),
            ((("7d", 75),), 2),
            ((("7d", 80),), 1),
            ((("5h", 84),), 2),
            ((("5h", 85),), 1),
            ((("5h", 10), ("7d", 79)), 2),
            ((("5h", 96),), 0),
            ((("5h", 10), ("7d", 95)), 0),
        )
        for pairs, expected in cases:
            self.assertEqual(router.capacity(windows(*pairs)), expected, pairs)

    def test_account_reporting_only_the_seven_day_window_gets_two_slots(self):
        now = time.time()
        write_file(Path(self.env["CLAUDE_CONFIG_DIR"]) / "orquesta-cuota.json", json.dumps({
            "seven_day": {"used_percentage": 75, "resets_at": now + 86400},
            "actualizado": now,
        }))
        quota = self.payload("route", "--json")["quota"]
        self.assertEqual(quota["state"], "partial")
        self.assertEqual(quota["free_slots"], 2)

    def test_direct_mode_and_quota_reservations(self):
        self.guard_checkout()
        self.claude_quota(24, age=901)
        self.assertEqual(self.payload("route", "--json")["quota"]["state"], "unknown")
        self.claude_quota(96)
        self.assertEqual(self.payload("route", "--json")["quota"]["free_slots"], 0)
        self.git("config", "orquesta.direct", "true", cwd=self.root)
        result = self.payload("run", "--brief", "-", "--json", input="Fix it", status=1)
        self.assertIn("No capacity", result["error"])
        self.claude_quota(18)
        decision = self.payload("route", "--json", "--profile", "time", "--explore", "a", "--explore", "b")
        self.assertTrue(decision["selected"]["parallel"])
        with self.patched_environ():
            import orquesta_provider
            account = orquesta_provider.account()
            with ledger.reserve(account, 2, 2, 30):
                self.assertEqual(self.payload("route", "--json")["quota"]["free_slots"], 0)
                with self.assertRaises(WorkflowError):
                    with ledger.reserve(account, 2, 1, 10):
                        self.fail("reserved beyond capacity")
            self.assertEqual(ledger.active_slots(account), 0)
            with ledger.reserve(account, 2, 1, 30):
                with ledger.reserve(account, 2, 2, 30, allow_serial=True) as granted:
                    self.assertEqual(granted, 1)
            with self.assertRaises(KeyboardInterrupt):
                with ledger.reserve(account, 2, 2, 30):
                    raise KeyboardInterrupt
            self.assertEqual(ledger.active_slots(account), 0)

    def test_capacity_error_names_the_holder_of_each_slot(self):
        with self.patched_environ():
            task, _ = self.prompt_task("holder")
            root = ledger.get_task(task, "claude")["root"]
            with ledger.reserve("shared", 1, 1, 60, task=task):
                with self.assertRaises(WorkflowError) as cm:
                    with ledger.reserve("shared", 1, 1, 60):
                        self.fail("reserved beyond capacity")
                message = str(cm.exception)
                self.assertIn("No capacity left", message)
                self.assertIn(task, message)
                self.assertIn(root, message)
                self.assertRegex(message, r"\d\d:\d\d")
                with self.assertRaises(WorkflowError) as cm:
                    with ledger.reserve("shared", 0, 1, 60):
                        self.fail("reserved while paused")
                self.assertIn("quota", str(cm.exception))
                self.assertNotIn(task, str(cm.exception))

    def test_unavailable_role_model_reports_failure_without_substituting_account_default(self):
        env = {"ORQUESTA_TEST_RETIRED": "sonnet"}
        result = self.payload("run", "--json", "--brief", "-", input="Fix it", env_extra=env, status=1)
        self.assertIn("model is unavailable", result["error"])
        call, = self.fake_calls("claude")
        self.assertIn("sonnet", call["argv"])
        self.assertFalse(self.fake_calls("codex"))

    def test_provider_roles_and_the_catalog_choose_the_latest_versions(self):
        routed = self.payload("route", "--json")
        self.assertEqual(routed["director"], {"model": "opus", "effort": "high"})
        self.assertEqual(routed["selected"]["implement"], {"model": "sonnet", "effort": "medium"})
        self.assertEqual(routed["selected"]["review"]["model"], "opus")
        critical = self.payload("route", "--kind", "critical", "--explore", "read code", "--json")
        self.assertEqual(critical["selected"]["implement"], {"model": "sonnet", "effort": "high"})
        self.assertEqual(critical["selected"]["explore"], {"model": "haiku", "effort": "low"})

        self.use_codex()
        models = ("gpt-6.1-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6-luna", "gpt-6.10-sol", "gpt-6-astra")
        write_file(Path(self.env["CODEX_HOME"]) / "models_cache.json", json.dumps({
            "models": [{"slug": model, "visibility": "list"} for model in models],
        }))
        routed = self.payload("route", "--json")
        self.assertEqual(routed["director"], {"model": "gpt-6.2-astra", "effort": "high"})
        self.assertEqual(routed["selected"]["implement"]["model"], "gpt-6.10-sol")
        self.assertEqual(routed["selected"]["review"]["model"], "gpt-6.2-astra")
        for flags, expected in (([], "gpt-6-luna"), (["--visual"], "gpt-6.1-terra")):
            query = self.payload("route", "--kind", "query", "--json", *flags)
            self.assertEqual(query["selected"]["implement"], {"model": expected, "effort": "low"})
        self.call("start", "Plan the change")
        self.assertEqual(self.fake_calls("codex")[-1]["argv"], [
            "--model", "gpt-6.2-astra", "-c", 'model_reasoning_effort="high"', "--", "Plan the change",
        ])
        self.assertIn("unrecognized arguments", self.call("run", "--variant", "compact", status=2).stderr)

    def test_compact_review_binds_check_evidence_to_independent_session(self):
        result = self.payload("run", "--variant", "compact", "--json", input="Fix it")
        report = result["verification"]
        self.assertEqual(report["review"]["mode"], "compact")
        self.assertEqual(report["review"]["fingerprint"], report["fingerprint"])
        self.assertEqual(report["review"]["base"], self.start)
        row, = self.payload("metrics", "report", "--json")["tasks"]
        implement, review = row["attempts"]
        self.assertEqual((review["role"], review["requested_model"], review["observed_model"], review["native_turns"]),
                         ("review-compact", "opus", "opus", 1))
        self.assertNotEqual(review["session"], implement["session"])
        write_file(self.root / "code.py", "ANSWER = 0\n")
        same = self.payload("run", "--variant", "compact", "--json", input="Fix it", status=1,
                            env_extra={"ORQUESTA_TEST_SESSION": "shared"})
        self.assertIn("separate session", same["error"])

    def test_focused_implementation_passes_git_paths_to_the_same_implementer(self):
        result = self.payload("run", "--variant", "focused", "--json", input="Fix code.py",
                              env_extra={"ORQUESTA_TEST_FOCUS": "1"})
        self.assertEqual(result["verification"]["review"]["mode"], "compact")
        self.assertEqual(result["route"]["selected"]["implement"], {"model": "sonnet", "effort": "medium"})

    def test_failed_check_keeps_retry_usage_and_starts_review_only_after_passing(self):
        result = self.payload("run", "--variant", "compact", "--retries", "1", "--json", input="Fix it",
                              env_extra={"ORQUESTA_TEST_FAIL_FIRST": "1"})
        self.assertEqual(result["status"], "accepted")
        row, = self.payload("metrics", "report", "--json")["tasks"]
        self.assertEqual([item["role"] for item in row["attempts"]], ["implement", "retry", "review-compact"])
        self.assertEqual(ledger.total_tokens(row), 330)
        self.assertFalse(row["first_pass"])

    def test_compact_review_escalates_for_missing_context_and_high_risk_and_reviews_new_files(self):
        for flags, env, expected, reason in (
            ([], {"ORQUESTA_TEST_NEEDS_CONTEXT": "1"}, "full-fallback", "additional-context"),
            (["--kind", "critical"], {}, "full", "critical"),
            ([], {"ORQUESTA_TEST_NEW_FILE": "1"}, "compact", None),
        ):
            with self.subTest(flags=flags, env=env):
                result = self.payload("run", "--variant", "compact", "--json", *flags, input="Fix it", env_extra=env)
                self.assertEqual(result["verification"]["review"]["mode"], expected)
                self.assertEqual(result["verification"]["review"].get("reason"), reason)
        row, = (row for row in self.payload("metrics", "report", "--json")["tasks"] if len(row["attempts"]) == 3)
        self.assertEqual([attempt["role"] for attempt in row["attempts"]], ["implement", "review-compact", "review"])

    def review_outcomes(self):
        rows = self.payload("metrics", "report", "--json")["tasks"]
        return [[attempt["review"] for attempt in row["attempts"] if attempt["role"].startswith("review")]
                for row in rows]

    def passing_check(self):
        self.policy["checks"][0]["command"] = ["python", "-c", "pass"]
        self.commit_policy()

    def briefs_folder(self):
        folder = Path(self.tmp) / "briefs"
        folder.mkdir(exist_ok=True)
        return folder

    def test_run_reviews_compactly_by_default_keeping_the_route_and_the_category(self):
        routed = self.payload("route", "--json")["selected"]["signature"]
        result = self.payload("run", "--json", input="Fix it")
        review = result["verification"]["review"]
        self.assertEqual((review["mode"], "reason" in review), ("compact", False))
        self.assertEqual(result["route"]["selected"]["signature"], routed)
        row, = self.payload("metrics", "report", "--json")["tasks"]
        self.assertEqual((row["variant"], row["route"]["selected"]["signature"]), ("workflow", routed))
        self.assertEqual([attempt["review"] for attempt in row["attempts"]], [None, "compact"])

        write_file(self.root / "code.py", "ANSWER = 0\n")
        forced = self.payload("run", "--variant", "full", "--json", input="Fix it")
        review = forced["verification"]["review"]
        self.assertEqual((review["mode"], review["reason"]), ("full", "requested"))
        self.assertEqual(forced["route"]["selected"]["signature"], routed)
        self.assertEqual(self.review_outcomes(), [["compact"], ["full:requested"]])
        self.assertEqual({row["variant"] for row in self.payload("metrics", "report", "--json")["tasks"]}, {"workflow"})

        self.use_codex()
        write_file(self.root / "code.py", "ANSWER = 0\n")
        codex = self.payload("run", "--json", input="Fix it")["verification"]["review"]
        self.assertEqual((codex["mode"], "reason" in codex), ("full", False))
        self.assertEqual(self.review_outcomes(), [["full"]])

    def test_compact_review_sends_nested_guidance_once_and_new_files_as_hunks(self):
        self.passing_check()
        write_file(self.root / "AGENTS.md", "Root agents rules\n")
        write_file(self.root / "CLAUDE.md", "Root claude rules\n")
        write_file(self.root / "web" / "AGENTS.md", "Shared nested rules\n")
        write_file(self.root / "web" / "CLAUDE.md", "Shared nested rules\n")
        write_file(self.root / "web" / "src" / ".claude" / "rules" / "style.md", "Style rules\n")
        write_file(self.root / "web" / "src" / "app.ts", "export const answer = 0;\n")
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "web", cwd=self.root)
        write_file(self.root / "web" / "src" / "app.ts", "export const answer = 42;\n")
        write_file(self.root / "web" / "src" / "added.ts", "export const added = 1;\n")
        briefs = self.briefs_folder()
        receipt = self.payload("review", "--json", "--brief", "-", input="Raise the answer",
                               env_extra={"ORQUESTA_TEST_BRIEFS": str(briefs)})
        self.assertEqual(receipt["mode"], "compact")
        brief = (briefs / "review-compact.txt").read_text(encoding="utf-8")
        self.assertEqual(brief.count("Shared nested rules"), 1)
        self.assertIn("=== AGENTS.md ===\nRoot agents rules", brief)
        self.assertNotIn("Root claude rules", brief)
        self.assertIn("=== web/src/.claude/rules/style.md ===\nStyle rules", brief)
        self.assertIn("--- /dev/null\n+++ b/web/src/added.ts\n", brief)
        self.assertIn("+export const added = 1;", brief)
        self.assertIn("+export const answer = 42;", brief)

    def test_compact_review_skips_guidance_that_resolves_outside_the_repository(self):
        self.passing_check()
        outside = Path(self.tmp) / "outside.md"
        write_file(outside, "Outside secret\n")
        write_file(self.root / "web" / "app.ts", "export const answer = 0;\n")
        write_file(self.root / "web" / "AGENTS.md", "Inside rules\n")
        try:
            os.symlink(outside, self.root / "web" / "CLAUDE.md")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are unavailable")
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "web", cwd=self.root)
        write_file(self.root / "web" / "app.ts", "export const answer = 42;\n")
        briefs = self.briefs_folder()
        receipt = self.payload("review", "--json", "--brief", "-", input="Raise the answer",
                               env_extra={"ORQUESTA_TEST_BRIEFS": str(briefs)})
        self.assertEqual(receipt["mode"], "compact")
        brief = (briefs / "review-compact.txt").read_text(encoding="utf-8")
        self.assertIn("Inside rules", brief)
        self.assertNotIn("Outside secret", brief)

    def test_compact_review_gives_the_reason_when_it_cannot_apply(self):
        self.passing_check()

        def binary_file():
            (self.root / "blob.bin").write_bytes(b"\x00\x01\x02")

        def large_diff():
            write_file(self.root / "code.py", "".join(f"VALUE_{index} = {index}\n" for index in range(2000)))

        def large_guidance():
            write_file(self.root / "AGENTS.md", "g" * 17_000)
            self.git("add", "-A", cwd=self.root)
            self.git("commit", "-qm", "guidance", cwd=self.root)
            write_file(self.root / "code.py", "ANSWER = 42\n")

        outcomes = []
        for setup, reason in ((binary_file, "unsupported-file"), (large_diff, "large-diff"),
                              (large_guidance, "large-guidance")):
            with self.subTest(reason=reason):
                self.git("reset", "-q", "--hard", cwd=self.root)
                self.git("clean", "-fdq", cwd=self.root)
                setup()
                before = len(self.fake_calls("claude"))
                receipt = self.payload("review", "--json", "--brief", "-", input="Raise the answer")
                self.assertEqual((receipt["mode"], receipt["reason"]), ("full", reason))
                new, = self.fake_calls("claude")[before:]
                self.assertFalse(any(arg.startswith("--system-prompt") for arg in new["argv"]))
                outcomes.append([f"full:{reason}"])
        self.assertEqual(self.review_outcomes(), outcomes)

    def test_review_runs_the_checks_once_and_stops_before_the_reviewer_when_one_fails(self):
        executions = self.counting_check()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        receipt = self.payload("review", "--json", "--brief", "-", input="Set the answer")
        self.assertEqual((receipt["mode"], executions()), ("compact", 1))
        self.assertIn("unit cached", self.call("verify").stdout)
        self.assertEqual(executions(), 1)

        calls = len(self.fake_calls("claude"))
        write_file(self.root / "code.py", "ANSWER = 43\n")
        failed = self.call("review", "--brief", "-", input="Set the answer", status=1)
        self.assertIn("Checks failed before review: unit", failed.stderr)
        self.assertEqual((len(self.fake_calls("claude")), executions()), (calls, 2))

    def test_pending_checks_stop_before_any_review_or_receipt(self):
        self.policy["checks"][0]["command"] = ["not-a-real-executable"]
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        failed = self.call("review", "--brief", "-", input="Set the answer", status=1)
        self.assertIn("unit (pending: not-a-real-executable is missing)", failed.stderr)
        blocked = self.payload("metrics", "report", "--json")["blocked_reviews"]
        self.assertEqual(blocked, {"calls": 1, "groups": [
            {"state": "pending", "languages": ["python"], "causes": ["missing-tool"], "calls": 1}]})
        self.assertFalse(self.fake_calls("claude"))
        self.assertFalse((self.root / ".git" / "orquesta" / "review.json").exists())

    def feedback_suite(self, unrelated_fails=False):
        counter = Path(self.tmp) / "full-suite"
        write_file(self.root / "tests" / "test_code.py",
                   "import code, unittest\nclass Answer(unittest.TestCase):\n"
                   "    def test_answer(self): self.assertEqual(code.ANSWER, 42)\n")
        write_file(self.root / "tests" / "test_other.py",
                   "import unittest\nfrom pathlib import Path\nclass Independent(unittest.TestCase):\n"
                   f"    def test_other(self):\n        with Path({str(counter)!r}).open('a') as f: f.write('x')\n"
                   f"        self.assertTrue({not unrelated_fails!r})\n")
        self.policy["checks"][0].update(command=["python", "-m", "unittest", "discover", "-s", "tests"],
                                         fast_feedback="unittest")
        self.commit_policy()
        return counter

    def test_focused_failure_retries_before_full_checks_and_review(self):
        counter = self.feedback_suite()
        result = self.payload("run", "--fast-feedback", "--retries", "1", "--json", input="Set the answer",
                              env_extra={"ORQUESTA_TEST_FAIL_FIRST": "1"})
        self.assertEqual(result["status"], "accepted")
        feedback = result["verification"]["fast_feedback"]
        self.assertEqual([(row["attempt"], row["status"]) for row in feedback], [(1, "fail"), (2, "pass")])
        self.assertEqual(counter.read_text(), "x")
        self.assertEqual(len(self.fake_calls("claude")), 3)

    def test_focused_failure_on_replaced_head_never_launches_a_retry(self):
        self.feedback_suite()
        write_file(self.root / "tests/test_code.py",
                   "import code, subprocess, unittest\nclass Answer(unittest.TestCase):\n"
                   "    def test_answer(self):\n"
                   "        subprocess.run(['git','commit','--allow-empty','-qm','concurrent change'], check=True)\n"
                   "        self.assertEqual(code.ANSWER, 42)\n")
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "focus on answer", cwd=self.root)
        result = self.call("run", "--fast-feedback", "--retries", "1", "--json", input="Set the answer",
                           env_extra={"ORQUESTA_TEST_FAIL_FIRST": "1"}, status=1)
        self.assertIn("modified during focused testing", result.stdout + result.stderr)
        self.assertEqual(len(self.fake_calls("claude")), 1)

    def test_review_answers_with_prose_around_the_findings(self):
        import orquesta_workflow as workflow
        finding = {"path": "code.py", "line": 1, "message": "Wrong answer {value}"}
        found = {"blocking": [finding]}
        clean = {"blocking": []}
        fence = "```json\n{}\n```".format
        cases = (
            ("fenced after prose", "Revisé el diff:\n\n" + fence(json.dumps(found)), found),
            ("fenced before prose", fence(json.dumps(found)) + "\nThat is all, see {}.", found),
            ("last fence wins", fence(json.dumps(clean)) + "\nCorrection:\n" + fence(json.dumps(found)), found),
            ("unfenced", f"Draft {json.dumps(clean)}\nFinal: {json.dumps(found)} Done {{sic}}.", found),
            ("invalid fence", "Result:\n" + fence('{"blocking":[{"path":"code.py","line":0,"message":"x"}]}'), {}),
            ("invalid last fence", fence(json.dumps(found)) + "\n" + fence('{"blocking":"none"}'), {}),
            ("invalid object", 'Result: {"blocking":"none"}', {}),
            ("no object", "No findings.", {}),
        )
        for name, text, expected in cases:
            with self.subTest(name):
                self.assertEqual(workflow.review_response({"text": text}), expected)

    def test_stale_required_check_never_starts_a_reviewer_or_its_fallback(self):
        import cmd_workflow as cli
        import orquesta_policy as policy
        import orquesta_workflow as workflow
        write_file(self.root / "code.py", "ANSWER = 42\n")
        brief = Path(self.tmp) / "brief"
        write_file(brief, "Set the answer")
        args = cli.parser_for("review").parse_args(["--brief", str(brief), "--risk", "logic"])
        original = policy.check_change
        start_attempt = ledger.start_attempt
        for boundary in ("after-check", "during-allocation", "inside-compact"):
            with self.subTest(boundary=boundary), patch.dict(os.environ, self.env):
                def check_then_invalidate(*params, **options):
                    report = original(*params, **options)
                    if boundary == "after-check":
                        policy.invalidate_cached_check(self.root, "unit", report["fingerprint"])
                    return report

                def allocate(*params):
                    identifier = start_attempt(*params)
                    if boundary == "during-allocation":
                        policy.invalidate_cached_check(self.root, "unit", "revoked")
                    return identifier

                def native(*params):
                    policy.invalidate_cached_check(self.root, "unit", "revoked")
                    return {"code": 0, "text": '{"blocking":[],"needs_full_review":true}', "session": "first"}

                with patch.object(policy, "check_change", side_effect=check_then_invalidate), \
                     patch.object(ledger, "start_attempt", side_effect=allocate), \
                     patch.object(workflow.provider, "run", side_effect=native) as provider_call, \
                     self.assertRaisesRegex(WorkflowError, "invalidated"):
                    cli.review_command(args, self.root, workflow.identity(self.root), self.start, self.policy, None)
                expected = int(boundary == "inside-compact")
                self.assertEqual(provider_call.call_count, expected)
                self.assertEqual(len(ledger.task_rows("claude")[-1]["attempts"]), expected)
                self.assertFalse((self.root / ".git/orquesta/review.json").exists())

    def test_new_head_between_verification_and_retry_does_not_start_the_editor(self):
        import cmd_workflow as cli
        import orquesta_workflow as workflow
        brief = Path(self.tmp) / "brief"
        write_file(brief, "Set the answer")
        args = cli.parser_for("run").parse_args(["--brief", str(brief), "--retries", "1"])
        allocate = ledger.start_attempt

        def commit_while_waiting(task, role, model, effort):
            identifier = allocate(task, role, model, effort)
            if role == "retry":
                self.git("commit", "--allow-empty", "-qm", "new head before retry", cwd=self.root)
            return identifier

        with patch.dict(os.environ, {**self.env, "ORQUESTA_TEST_FAIL_FIRST": "1"}), \
             patch.object(ledger, "start_attempt", side_effect=commit_while_waiting), \
             self.assertRaisesRegex(WorkflowError, "modified before retry"):
            cli.run_command(args, self.root, workflow.identity(self.root), self.start, self.policy, None)
        self.assertEqual(len(self.fake_calls("claude")), 1)

    def test_claimless_seed_uses_full_review_with_read_tools(self):
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "first head", cwd=self.root)
        args = ("review", "--incremental", "--base", self.start, "--risk", "logic", "--json", "--brief", "-")
        seed = self.payload(*args, "--full", input="Set the answer")
        self.assertFalse(seed["claims"])
        latest = self.payload(*args, input="Set the answer")
        self.assertEqual(latest["comparison"]["scope"], "full")
        self.assertEqual(latest["mode"], "full")
        native = self.fake_calls("claude")[-1]["argv"]
        self.assertIn("Read", native[native.index("--tools") + 1])

    def test_stop_hook_rejects_invalidated_checks_or_a_new_head_for_identical_content(self):
        import orquesta_policy as policy
        for mode in ("generation", "head"):
            with self.subTest(mode=mode):
                event = json.dumps({"cwd": str(self.root), "session_id": mode})
                context = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
                task = context.split()[6].strip(".")
                self.payload("route", "--task", task, "--json")
                write_file(self.root / "code.py", "ANSWER = 42\n")
                self.call("review", "--task", task, "--brief", "-", input="Set the answer")
                report = self.payload("verify", "--task", task, "--json")
                self.assertEqual(report["status"], "pass")
                if mode == "generation":
                    policy.invalidate_cached_check(self.root, "unit", report["fingerprint"])
                else:
                    self.git("commit", "--allow-empty", "-qm", "same source, new head", cwd=self.root)
                self.call("track", "stop", input=event)
                rows = self.payload("metrics", "report", "--json")["tasks"]
                self.assertEqual(next(row for row in rows if row["id"] == task)["status"], "unverified")

    def test_focused_failure_invalidates_a_previous_full_pass_for_the_same_content(self):
        self.feedback_suite()
        write_file(self.root / "tests/test_code.py",
                   "import os, unittest\nclass Answer(unittest.TestCase):\n"
                   "    def test_answer(self): self.assertNotIn('BROKEN_DEPENDENCY', os.environ)\n")
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "Add environment-sensitive test", cwd=self.root)
        self.payload("run", "--json", input="Set the answer")
        cache = self.root / ".git/orquesta/checks.json"
        concurrent_verifier = cache.read_bytes()
        broken = {"BROKEN_DEPENDENCY": "yes"}
        self.payload("run", "--fast-feedback", "--json", input="Set the answer", env_extra=broken, status=1)
        calls = len(self.fake_calls("claude"))
        cache.write_bytes(concurrent_verifier)
        failed = self.call("review", "--brief", "-", input="Set the answer", env_extra=broken, status=1)
        self.assertIn("Checks failed before review", failed.stderr)
        self.assertEqual(len(self.fake_calls("claude")), calls)

    def test_focused_success_reexecutes_full_suite_with_a_warm_cache(self):
        counter = self.feedback_suite()
        self.payload("run", "--json", input="Set the answer")
        self.assertEqual(counter.read_text(), "x")
        result = self.payload("run", "--fast-feedback", "--json", input="Set the answer")
        self.assertEqual(result["verification"]["fast_feedback"][0]["status"], "pass")
        self.assertEqual(counter.read_text(), "xx")

    def test_passing_focused_test_cannot_accept_an_unrelated_regression(self):
        self.feedback_suite(unrelated_fails=True)
        result = self.payload("run", "--fast-feedback", "--json", input="Set the answer", status=1)
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["verification"]["fast_feedback"][0]["status"], "pass")
        self.assertEqual(self.check_status(result["verification"])["status"], "fail")
        self.assertEqual(len(self.fake_calls("claude")), 1)

    def test_review_reserves_the_slot_for_a_compact_review_and_its_full_fallback(self):
        self.passing_check()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        lease = Path(self.tmp) / "lease.txt"
        self.call("review", "--timeout", "100", "--brief", "-", input="Set the answer",
                  env_extra={"ORQUESTA_TEST_LEASE": str(lease)})
        self.assertTrue(250 < float(lease.read_text(encoding="utf-8")) <= 260)

    def test_metrics_report_summarizes_reviews_by_mode_and_reason(self):
        self.payload("run", "--json", input="Fix it")
        self.payload("run", "--variant", "full", "--json", input="Fix it")
        self.payload("run", "--json", input="Fix it", env_extra={"ORQUESTA_TEST_NEEDS_CONTEXT": "1"})
        reviews = self.payload("metrics", "report", "--json")["reviews"]
        self.assertEqual(reviews, {
            "compact": {"attempts": 1, "tokens": 110, "reasons": {}},
            "full": {"attempts": 1, "tokens": 110, "reasons": {"requested": 1}},
            "full-fallback": {"attempts": 2, "tokens": 220, "reasons": {"additional-context": 1}},
        })
        text = self.call("metrics", "report").stdout
        self.assertIn("Reviews compact · 1 attempt · 110 tokens\n", text)
        self.assertIn("Reviews full-fallback · 2 attempts · 220 tokens · additional-context 1", text)

    def review_counts(self):
        rows = self.payload("metrics", "report", "--json")["tasks"]
        return [(attempt["role"], attempt["blocking"]) for row in rows for attempt in row["attempts"]]

    def test_review_command_records_the_outcome_only_of_a_parsed_verdict(self):
        write_file(self.root / "code.py", "ANSWER = 42\n")
        for env, status in (({}, 0), ({"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, 1),
                            ({"ORQUESTA_TEST_NEEDS_CONTEXT": "1"}, 0)):
            self.call("review", "--brief", "-", input="Fix it", env_extra=env, status=status)
        self.call("review", "--brief", "-", input="Fix it", env_extra={"ORQUESTA_TEST_RETIRED": "opus"}, status=1)
        counts = self.review_counts()
        self.assertEqual(counts[:4], [
            ("review-compact", 0), ("review-compact", 1),
            ("review-compact", None), ("review", 0),
        ])
        self.assertTrue(counts[4:])
        self.assertEqual({blocking for _, blocking in counts[4:]}, {None})

    def test_run_records_review_outcomes_including_after_a_retry(self):
        self.payload("run", "--json", input="Fix it")
        write_file(self.root / "code.py", "ANSWER = 0\n")
        self.payload("run", "--retries", "1", "--json", input="Fix it",
                     env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)
        self.assertEqual(self.review_counts(), [
            ("implement", None), ("review-compact", 0),
            ("implement", None), ("review-compact", 1),
            ("retry", None), ("review-compact", 1),
        ])

    def native_hook(self, event, session):
        hook = json.dumps({"cwd": str(self.root), "session_id": session})
        return self.call("track", event, input=hook)

    def test_prompt_that_edits_a_tracked_file_closes_unverified(self):
        self.native_hook("prompt", "edit")
        write_file(self.root / "code.py", "ANSWER = 1\n")
        self.native_hook("stop", "edit")
        report = self.payload("metrics", "report", "--json")
        self.assertEqual(report["tasks"][0]["status"], "unverified")
        self.assertEqual(report["prompts"], {"answered": 0, "unrouted_changes": 1, "interrupted": 0, "open": 0})
        self.assertIn("Prompts without a route · 0 answered · 1 with changes", self.call("metrics", "report").stdout)

    def test_prompt_that_commits_closes_unverified(self):
        self.native_hook("prompt", "commit")
        later = f"@{int(time.time()) + 60} +0000"
        self.env["GIT_COMMITTER_DATE"] = later
        self.git("commit", "-q", "--allow-empty", "-m", "work", cwd=self.root)
        self.native_hook("stop", "commit")
        self.assertEqual(self.payload("metrics", "report", "--json")["prompts"]["unrouted_changes"], 1)

    def test_dirty_file_older_than_the_prompt_counts_as_an_answer(self):
        write_file(self.root / "code.py", "ANSWER = 1\n")
        past = time.time() - 3600
        os.utime(self.root / "code.py", (past, past))
        self.native_hook("prompt", "answer")
        self.native_hook("stop", "answer")
        report = self.payload("metrics", "report", "--json")
        self.assertEqual(report["tasks"][0]["status"], "answered")
        self.assertEqual(report["prompts"], {"answered": 1, "unrouted_changes": 0, "interrupted": 0, "open": 0})

    def test_every_review_prompt_asks_for_security_flaws(self):
        import orquesta_workflow as workflow
        for prompt in (workflow.REVIEW, workflow.COMPACT_REVIEW, workflow.DELTA_REVIEW):
            for term in ("security flaws", "injection", "authentication or authorization", "secrets or credentials",
                         "untrusted input", "tenant or user boundary"):
                self.assertIn(term, prompt)

    def gated_stop(self, session, **extra):
        hook = json.dumps({"cwd": str(self.root), "session_id": session, **extra})
        return self.call("track", "stop", input=hook, gate=True)

    def task_status(self):
        return self.payload("metrics", "report", "--json")["tasks"][0]["status"]

    def test_stop_blocks_once_when_a_turn_changed_files_without_verification(self):
        self.native_hook("prompt", "gate")
        write_file(self.root / "code.py", "ANSWER = 1\n")
        first = json.loads(self.gated_stop("gate").stdout)
        task = self.payload("metrics", "report", "--json")["tasks"][0]["id"]
        self.assertEqual(first["decision"], "block")
        for expected in (str(self.root), f"orquesta verify --task {task} --risk", f"orquesta review --task {task} --brief -"):
            self.assertIn(expected, first["reason"])
        self.assertEqual(self.task_status(), "open")
        self.assertEqual(self.gated_stop("gate", stop_hook_active=True).stdout, "")
        self.assertEqual(self.task_status(), "unverified")

    def test_stop_does_not_block_without_changes_with_routing_off_or_for_a_managed_run(self):
        quiet, _ = self.prompt_task("quiet")
        self.assertEqual(self.gated_stop("quiet").stdout, "")
        self.assertEqual(self.report_task(quiet)["status"], "answered")
        off, _ = self.prompt_task("off")
        write_file(self.root / "code.py", "ANSWER = 1\n")
        self.git("config", "orquesta.route", "false", cwd=self.root)
        self.assertEqual(self.gated_stop("off").stdout, "")
        self.assertEqual(self.report_task(off)["status"], "unverified")
        self.git("config", "orquesta.route", "true", cwd=self.root)
        managed, _ = self.prompt_task("managed")
        stop = json.dumps({"cwd": str(self.root), "session_id": "managed"})
        self.assertEqual(self.call("track", "stop", input=stop, gate=True, env_extra={"ORQUESTA_MANAGED": "1"}).stdout, "")
        self.assertEqual(self.report_task(managed)["status"], "open")
        routed, _ = self.prompt_task("routed")
        self.payload("route", "--task", routed, "--kind", "logic", "--json")
        self.assertEqual(self.gated_stop("routed").stdout, "")
        self.assertEqual(self.report_task(routed)["status"], "unverified")

    def test_stop_does_not_block_an_accepted_task(self):
        self.policy["mechanical_paths"] = ["code.py"]
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        task, _ = self.prompt_task("accepted")
        self.payload("route", "--task", task, "--kind", "mechanical", "--json")
        self.assertEqual(self.payload("verify", "--task", task, "--json")["status"], "pass")
        self.assertEqual(self.gated_stop("accepted").stdout, "")
        self.assertEqual(self.task_status(), "accepted")

    def test_report_version_two_separates_prompts_from_routed_work(self):
        self.payload("run", "--json", input="Fix it")
        self.native_hook("prompt", "interrupted")
        self.native_hook("prompt", "interrupted")
        self.native_hook("prompt", "pending")
        report = self.payload("metrics", "report", "--json")
        self.assertEqual(report["version"], 2)
        self.assertEqual(report["workflow"]["tasks"], 1)
        self.assertEqual(report["prompts"], {"answered": 0, "unrouted_changes": 0, "interrupted": 1, "open": 2})
        self.assertEqual(len(report["tasks"]), 4)
        self.assertEqual(set(report["tasks"][0]), {
            "id", "kind", "route", "variant", "started", "ended", "status", "checks", "first_pass", "attempts",
        })

    def test_quota_observations_name_the_account(self):
        main = Path(self.home) / ".claude"
        second = Path(self.home) / ".claude-cuenta2"
        for path in (main, second):
            path.mkdir(exist_ok=True)
        now = time.time()
        unknown = "claude:0123456789abcdef"
        with self.patched_environ():
            import orquesta_usage
            accounts = (orquesta_usage.account_key("claude", main), orquesta_usage.account_key("claude", second), unknown)
            for account in accounts:
                for step, used in enumerate((10, 22)):
                    ledger.record_quota("claude", account, [{
                        "window": "5h", "observed_at": now - 10 + step, "resets_at": now + 3600, "used": used,
                    }])
        env = {"ORQUESTA_ACCOUNTS": os.pathsep.join((str(main), str(second)))}
        report = self.payload("metrics", "report", "--json", env_extra=env)
        self.assertEqual(sorted(entry["account"] for entry in report["quota_window_observations"]),
                         ["01234567", "cuenta2", "default"])
        self.assertIn("Account quota cuenta2 5h · 12 pp · 2 observations", self.call("metrics", "report", env_extra=env).stdout)

    def test_codex_quota_observations_are_labeled_default(self):
        self.use_codex()
        now = time.time()
        with self.patched_environ():
            import orquesta_usage
            account = orquesta_usage.account_key("codex", self.env["CODEX_HOME"])
            for step, used in enumerate((10, 22)):
                ledger.record_quota("codex", account, [{
                    "window": "5h", "observed_at": now - 10 + step, "resets_at": now + 3600, "used": used,
                }])
        entry, = self.payload("metrics", "report", "--json")["quota_window_observations"]
        self.assertEqual(entry["account"], "default")

    def test_old_attempts_keep_usage_and_gain_nullable_columns(self):
        data = Path(self.env["ORQUESTA_DATA"])
        data.mkdir(exist_ok=True)
        with closing(sqlite3.connect(data / ledger.DB_NAME)) as db, db:
            db.executescript(ledger.SCHEMA.replace(
                ",\n    requested_model TEXT, observed_model TEXT, observed_effort TEXT, rounds INTEGER, native_turns INTEGER,"
                "\n    review TEXT, blocking INTEGER", "",
            ))
            db.execute("INSERT INTO tasks VALUES ('old', 'claude', 'repo', NULL, 'logic', NULL, 'workflow', "
                       "'root', 1, 2, 'accepted', 1, 1, NULL, NULL, 0)")
            db.execute("INSERT INTO attempts VALUES ('first', 'old', 'implement', 1, 1, 'passed', "
                       "NULL, 'sonnet', 'medium', ?, NULL, NULL)",
                       (json.dumps({"input": 10, "cached": 0, "cache_write": 0, "output": 1}),))
        with self.patched_environ():
            row, = ledger.task_rows("claude")
        self.assertEqual(ledger.total_tokens(row), 11)
        self.assertIsNone(row["attempts"][0]["observed_model"])
        self.assertIsNone(row["attempts"][0]["review"])
        self.assertIsNone(row["attempts"][0]["blocking"])
        with self.patched_environ():
            ledger.label_review(["first"], "full:requested")
            ledger.record_review_outcome("first", 2)
            rows = ledger.task_rows("claude")
            reviews = ledger.review_totals(rows)
        self.assertEqual(rows[0]["attempts"][0]["blocking"], 2)
        self.assertEqual((reviews["full"]["attempts"], reviews["full"]["tokens"]), (1, 11))
        self.assertEqual(reviews["compact"]["attempts"], 0)

    def test_parallel_exploration_executes_and_records_both_read_only_calls(self):
        self.claude_quota(18)
        result = self.payload("run", "--json", "--brief", "-", "--profile", "time",
                              "--explore", "Find relevant tests", "--explore", "Find callers",
                              input="Fix the answer")
        self.assertTrue(result["route"]["selected"]["parallel"])
        self.assertEqual(result["status"], "accepted")
        report = self.payload("metrics", "report", "--json")
        roles = [entry["role"] for entry in report["tasks"][0]["attempts"]]
        self.assertEqual(roles, ["explore", "explore", "implement", "review-compact"])
        for call in self.fake_calls("claude")[:2]:
            self.assertEqual(call["argv"][call["argv"].index("--permission-mode") + 1], "plan")

    def test_native_session_turns_are_attributed_once_in_a_reused_worktree(self):
        path = Path(self.tmp) / "transcript.jsonl"
        write_file(path, "")
        hook = json.dumps({"cwd": str(self.root), "session_id": "transcript", "transcript_path": str(path), "model": "haiku"})
        for value in (10, 20):
            context = self.payload("track", "prompt", input=hook)["hookSpecificOutput"]["additionalContext"]
            task = context.split()[6].strip(".")
            choice = self.payload("route", "--kind", "query", "--current-model", "haiku", "--task", task, "--json")
            self.assertEqual(choice["selected"]["strategy"], "direct")
            entry = {"type": "assistant", "requestId": f"request-{value}", "message": {
                "model": "haiku", "usage": {"input_tokens": value, "output_tokens": 1,
                                             "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
            }}
            with path.open("a", encoding="utf-8") as stream:
                stream.write((json.dumps(entry) + "\n") * 2)
            self.call("track", "stop", input=hook)
            self.call("track", "stop", input=hook)
        report = self.payload("metrics", "report", "--json")
        self.assertEqual(report["workflow"]["answered"], 2)
        self.assertEqual([row["attempts"][0]["usage"]["input"] for row in report["tasks"]], [10, 20])

    def prompt_context(self, *lines, path=None):
        transcript = Path(path or Path(self.tmp) / "context.jsonl")
        if lines:
            write_file(transcript, "".join(line + "\n" for line in lines))
        hook = json.dumps({"cwd": str(self.root), "session_id": "context", "transcript_path": str(transcript)})
        context = self.payload("track", "prompt", input=hook)["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(context.startswith("Orquesta task ID for this turn: "))
        return context

    def assistant_line(self, input_tokens=1, cached=150000, cache_write=49999, model="opus"):
        return json.dumps({"type": "assistant", "requestId": "big", "message": {
            "model": model, "usage": {"input_tokens": input_tokens, "output_tokens": 1,
                                       "cache_read_input_tokens": cached, "cache_creation_input_tokens": cache_write},
        }})

    def test_prompt_hook_reports_large_contexts_only_for_claude(self):
        self.assertIn("context is 200,000 tokens", self.prompt_context(self.assistant_line()))
        self.assertNotIn("context is", self.prompt_context(self.assistant_line(1, 1000, 1000)))
        for value, notice in (("0", False), ("300000", False), ("abc", True), ("100000", True)):
            with self.subTest(budget=value):
                self.git("config", "orquesta.contextBudget", value, cwd=self.root)
                self.assertEqual("context is 200,000 tokens" in self.prompt_context(self.assistant_line()), notice)
        self.git("config", "--unset", "orquesta.contextBudget", cwd=self.root)

    def test_prompt_hook_suggests_compact_only_above_200k(self):
        suggestion = "suggest /clear to the user at the end of the turn"
        above = self.prompt_context(self.assistant_line(2))
        self.assertIn(suggestion, above)
        self.assertIn("Auto-compaction at about 400,000 tokens", above)
        self.assertIn("or /compact with a focus on what continues", above)
        at_limit = self.prompt_context(self.assistant_line())
        self.assertIn("context is 200,000 tokens", at_limit)
        self.assertNotIn(suggestion, at_limit)

    def test_prompt_hook_suggestion_threshold_follows_the_compaction_window(self):
        settings = Path(self.env["CLAUDE_CONFIG_DIR"]) / "settings.json"
        self.env.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
        model = "claude-opus-5-5"
        line = self.assistant_line(2, model=model)
        cases = (
            ("fallback", None, None, False, 400000),
            ("top level", {"autoCompactWindow": 300000}, None, False, 300000),
            ("model", {"autoCompactWindow": 1000000,
                       "modelSettings": {model: {"autoCompactWindow": 300000}}}, None, False, 300000),
            ("other model", {"autoCompactWindow": 300000,
                             "modelSettings": {"claude-sonnet-5-5": {"autoCompactWindow": 1000000}}},
             None, False, 300000),
            ("env", {"autoCompactWindow": 1000000}, "300000", False, 300000),
            ("auto", {"autoCompactWindow": "auto"}, None, False, 400000),
            ("auto env", {"autoCompactWindow": 300000}, "auto", False, 300000),
            ("auto model", {"autoCompactWindow": 300000,
                            "modelSettings": {model: {"autoCompactWindow": "auto"}}}, None, False, 300000),
            ("negative", {"autoCompactWindow": -5}, None, False, 400000),
            ("unreadable", "{", None, False, 400000),
        )
        for name, content, env, _, window in cases:
            with self.subTest(case=name):
                if content is None:
                    if settings.exists():
                        settings.unlink()
                else:
                    write_file(settings, content if isinstance(content, str) else json.dumps(content))
                if env is None:
                    self.env.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)
                else:
                    self.env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = env
                phrase = f"Auto-compaction at about {window:,} tokens"
                self.assertIn(phrase, self.prompt_context(line))
        write_file(settings, json.dumps({"autoCompactWindow": 1000000}))
        self.assertNotIn("/clear to the user", self.prompt_context(line))
        write_file(settings, json.dumps({"autoCompactWindow": 399998}))
        self.assertIn("/clear to the user", self.prompt_context(line))

    def test_prompt_hook_ignores_compacted_stale_and_missing_transcripts(self):
        compact = json.dumps({"type": "system", "subtype": "compact_boundary", "compactMetadata": {}})
        self.assertNotIn("context is", self.prompt_context(self.assistant_line(), compact))
        filler = json.dumps({"type": "user", "message": {"content": "x" * 1000}})
        self.assertNotIn("context is", self.prompt_context(self.assistant_line(), *([filler] * 1100)))
        self.assertNotIn("context is", self.prompt_context(path=Path(self.tmp) / "missing.jsonl"))

    def test_prompt_hook_prints_no_context_notice_for_codex(self):
        self.use_codex()
        self.assertNotIn("context is", self.prompt_context(self.assistant_line()))

    def test_prompt_hook_with_routing_off_records_the_task_silently_for_claude_only(self):
        self.git("config", "--unset", "orquesta.route", cwd=self.root)
        self.assertEqual(self.native_hook("prompt", "measured").stdout, "")
        self.native_hook("stop", "measured")
        task, = self.payload("metrics", "report", "--json")["tasks"]
        self.assertEqual(task["status"], "answered")
        self.use_codex()
        self.assertTrue(self.prompt_context().startswith("Orquesta task ID for this turn: "))

    def test_prompt_hook_in_an_off_trial_session_records_the_task_without_context(self):
        self.git("config", "orquesta.trial", "true", cwd=self.root)
        sessions = {arm: next(f"trial-{index}" for index in range(100) if trial_arm(f"trial-{index}") == arm)
                    for arm in ("on", "off")}
        self.assertTrue(self.native_hook("prompt", sessions["on"]).stdout.startswith("{"))
        self.assertEqual(self.native_hook("prompt", sessions["off"]).stdout, "")
        self.assertEqual(len(self.payload("metrics", "report", "--json")["tasks"]), 2)

    def test_policy_accepts_schema_and_worktree_isolation_only(self):
        import orquesta_policy as policy
        accepted = {"version": 1, "$schema": "https://example.com/policy.json", "isolation": "worktree"}
        self.assertEqual(policy.validate_policy(accepted), accepted)
        for field, value in (("$schema", 1), ("$schema", None), ("isolation", "container"),
                             ("isolation", None), ("isolation", False)):
            with self.subTest(field=field, value=value), self.assertRaisesRegex(WorkflowError, re.escape(field)):
                policy.validate_policy({"version": 1, field: value})

    def test_commands_reuse_the_route_recorded_for_their_task(self):
        transcript = Path(self.tmp) / "rerouted.jsonl"
        write_file(transcript, "")
        hook = json.dumps({"cwd": str(self.root), "session_id": "rerouted", "transcript_path": str(transcript)})
        context = self.payload("track", "prompt", input=hook)["hookSpecificOutput"]["additionalContext"]
        task = context.split()[6].strip(".")
        first = self.payload("route", "--task", task, "--json")
        self.assertEqual(self.payload("route", "--task", task, "--json")["base"], first["base"])
        for flags in (("--kind", "mechanical"), ("--risk", "critical")):
            mismatch = self.call("run", "--task", task, *flags, "--json", "--brief", "-",
                                 input="Set the answer to 42", status=1)
            self.assertIn("must match the recorded kind", mismatch.stderr)
        critical = self.payload("route", "--task", task, "--risk", "critical", "--json")
        result = self.payload("run", "--task", task, "--risk", "critical", "--json", "--brief", "-",
                              input="Set the answer to 42")
        self.assertEqual(result["route"]["kind"], "critical")
        self.assertEqual(result["route"]["selected"]["signature"], critical["selected"]["signature"])
        receipt = self.payload("review", "--task", task, "--json", "--brief", "-", input="Set the answer to 42")
        self.assertFalse(receipt["blocking"])
        self.assertEqual(self.payload("verify", "--task", task, "--json")["status"], "pass")

    def drop_tracked_policy(self):
        self.git("rm", "-q", ".orquesta.json", cwd=self.root)
        self.git("commit", "-qm", "drop policy", cwd=self.root)

    def local_policy(self):
        path = self.root / ".git" / "orquesta" / "policy.json"
        self.call("prepare", "--local")
        write_file(path, json.dumps(self.policy) + "\n")
        return path

    def verify_any(self, *args, cwd=None, env_extra=None):
        result = self.run_orquesta("verify", "--json", *args, cwd=cwd or self.root, env_extra=env_extra)
        return result, json.loads(result.stdout)

    def counting_check(self):
        counter = Path(self.tmp) / "executions"
        self.policy["checks"][0]["command"] = [
            "python", "-c", "import sys; open(sys.argv[1], 'a').write('x'); import code; assert code.ANSWER == 42",
            str(counter),
        ]
        self.commit_policy()
        return lambda: len(counter.read_text()) if counter.exists() else 0

    def check_status(self, report, name="unit"):
        return next(item for item in report["checks"] if item["id"] == name)

    def test_local_policy_is_shared_by_worktrees_and_ignored_in_ci(self):
        self.drop_tracked_policy()
        self.assertIn("orquesta prepare --local", self.call("verify", status=1).stderr)
        created = self.call("prepare", "--local")
        path = self.root / ".git" / "orquesta" / "policy.json"
        self.assertIn(str(path), created.stdout)
        self.assertEqual(self.git("status", "--porcelain", cwd=self.root), "")
        self.assertIn("already exists", self.call("prepare", "--local", status=1).stderr)
        write_file(path, json.dumps(self.policy) + "\n")
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.call("review", "--brief", "-", input="Set the answer")
        result, report = self.verify_any()
        self.assertEqual((result.returncode, report["status"], report["policy_source"]), (0, "pass", "local"))
        self.assertIn("Policy: local", self.call("verify").stdout)
        self.assertEqual(self.payload("route", "--json")["policy_source"], "local")
        self.assertIn("Policy: local", self.call("route", "--explain").stdout)

        second = Path(self.tmp) / "second"
        self.git("worktree", "add", "-q", "-b", "other", str(second), cwd=self.root)
        write_file(second / "code.py", "ANSWER = 42\n")
        _, shared = self.verify_any(cwd=second)
        self.assertEqual(shared["policy_source"], "local")
        self.assertEqual(self.check_status(shared)["status"], "pass")

        base = self.git("rev-parse", "HEAD", cwd=self.root)
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "answer", cwd=self.root)
        ci = self.call("verify", "--ci", "--base", base, status=1)
        self.assertIn("Create .orquesta.json", ci.stderr)

        self.policy = {"version": 1, "checks": []}
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 7\n")
        _, tracked = self.verify_any()
        self.assertEqual(tracked["policy_source"], "base")
        self.assertNotIn("unit", [item["id"] for item in tracked["checks"]])

    def test_stop_hook_accepts_a_change_verified_with_the_local_policy(self):
        self.drop_tracked_policy()
        self.local_policy()
        transcript = Path(self.tmp) / "local.jsonl"
        write_file(transcript, "")
        hook = json.dumps({"cwd": str(self.root), "session_id": "local", "transcript_path": str(transcript)})
        context = self.payload("track", "prompt", input=hook)["hookSpecificOutput"]["additionalContext"]
        task = context.split()[6].strip(".")
        self.payload("route", "--task", task, "--json")
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.call("review", "--task", task, "--brief", "-", input="Set the answer")
        self.assertEqual(self.payload("verify", "--task", task, "--json")["status"], "pass")
        self.call("track", "stop", input=hook)
        self.assertEqual(self.payload("metrics", "report", "--json")["workflow"]["accepted"], 1)

    def test_a_passing_check_runs_once_until_the_content_or_the_hour_changes(self):
        executions = self.counting_check()
        cache = self.root / ".git" / "orquesta" / "checks.json"
        result = self.payload("run", "--json", "--brief", "-", input="Set the answer to 42")
        self.assertEqual((result["status"], executions()), ("accepted", 1))
        self.assertNotIn("cached", self.check_status(result["verification"]))
        _, report = self.verify_any()
        self.assertEqual((report["status"], executions()), ("pass", 1))
        self.assertTrue(self.check_status(report)["cached"])
        self.assertIn("unit cached", self.call("verify").stdout)

        write_file(self.root / "code.py", "ANSWER = 42\nOTHER = 1\n")
        self.verify_any()
        self.assertEqual(executions(), 2)
        self.verify_any()
        self.assertEqual(executions(), 2)

        stored = json.loads(cache.read_text(encoding="utf-8"))
        stored["checks"]["unit"]["passed_at"] -= 3601
        write_file(cache, json.dumps(stored))
        self.verify_any()
        self.assertEqual(executions(), 3)

        write_file(cache, "{not json")
        self.verify_any()
        self.assertEqual(executions(), 4)
        self.assertIn("unit", json.loads(cache.read_text(encoding="utf-8"))["checks"])

        write_file(self.root / "code.py", "ANSWER = 43\n")
        for expected in (5, 6):
            _, failed = self.verify_any()
            self.assertEqual((self.check_status(failed)["status"], executions()), ("fail", expected))

    def test_a_check_that_changes_the_tree_is_not_cached(self):
        self.policy["checks"][0]["command"] = [
            "python", "-c", "import pathlib, sys; pathlib.Path('drift.txt').write_text('x'); "
            "open(sys.argv[1], 'a').write('x')", str(Path(self.tmp) / "executions"),
        ]
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        cache = self.root / ".git" / "orquesta" / "checks.json"
        counter = Path(self.tmp) / "executions"
        self.verify_any()
        self.assertEqual((len(counter.read_text()), cache.exists()), (1, False))
        _, second = self.verify_any()
        self.assertEqual((len(counter.read_text()), self.check_status(second).get("cached")), (2, None))
        self.verify_any()
        self.assertEqual(len(counter.read_text()), 2)

    def test_ci_and_benchmark_runs_never_touch_the_checks_cache(self):
        executions = self.counting_check()
        cache = self.root / ".git" / "orquesta" / "checks.json"
        write_file(self.root / "code.py", "ANSWER = 42\n")
        benchmark_mode = {"ORQUESTA_BENCHMARK": "1"}
        self.call("review", "--brief", "-", input="Set the answer", env_extra=benchmark_mode)
        base = self.git("rev-parse", "HEAD", cwd=self.root)
        self.assertEqual((executions(), cache.exists()), (1, False))
        _, benchmark = self.verify_any(env_extra=benchmark_mode)
        self.assertEqual((executions(), cache.exists()), (2, False))
        self.assertNotIn("cached", self.check_status(benchmark))
        self.verify_any()
        stored = cache.read_bytes()
        self.assertEqual(executions(), 3)
        self.verify_any(env_extra=benchmark_mode)
        self.assertEqual((executions(), cache.read_bytes()), (4, stored))
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "answer", cwd=self.root)
        result, report = self.verify_any("--ci", "--base", base)
        self.assertEqual((result.returncode, executions(), cache.read_bytes()), (0, 5, stored))
        self.assertNotIn("cached", self.check_status(report))

    def test_retry_brief_carries_the_failed_output_tail_and_the_exploration_notes(self):
        self.policy["checks"][0]["command"] = [
            "python", "-c", "import code, sys; code.ANSWER == 42 or sys.stdout.write('HEAD' + 'x' * 3000 + 'TAIL'); "
            "sys.exit(code.ANSWER != 42)",
        ]
        self.commit_policy()
        briefs = Path(self.tmp) / "briefs"
        briefs.mkdir()
        env = {"ORQUESTA_TEST_FAIL_FIRST": "1", "ORQUESTA_TEST_BRIEFS": str(briefs)}
        result = self.call("run", "--retries", "1", "--explore", "Find the tests", "--json", "--brief", "-",
                           input="Set the answer to 42", env_extra=env)
        self.assertEqual(json.loads(result.stdout)["status"], "accepted")
        brief = (briefs / "retry.txt").read_text(encoding="utf-8")
        self.assertIn("x" * 1996 + "TAIL", brief)
        self.assertNotIn("x" * 1997, brief)
        self.assertNotIn("HEAD", brief)
        self.assertIn("Failed checks: unit", brief)
        self.assertIn("Exploration notes:\nRead-only result.", brief)
        self.assertNotIn("xxxTAIL", result.stdout)
        self.assertNotIn("xxxTAIL", (self.root / ".git" / "orquesta" / "review.json").read_text(encoding="utf-8"))
        for stored in Path(self.env["ORQUESTA_DATA"]).rglob("*"):
            if stored.is_file():
                self.assertNotIn(b"xxxTAIL", stored.read_bytes())

    def test_codex_quota_marks_unknown_and_normalizes_real_windows(self):
        self.use_codex()
        path = Path(self.env["CODEX_HOME"]) / "sessions" / "2026" / "12" / "08" / "rollout-account.jsonl"
        now = datetime.datetime.now(datetime.timezone.utc)
        def event(used, stamp, reset):
            return json.dumps({"timestamp": stamp.isoformat(), "type": "event_msg", "payload": {
                "type": "token_count", "rate_limits": {
                    "limit_id": "codex", "primary": {"used_percent": used, "window_minutes": 300, "resets_at": reset},
                },
            }}) + "\n"
        write_file(path, event(95, now, now.timestamp() + 300))
        self.assertEqual(self.payload("quota", "--json")["capacity"], 0)
        expired = now - datetime.timedelta(seconds=1200)
        write_file(path, event(10, expired, now.timestamp() + 300))
        self.assertEqual(self.payload("quota", "--json")["state"], "unknown")

    def measured_candidate(self):
        value = Path(self.tmp) / "timing"
        calls = Path(self.tmp) / "measurements"
        write_file(value, "10")
        command = ("import code; from pathlib import Path\n"
                   f"if code.ANSWER: open({str(calls)!r},'a').write('x')\n"
                   f"print(Path({str(value)!r}).read_text() if code.ANSWER else 10)")
        self.policy["benchmarks"] = [{"id": "cpu", "paths": ["code.py"], "max_ratio": 1,
                                      "command": ["python", "-c", command]}]
        self.commit_policy()
        base = self.git("rev-parse", "HEAD", cwd=self.root)
        write_file(self.root / "code.py", "ANSWER = 42\n")
        return base, value, calls

    def test_new_performance_regression_blocks_prepared_review_before_native_dispatch(self):
        import cmd_workflow as cli
        import orquesta_policy as policy
        import orquesta_workflow as workflow
        base, value, calls = self.measured_candidate()
        brief = Path(self.tmp) / "brief"
        write_file(brief, "Measure the candidate")
        args = cli.parser_for("review").parse_args(["--brief", str(brief), "--risk", "logic"])
        run_checks = policy.check_change
        def concurrent_regression(*params, **options):
            prepared = run_checks(*params, **options)
            self.assertEqual(prepared["status"], "pass")
            write_file(value, "20")
            later = run_checks(*params, **{**options, "cache": False})
            self.assertEqual(next(i["status"] for i in later["checks"] if i["id"] == "cpu"), "fail")
            return prepared
        with patch.dict(os.environ, self.env), patch.object(policy, "check_change", side_effect=concurrent_regression), \
             patch.object(workflow.provider, "run") as native, self.assertRaisesRegex(WorkflowError, "benchmark:cpu"):
            cli.review_command(args, self.root, workflow.identity(self.root), base, self.policy, None)
        native.assert_not_called()
        self.assertEqual(calls.read_text(), "xx")

    def test_ci_benchmark_revokes_stop_proof_and_warm_cache_still_measures(self):
        base, value, calls = self.measured_candidate()
        self.git("add", "-A", cwd=self.root)
        self.git("commit", "-qm", "measured candidate", cwd=self.root)
        event = json.dumps({"cwd": str(self.root), "session_id": "measuring"})
        context = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
        task = context.split()[6].strip(".")
        self.payload("route", "--task", task, "--base", base, "--json")
        self.call("review", "--task", task, "--base", base, "--brief", "-", input="Measure")
        verified = self.payload("verify", "--task", task, "--base", base, "--json")
        self.assertEqual(verified["status"], "pass")
        self.assertTrue(next(i for i in verified["checks"] if i["id"] == "unit")["cached"])
        self.assertEqual(calls.read_text(), "xx")
        # On upgrade, an open native turn can retain a proof written before benchmarks had generations.
        with closing(sqlite3.connect(str(Path(self.env["ORQUESTA_DATA"]) / "workflows.sqlite3"))) as db, db:
            db.execute("UPDATE task_verifications SET generations=? WHERE task=?",
                       (json.dumps({"unit": verified["check_generations"]["unit"]}), task))
        write_file(value, "15")
        failed = self.payload("verify", "--ci", "--base", base, "--json", status=1)
        self.assertEqual(next(i["status"] for i in failed["checks"] if i["id"] == "cpu"), "fail")
        write_file(value, "10")
        self.call("track", "stop", input=event)
        tasks = self.payload("metrics", "report", "--json")["tasks"]
        self.assertEqual(next(row["status"] for row in tasks if row["id"] == task), "unverified")
        self.assertEqual(self.payload("verify", "--base", base, "--json")["status"], "pass")
        self.assertEqual(calls.read_text(), "xxxx")

    def test_saved_verification_must_cover_the_rerouted_risk_and_all_required_gates(self):
        # Existing installations can still have the original proof table without a risk column.
        dbfile = Path(self.env["ORQUESTA_DATA"]) / "workflows.sqlite3"
        dbfile.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(str(dbfile))) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS task_verifications(task TEXT PRIMARY KEY, head TEXT, generations TEXT)")
        self.policy["mechanical_paths"] = ["code.py"]
        self.policy["checks"].append({"id": "critical-unit", "minimum_risk": "critical", "paths": ["code.py"],
                                      "command": ["python", "-c", "pass"]})
        self.policy["benchmarks"] = [{"id": "cpu", "minimum_risk": "critical", "paths": ["code.py"],
                                      "command": ["python", "-c", "print(1)"], "max_ratio": 1}]
        self.commit_policy()
        base = self.git("rev-parse", "HEAD", cwd=self.root)
        write_file(self.root / "code.py", "ANSWER = 42\n")
        cases = [
            ("mechanical", "critical", None, "unverified"),
            ("logic", "critical", None, "unverified"),
            ("mechanical", "mechanical", None, "accepted"),
            ("critical", "critical", "critical-unit", "unverified"),
            ("critical", "critical", "benchmark:cpu", "unverified"),
            ("logic", "logic", "review", "unverified"),
            ("critical", "critical", "review", "unverified"),
            ("critical", "logic", None, "accepted"),
            ("critical", "critical", "risk", "unverified"),
        ]
        for i, (initial, destination, missing, expected) in enumerate(cases):
            with self.subTest(initial=initial, destination=destination, missing=missing):
                event = json.dumps({"cwd": str(self.root), "session_id": f"proof-{i}"})
                ctx = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
                task = ctx.split()[6].strip(".")
                route = ["route", "--task", task, "--base", base, "--kind"]
                self.payload(*route, initial, "--json")
                if initial != "mechanical":
                    self.call("review", "--task", task, "--brief", "-", input="Verify the constant")
                verified = self.payload("verify", "--task", task, "--json")
                self.assertEqual(verified["risk"], initial)
                if missing == "risk":
                    with closing(sqlite3.connect(str(dbfile))) as db, db:
                        db.execute("UPDATE task_verifications SET risk=NULL WHERE task=?", (task,))
                elif missing:
                    generations = verified["check_generations"]
                    key = f"review:{task}:{verified['fingerprint']}" if missing == "review" else missing
                    del generations[key]
                    with closing(sqlite3.connect(str(dbfile))) as db, db:
                        db.execute("UPDATE task_verifications SET generations=? WHERE task=?", (json.dumps(generations), task))
                self.payload(*route, destination, "--json")
                self.call("track", "stop", input=event)
                rows = self.payload("metrics", "report", "--json")["tasks"]
                self.assertEqual(next(row["status"] for row in rows if row["id"] == task), expected)

    def test_reroute_during_native_stop_cannot_accept_the_old_route(self):
        import cmd_workflow as cli
        import orquesta_ledger as ledger
        self.policy["mechanical_paths"] = ["code.py"]
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        event = json.dumps({"cwd": str(self.root), "session_id": "closing"})
        context = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
        task = context.split()[6].strip(".")
        self.payload("route", "--task", task, "--kind", "mechanical", "--json")
        self.assertEqual(self.payload("verify", "--task", task, "--json")["status"], "pass")
        with patch.dict(os.environ, self.env):
            closing = ledger.active_task("claude", "closing")
            self.payload("route", "--task", task, "--kind", "critical", "--json")
            cli.close_native(closing, "stop", None)
        rows = self.payload("metrics", "report", "--json")["tasks"]
        self.assertEqual(next(row["status"] for row in rows if row["id"] == task), "unverified")

    def test_managed_run_cannot_publish_acceptance_after_waiting_for_sqlite_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from threading import Event
        import cmd_workflow as cli

        self.policy["mechanical_paths"] = ["code.py"]
        self.commit_policy()
        base = self.git("rev-parse", "HEAD", cwd=self.root)
        brief = Path(self.tmp) / "brief"
        write_file(brief, "Set the answer to 42.")
        args = cli.parser_for("run").parse_args(["--kind", "logic", "--base", base, "--brief", str(brief), "--json"])
        dbfile = Path(self.env["ORQUESTA_DATA"]) / ledger.DB_NAME
        ready, locked, waiting = Event(), Event(), Event()
        original, connect = ledger.record_check, ledger.connect
        outputs = []

        def stop_at_record(*args, **kwargs):
            ready.set()
            self.assertTrue(locked.wait(10))

            @contextmanager
            def trace_lock():
                with connect() as db:
                    db.set_trace_callback(lambda sql: waiting.set() if sql == "BEGIN IMMEDIATE" or
                                          sql.startswith("UPDATE tasks SET checks=") else None)
                    yield db

            with patch.object(ledger, "connect", trace_lock):
                return original(*args, **kwargs)

        with self.patched_environ(), ThreadPoolExecutor(max_workers=1) as workers, \
                patch.object(ledger, "record_check", stop_at_record), patch.object(cli, "print_json", outputs.append):
            run = workers.submit(cli.run_command, args, self.root, cli.workflow.identity(self.root), base, self.policy, None)
            self.assertTrue(ready.wait(10), "managed verifier did not produce a report")
            with closing(sqlite3.connect(str(dbfile))) as writer, writer:
                writer.execute("BEGIN IMMEDIATE")
                locked.set()
                self.assertTrue(waiting.wait(10), "managed verifier did not reach the SQLite writer")
                self.git("commit", "--allow-empty", "-qm", "Advance only HEAD", cwd=self.root)
            code = run.result(timeout=10)
            result, = outputs
            self.assertEqual((code, result["status"], result["verification"]["status"]), (1, "unverified", "pending"))
            self.assertNotIn("review", result["verification"])
            self.assertFalse(cli.workflow.review_path(self.root).exists())
            task = ledger.get_task(result["task"], "claude")
            self.assertEqual((task["status"], task["checks"], task["first_pass"], task["fingerprint"]),
                             ("unverified", 1, 0, None))

    def test_attached_verification_and_clean_review_publish_only_current_proofs(self):
        import cmd_workflow as cli
        import orquesta_policy as policy

        self.policy["mechanical_paths"] = ["code.py"]
        self.commit_policy()
        base = self.git("rev-parse", "HEAD", cwd=self.root)
        event = json.dumps({"cwd": str(self.root), "session_id": "publishing"})
        context = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
        task = context.split()[6].strip(".")
        self.payload("route", "--task", task, "--kind", "mechanical", "--json")
        root = self.root.resolve()
        brief = Path(self.tmp) / "requirements"
        write_file(brief, "Verify the change.")
        write_file(root / "code.py", "ANSWER = 42\n")
        original = ledger.publish_verification

        with self.patched_environ():
            args = cli.parser_for("verify").parse_args(["--task", task, "--base", base, "--json"])
            attached = ledger.get_task(task, "claude")
            output = []
            def change_worktree(*params, **kwargs):
                write_file(root / "code.py", "ANSWER = 43\n")
                return original(*params, **kwargs)
            with patch.object(ledger, "publish_verification", change_worktree), patch.object(cli, "print_json", output.append):
                code = cli.verify_command(args, root, base, self.policy, attached, "base")
            self.assertEqual((code, output[0]["status"]), (1, "pending"))
            self.assertTrue(output[0]["checks"][-1]["detail"].endswith("publication: change."))
            self.assertIsNone(ledger.active_task("claude", "publishing")["checked_head"])

            write_file(root / "code.py", "ANSWER = 42\n")
            def move_head(*params, **kwargs):
                self.git("commit", "--allow-empty", "-qm", "moved", cwd=root)
                return original(*params, **kwargs)
            with patch.object(ledger, "publish_verification", move_head), patch.object(cli, "print_json", output.append):
                cli.verify_command(args, root, base, self.policy, attached, "base")
            self.assertTrue(output[-1]["checks"][-1]["detail"].endswith("publication: HEAD."))
            for managed in (True, False):
                with self.subTest(attached=managed):
                    flags = ["--task", task] if managed else []
                    export = Path(self.tmp) / f"review-{managed}.json"
                    args = cli.parser_for("review").parse_args([*flags, "--base", base, "--brief", str(brief),
                                                                "--output", str(export), "--json"])
                    attempted = []
                    def revoke(check_task, provider, result, **options):
                        attempted.append(check_task)
                        policy.invalidate_cached_check(root, "unit", result["fingerprint"])
                        return original(check_task, provider, result, **options)
                    with patch.object(ledger, "publish_verification", revoke), patch.object(cli, "print_json") as emit:
                        with self.assertRaisesRegex(WorkflowError, "changed before publication: required gates"):
                            cli.review_command(args, root, cli.workflow.identity(root), base, self.policy,
                                               attached if managed else None)
                        emit.assert_not_called()
                    self.assertFalse(export.exists())
                    self.assertFalse(cli.workflow.review_path(root).exists())
                    row = ledger.get_task(attempted[0], "claude")
                    self.assertEqual(row["status"], "open" if managed else "unverified")

    def test_native_stop_checks_head_and_content_after_waiting_for_sqlite_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from threading import Event
        import cmd_workflow as cli

        self.policy["mechanical_paths"] = ["code.py"]
        self.commit_policy()
        base = self.git("rev-parse", "HEAD", cwd=self.root)
        dbfile = Path(self.env["ORQUESTA_DATA"]) / ledger.DB_NAME
        for mutation in ("empty-commit", "worktree-edit", "unchanged"):
            with self.subTest(mutation=mutation), patch.dict(os.environ, self.env):
                write_file(self.root / "code.py", "ANSWER = 42\n")
                event = json.dumps({"cwd": str(self.root), "session_id": mutation})
                context = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
                task = context.split()[6].strip(".")
                self.payload("route", "--task", task, "--base", base, "--kind", "mechanical", "--json")
                verified = self.payload("verify", "--task", task, "--json")
                self.assertEqual(verified["status"], "pass")
                row = ledger.active_task("claude", mutation)
                waiting = Event()
                connect = ledger.connect

                @contextmanager
                def observe_lock():
                    with connect() as db:
                        db.set_trace_callback(lambda sql: waiting.set() if sql == "BEGIN IMMEDIATE" else None)
                        yield db

                with ThreadPoolExecutor(max_workers=1) as workers, patch.object(ledger, "connect", observe_lock):
                    with closing(sqlite3.connect(str(dbfile))) as writer, writer:
                        writer.execute("BEGIN IMMEDIATE")
                        stop = workers.submit(cli.close_native, row, "stop", None)
                        self.assertTrue(waiting.wait(10), "stop hook did not reach the occupied write lock")
                        if mutation == "empty-commit":
                            self.git("commit", "--allow-empty", "-qm", "Advance only HEAD", cwd=self.root)
                        elif mutation == "worktree-edit":
                            write_file(self.root / "code.py", "ANSWER = 43\n")
                    stop.result(timeout=10)

                expected = "accepted" if mutation == "unchanged" else "unverified"
                self.assertEqual(ledger.get_task(task, "claude")["status"], expected)
                with closing(sqlite3.connect(str(dbfile))) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM attempts WHERE task=? AND role='session'",
                                                (task,)).fetchone()[0], 1)

    def test_new_blocking_review_revokes_only_its_own_task_and_content(self):
        write_file(self.root / "code.py", "ANSWER = 42\n")
        tasks = {}
        old_receipt = Path(self.tmp) / "earlier-receipt"
        for session in ("first", "other"):
            event = json.dumps({"cwd": str(self.root), "session_id": session})
            context = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
            task = context.split()[6].strip(".")
            self.payload("route", "--task", task, "--json")
            output = ["--output", str(old_receipt)] if session == "first" else []
            self.call("review", "--task", task, "--brief", "-", *output, input=session)
            self.assertEqual(self.payload("verify", "--task", task, "--json")["status"], "pass")
            tasks[session] = (task, event)
        first = tasks["first"][0]
        self.call("review", "--task", first, "--brief", "-", input="first", env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)
        for _, event in tasks.values():
            self.call("track", "stop", input=event)
        states = {r["id"]: r["status"] for r in self.payload("metrics", "report", "--json")["tasks"]}
        self.assertEqual([states[tasks[key][0]] for key in ("first", "other")], ["unverified", "accepted"])
        stale = self.payload("verify", "--review-receipt", str(old_receipt), "--json", status=1)
        self.assertEqual(next(i["status"] for i in stale["checks"] if i["id"] == "independent-review"), "pending")

    def test_reused_review_depends_on_issuer_and_consumer(self):
        write_file(self.root / "code.py", "ANSWER = 42\n")
        tasks = {}
        for name in ("issuer", "consumer", "observer"):
            event = json.dumps({"cwd": str(self.root), "session_id": name})
            context = self.payload("track", "prompt", input=event)["hookSpecificOutput"]["additionalContext"]
            task = context.split()[6].strip(".")
            self.payload("route", "--task", task, "--json")
            tasks[name] = task, event
        issuer = tasks["issuer"][0]
        consumer = tasks["consumer"][0]
        observer, stop_event = tasks["observer"]
        receipt = str(Path(self.tmp) / "issuer-receipt")
        self.call("review", "--task", issuer, "--output", receipt, "--brief", "-", input="issuer")
        verify = ["verify", "--task", consumer, "--review-receipt", receipt, "--json"]
        self.assertEqual(self.payload(*verify)["status"], "pass")
        self.assertEqual(self.payload("verify", "--task", observer, "--review-receipt", receipt, "--json")["status"], "pass")
        self.call("review", "--task", issuer, "--brief", "-", input="issuer",
                  env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)
        self.call("track", "stop", input=stop_event)
        states = {r["id"]: r["status"] for r in self.payload("metrics", "report", "--json")["tasks"]}
        self.assertEqual(states[observer], "unverified")
        self.assertEqual(self.payload(*verify, status=1)["status"], "pending")
        self.call("review", "--task", issuer, "--output", receipt, "--brief", "-", input="issuer")
        self.assertEqual(self.payload(*verify)["status"], "pass")
        self.call("review", "--task", consumer, "--brief", "-", input="consumer",
                  env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)
        self.assertEqual(self.payload(*verify, status=1)["status"], "pending")
        self.git("commit", "-qam", "answer", cwd=self.root)
        checkout = Path(self.tmp) / "fresh-ci"
        self.git("worktree", "add", "--detach", str(checkout), "HEAD", cwd=self.root)
        ci = self.run_orquesta("verify", "--ci", "--base", self.start, "--review-receipt", receipt, "--json", cwd=checkout)
        self.assertEqual(ci.returncode, 0, ci.stdout + ci.stderr)
        self.assertEqual(json.loads(ci.stdout)["status"], "pass")

    def test_observed_git_whitespace_failure_revokes_an_existing_check_generation(self):
        import orquesta_policy as policy
        self.git("config", "core.whitespace", "-trailing-space", cwd=self.root)
        write_file(self.root / "code.py", "ANSWER = 42  \n")
        current = policy.snapshot(self.root, self.start, self.policy)
        passed = policy.check_change(self.root, current, self.policy, "logic", require_review=False)
        self.assertEqual(passed["status"], "pass")
        self.git("config", "core.whitespace", "trailing-space", cwd=self.root)
        failed = policy.check_change(self.root, current, self.policy, "logic", require_review=False)
        self.assertEqual(next(i["status"] for i in failed["checks"] if i["id"] == "git-diff"), "fail")
        self.assertEqual(policy.invalidated_checks(self.root, passed["check_generations"]), ["gate:git-diff"])

    def test_performance_gate_runs_the_same_benchmark_against_base(self):
        self.policy["performance_paths"] = ["code.py"]
        self.policy["benchmarks"] = [{
            "id": "cpu", "paths": ["code.py"], "command": ["python", "-c", "import code; print(code.ANSWER)"],
            "max_ratio": 1.05,
        }]
        write_file(self.root / "code.py", "ANSWER = 40\n")
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.call("review", "--brief", "-", input="Set the answer")
        report = self.payload("verify", "--json")
        self.assertEqual(report["risk"], "critical")
        benchmark, = (item for item in report["checks"] if item["id"] == "cpu")
        self.assertEqual((benchmark["before"], benchmark["after"]), (40.0, 42.0))
        write_file(self.root / "code.py", "ANSWER = 43\n")
        report = self.payload("verify", "--json", status=1)
        self.assertEqual(next(item for item in report["checks"] if item["id"] == "cpu")["status"], "fail")

    def default_threshold(self, **limits):
        del self.policy["review_threshold"]
        if limits:
            self.policy["review_threshold"] = limits
        self.commit_policy()

    def review_row(self, report):
        return [item["status"] for item in report["checks"] if item["id"] == "independent-review"]

    def test_small_logic_change_verifies_without_review_up_to_both_limits(self):
        self.passing_check()
        self.default_threshold()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        write_file(self.root / "new.py", "A = 1\n" * 28)
        report = self.payload("verify", "--risk", "logic", "--json")
        self.assertEqual((report["status"], self.review_row(report)), ("pass", []))
        self.assertEqual(report["review"], {"required": False, "reason": "small change: 2 files, 30 lines"})
        self.assertIn("Independent review not required: small change (2 files, 30 lines)",
                      self.call("verify", "--risk", "logic").stdout)

        for name, files in (("lines", {"new.py": "A = 1\n" * 29}),
                            ("files", {"new.py": "A = 1\n", "third.py": "B = 1\n"}),
                            ("binary", {"new.py": "\0"})):
            with self.subTest(over=name):
                for path, content in files.items():
                    write_file(self.root / path, content)
                report = self.payload("verify", "--risk", "logic", "--json", status=1)
                self.assertEqual(self.review_row(report), ["pending"])
                self.assertNotIn("review", report)
                (self.root / "third.py").unlink(missing_ok=True)

    def test_critical_and_zero_threshold_always_require_review(self):
        self.default_threshold()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.assertEqual(self.review_row(self.payload("verify", "--risk", "critical", "--json", status=1)), ["pending"])
        self.assertEqual(self.payload("verify", "--risk", "logic", "--json")["status"], "pass")
        self.policy["review_threshold"] = {"files": 0, "lines": 0}
        write_file(self.root / "code.py", "ANSWER = 0\n")
        self.commit_policy()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.assertEqual(self.review_row(self.payload("verify", "--risk", "logic", "--json", status=1)), ["pending"])

    def test_blocking_review_of_a_small_change_still_blocks(self):
        self.default_threshold()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        receipt = str(Path(self.tmp) / "clean-receipt")
        task, _ = self.prompt_task("small")
        self.call("review", "--task", task, "--output", receipt, "--brief", "-", input="Set the answer")
        self.assertEqual(self.review_row(self.payload("verify", "--task", task, "--json")), ["pass"])
        self.call("review", "--task", task, "--brief", "-", input="Set the answer",
                  env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)
        self.assertEqual(self.review_row(self.payload("verify", "--task", task, "--json", status=1)), ["fail"])
        stale = self.payload("verify", "--task", task, "--review-receipt", receipt, "--json", status=1)
        self.assertEqual(self.review_row(stale), ["pending"])

    def test_invalid_review_threshold_is_rejected(self):
        import orquesta_policy as policy
        for value in (1, None, {"files": -1}, {"lines": 1.5}, {"files": True}, {"other": 1}):
            with self.subTest(value=value), self.assertRaisesRegex(WorkflowError, "review_threshold"):
                policy.validate_policy({"version": 1, "review_threshold": value})

    def test_run_skips_the_managed_review_only_for_a_small_change(self):
        self.default_threshold()
        result = self.payload("run", "--json", input="Fix it")
        report = result["verification"]
        self.assertEqual((result["status"], report["review"]["required"]), ("accepted", False))
        self.assertEqual(len(self.fake_calls("claude")), 1)
        self.assertFalse((self.root / ".git" / "orquesta" / "review.json").exists())
        self.assertEqual(result["changes"], {
            "files": [{"path": "code.py", "insertions": 1, "deletions": 1}], "insertions": 1, "deletions": 1,
        })

        write_file(self.root / "code.py", "ANSWER = 0\n")
        write_file(self.root / "extra.py", "A = 1\n" * 40)
        output = self.call("run", input="Fix it").stdout.replace("\r\n", "\n")
        self.assertEqual(len(self.fake_calls("claude")), 3)
        self.assertIn(" code.py | 2 +-\n extra.py | 40 " + "+" * 20 + "\n"
                      " 2 files changed, 41 insertions(+), 1 deletion(-)\n", output)

    def test_findings_require_a_review_of_the_task_whatever_its_size(self):
        self.default_threshold()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        task, _ = self.prompt_task("findings")
        self.call("review", "--task", task, "--brief", "-", input="Set the answer",
                  env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)
        write_file(self.root / "code.py", "\nANSWER = 42\n")
        report = self.payload("verify", "--task", task, "--risk", "logic", "--json", status=1)
        self.assertEqual(self.review_row(report), ["pending"])
        self.assertNotIn("review", report)
        self.call("review", "--task", task, "--brief", "-", input="Set the answer")
        self.assertEqual(self.review_row(self.payload("verify", "--task", task, "--json")), ["pass"])
        write_file(self.root / "code.py", "ANSWER = 42\nOTHER = 1\n")
        self.assertEqual(self.review_row(self.payload("verify", "--task", task, "--json", status=1)), ["pending"])
        self.assertEqual(self.payload("verify", "--risk", "logic", "--json")["status"], "pass")

    def blocked_review(self, task):
        self.call("review", "--task", task, "--brief", "-", input="Set the answer",
                  env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"}, status=1)

    def test_findings_require_a_review_of_later_tasks_in_the_same_worktree(self):
        self.default_threshold()
        write_file(self.root / "code.py", "ANSWER = 42\n")
        first, _ = self.prompt_task("blocked")
        self.blocked_review(first)
        write_file(self.root / "code.py", "\nANSWER = 42\n")
        second, _ = self.prompt_task("fix")
        for args in (("--task", second), ()):
            with self.subTest(args=args):
                report = self.payload("verify", *args, "--risk", "logic", "--json", status=1)
                self.assertEqual(self.review_row(report), ["pending"])
        self.assertIn("Independent review required: an earlier review in this worktree found blocking issues",
                      self.call("verify", "--task", second, "--risk", "logic", status=1).stdout)

        self.call("review", "--task", second, "--brief", "-", input="Set the answer")
        write_file(self.root / "code.py", "ANSWER = 42\nOTHER = 1\n")
        third, _ = self.prompt_task("after-pass")
        self.assertEqual(self.payload("verify", "--task", third, "--risk", "logic", "--json")["status"], "pass")
        self.assertEqual(self.payload("verify", "--risk", "logic", "--json")["status"], "pass")

        self.blocked_review(first)
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.assertEqual(self.review_row(self.payload("verify", "--risk", "logic", "--json", status=1)), ["pending"])

    def test_findings_stay_with_the_tree_where_the_review_blocked(self):
        self.default_threshold()
        other = Path(self.tmp) / "moved"
        self.git("worktree", "add", "-q", str(other), cwd=self.root)
        write_file(self.root / "code.py", "ANSWER = 42\n")
        task, _ = self.prompt_task("blocked")
        self.blocked_review(task)
        moved = self.run_orquesta("route", "--task", task, "--kind", "logic", cwd=other)
        self.assertEqual(moved.returncode, 0, moved.stdout + moved.stderr)
        write_file(self.root / "code.py", "\nANSWER = 42\n")
        self.assertEqual(self.review_row(self.payload("verify", "--risk", "logic", "--json", status=1)), ["pending"])

    def test_findings_in_another_worktree_do_not_require_a_review(self):
        self.default_threshold()
        other = Path(self.tmp) / "other"
        self.git("worktree", "add", "-q", str(other), cwd=self.root)
        write_file(other / "code.py", "ANSWER = 42\n")
        task, _ = self.prompt_task("main")
        result = self.run_orquesta("review", "--task", task, "--brief", "-", cwd=other, input="Set the answer",
                                   env_extra={"ORQUESTA_TEST_REVIEW_BLOCK": "1"})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.assertEqual(self.payload("verify", "--risk", "logic", "--json")["status"], "pass")
        result = self.run_orquesta("verify", "--risk", "logic", "--json", cwd=other)
        self.assertEqual(self.review_row(json.loads(result.stdout)), ["fail"])
        write_file(other / "code.py", "\nANSWER = 42\n")
        result = self.run_orquesta("verify", "--risk", "logic", "--json", cwd=other)
        self.assertEqual(self.review_row(json.loads(result.stdout)), ["pending"])

    def test_run_reviews_a_small_retry_of_a_blocked_change(self):
        self.default_threshold()
        large = write_file(Path(self.tmp) / "large.py", "ANSWER = 42\n" + "A = 1\n" * 40)
        small = write_file(Path(self.tmp) / "small.py", "ANSWER = 42\n")
        result = self.payload("run", "--retries", "1", "--json", input="Fix it", status=1, env_extra={
            "ORQUESTA_TEST_REVIEW_BLOCK": "1", "ORQUESTA_TEST_FAIL_FIRST": "1",
            "ORQUESTA_TEST_EDIT": str(self.root / "code.py"),
            "ORQUESTA_TEST_BROKEN": str(large), "ORQUESTA_TEST_FIXED": str(small),
        })
        self.assertEqual(self.review_row(result["verification"]), ["fail"])
        self.assertEqual(result["changes"]["insertions"], 1)
        self.assertEqual(len(self.fake_calls("claude")), 4)

    def test_submodules_and_binary_files_are_over_the_threshold(self):
        import orquesta_policy as policy
        root = self.root.resolve()
        module = root / "sub"
        module.mkdir()
        self.git("init", "-q", cwd=module)

        def advance(message):
            self.git("commit", "-q", "--allow-empty", "-m", message, cwd=module)

        def assert_over(path):
            with self.patched_environ():
                base = policy.base_commit(root, None)
                changes = policy.change_summary(root, policy.snapshot(root, base, self.policy))
                self.assertEqual([(row["path"], row["insertions"]) for row in changes["files"]], [(path, None)])
                self.assertIsNone(policy.small_change(changes, {}))

        def commit(message):
            self.git("commit", "-qm", message, cwd=self.root)

        advance("first")
        self.git("add", "sub", cwd=self.root)
        assert_over("sub")
        commit("add submodule")
        advance("second")
        assert_over("sub")
        self.git("add", "sub", cwd=self.root)
        commit("change submodule")
        self.git("rm", "-qf", "--cached", "sub", cwd=self.root)
        remove_tree(module)
        assert_over("sub")
        commit("delete submodule")
        (root / "data.bin").write_bytes(b"\0one")
        self.git("add", "data.bin", cwd=self.root)
        commit("add binary")
        (root / "data.bin").write_bytes(b"\0two")
        assert_over("data.bin")

    def test_verify_records_the_route_of_an_unrouted_task_and_it_ends_accepted(self):
        self.default_threshold()
        task, hook = self.prompt_task("fast-path")
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.assertEqual(self.payload("verify", "--task", task, "--risk", "logic", "--json")["status"], "pass")
        self.call("track", "stop", input=hook)
        row = self.report_task(task)
        self.assertEqual((row["status"], row["kind"], row["route"]["kind"]), ("accepted", "logic", "logic"))
        selected = row["route"]["selected"]
        self.assertEqual((selected["strategy"], selected["implement"]["model"]), ("direct", None))
        other, _ = self.prompt_task("routed-by-command")
        routed = self.payload("route", "--task", other, "--kind", "logic", "--json")
        self.assertEqual(routed["selected"]["strategy"], "delegate")
        self.assertNotEqual(selected["signature"], routed["selected"]["signature"])

    def test_run_after_a_session_route_plans_a_managed_implementer(self):
        self.default_threshold()
        task, _ = self.prompt_task("session-then-run")
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.payload("verify", "--task", task, "--risk", "logic", "--json")
        result = self.payload("run", "--task", task, "--json", input="Fix it")
        self.assertEqual(result["route"]["selected"]["strategy"], "delegate")
        self.assertIsNotNone(result["route"]["selected"]["implement"]["model"])

    def prompt_task(self, session, **extra):
        hook = json.dumps({"cwd": str(self.root), "session_id": session, "stop_hook_active": True, **extra})
        context = self.payload("track", "prompt", input=hook)["hookSpecificOutput"]["additionalContext"]
        return context.split()[6].strip("."), hook

    def report_task(self, task):
        return next(row for row in self.payload("metrics", "report", "--json")["tasks"] if row["id"] == task)

    def usage_line(self, request, input_tokens):
        return json.dumps({"type": "assistant", "requestId": request, "message": {
            "model": "opus", "usage": {"input_tokens": input_tokens, "output_tokens": 1,
                                       "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
        }})

    def run_with_hooks(self, task, hook, *events, transcript=None, later=None):
        snapshot = Path(self.tmp) / "during-run.json"
        spec = {"events": events, "payload": hook, "snapshot": str(snapshot), "later": later,
                "transcript": str(transcript),
                "command": [sys.executable, str(Path(self.plugin_root) / "lib" / "orquesta_main.py"), "track"]}
        write_file(self.root / "code.py", "ANSWER = 0\n")
        result = self.payload("run", "--task", task, "--json", "--brief", "-", input="Set the answer to 42",
                              env_extra={"ORQUESTA_TEST_HOOKS": json.dumps(spec)})
        during = {row[0]: tuple(row[1:]) for row in json.loads(snapshot.read_text(encoding="utf-8"))}
        return result, during

    def test_stop_during_a_background_run_closes_the_task_after_its_verification(self):
        transcript = Path(self.tmp) / "background.jsonl"
        write_file(transcript, "")
        task, hook = self.prompt_task("background", transcript_path=str(transcript))
        write_file(transcript, self.usage_line("before-stop", 10) + "\n")
        result, during = self.run_with_hooks(task, hook, "stop", transcript=transcript,
                                             later=self.usage_line("after-stop", 500))
        self.assertEqual(during[task], ("stopping", None, "background"))
        self.assertEqual(result["status"], "accepted")
        row = self.report_task(task)
        self.assertEqual((row["status"], row["checks"]), ("accepted", 1))
        self.assertIsNotNone(row["ended"])
        session, = (item for item in row["attempts"] if item["role"] == "session")
        self.assertEqual((session["status"], session["usage"]["input"]), ("stop", 10))

    def test_stop_during_verify_closes_the_task_after_its_check(self):
        hooks = Path(self.tmp) / "stop-hook.json"
        task, hook = self.prompt_task("verifying")
        write_file(hooks, json.dumps({"payload": hook, "command": [
            sys.executable, str(Path(self.plugin_root) / "lib" / "orquesta_main.py"), "track", "stop"]}))
        stop = ("import json, subprocess, sys; spec = json.load(open(sys.argv[1])); "
                "subprocess.run(spec['command'], input=spec['payload'], check=True, capture_output=True, text=True)")
        self.policy["mechanical_paths"] = ["code.py"]
        self.policy["checks"][0]["command"] = ["python", "-c", stop + "; import code; assert code.ANSWER == 42",
                                               str(hooks)]
        self.commit_policy()
        self.payload("route", "--task", task, "--kind", "mechanical", "--json")
        write_file(self.root / "code.py", "ANSWER = 42\n")
        self.assertEqual(self.payload("verify", "--task", task, "--json")["status"], "pass")
        row = self.report_task(task)
        self.assertEqual((row["status"], row["checks"]), ("accepted", 1))
        self.assertIsNotNone(row["ended"])

    def test_later_prompt_or_session_end_closes_a_busy_task_when_its_run_ends(self):
        for events, expected in ((("stop", "prompt"), "accepted"), (("prompt",), "abandoned"),
                                 (("interrupt",), "abandoned")):
            with self.subTest(events=events):
                session = "-".join(events)
                task, hook = self.prompt_task(session)
                result, during = self.run_with_hooks(task, hook, *events)
                self.assertEqual(during.pop(task), ("stopping", None, session))
                new_turns = [state for state in during.values() if state == ("open", None, session)]
                self.assertEqual(len(new_turns), int("prompt" in events))
                self.assertEqual(result["status"], "accepted")
                row = self.report_task(task)
                self.assertEqual((row["status"], row["checks"]), (expected, 1))
                self.assertEqual(sum(item["role"] == "session" for item in row["attempts"]), 1)

    def test_stop_outside_the_capacity_lease_keeps_a_managed_task(self):
        import cmd_workflow as cli
        import orquesta_policy as policy
        brief = Path(self.tmp) / "brief"
        write_file(brief, "Set the answer to 42.")
        cases = (
            ("run", ledger, "record_check", 0, "accepted"),
            ("review", policy, "check_change", 42, "unverified"),
            ("review", ledger, "publish_verification", 42, "unverified"),
            ("review", policy, "check_change", 41, "unverified"),
        )
        for index, (command, module, name, answer, expected) in enumerate(cases):
            with self.subTest(command=command, boundary=name, answer=answer), self.patched_environ():
                write_file(self.root / "code.py", f"ANSWER = {answer}\n")
                task, hook = self.prompt_task(f"boundary-{index}")
                self.payload("route", "--task", task, "--json")
                original = getattr(module, name)
                during = []

                def stop_first(*params, **options):
                    self.call("track", "stop", input=hook)
                    during.append(ledger.get_task(task, "claude")["status"])
                    return original(*params, **options)

                args = cli.parser_for(command).parse_args(["--task", task, "--brief", str(brief), "--json"])
                handler = cli.run_command if command == "run" else cli.review_command
                params = (args, self.root, cli.workflow.identity(self.root), self.start, self.policy,
                          ledger.get_task(task, "claude"))
                with patch.object(module, name, stop_first), patch.object(cli, "print_json"):
                    if answer == 41:
                        with self.assertRaisesRegex(WorkflowError, "Checks failed"):
                            handler(*params)
                    else:
                        self.assertEqual(handler(*params), 0)
                self.assertEqual(during[0], "stopping")
                self.assertEqual(ledger.get_task(task, "claude")["status"], expected)

    def test_any_later_hook_closes_a_task_whose_run_was_killed(self):
        dbfile = Path(self.env["ORQUESTA_DATA"]) / "workflows.sqlite3"
        for event in ("start", "prompt", "stop", "interrupt"):
            with self.subTest(event=event), self.patched_environ():
                task, hook = self.prompt_task(f"killed-{event}")
                self.payload("route", "--task", task, "--json")
                with ledger.reserve(event, 1, 1, 60, task=task):
                    self.call("track", "stop", input=hook)
                    self.call("track", event, input=hook)
                    self.assertEqual(ledger.get_task(task, "claude")["status"], "stopping")
                    with closing(sqlite3.connect(str(dbfile))) as db, db:
                        db.execute("UPDATE leases SET expires=0")
                    self.call("track", event, input=hook)
                    row = ledger.get_task(task, "claude")
                    self.assertEqual(row["status"], "unverified")
                    self.assertIsNotNone(row["ended"])

    def test_a_task_closed_before_the_operation_takes_its_lease_stops_before_any_work(self):
        import cmd_workflow as cli
        brief = Path(self.tmp) / "brief"
        write_file(brief, "Set the answer to 42.")
        for command in ("run", "review"):
            with self.subTest(command=command), self.patched_environ():
                write_file(self.root / "code.py", "ANSWER = 42\n")
                task, hook = self.prompt_task(f"closed-{command}")
                self.payload("route", "--task", task, "--json")
                attached = ledger.get_task(task, "claude")
                self.call("track", "stop", input=hook)
                args = cli.parser_for(command).parse_args(["--task", task, "--brief", str(brief), "--json"])
                handler = cli.run_command if command == "run" else cli.review_command
                with self.assertRaisesRegex(WorkflowError, "The task has ended"):
                    handler(args, self.root, cli.workflow.identity(self.root), self.start, self.policy, attached)
        self.assertFalse(self.fake_calls("claude"))

    def test_a_hook_from_another_session_closes_a_task_whose_run_was_killed(self):
        dbfile = Path(self.env["ORQUESTA_DATA"]) / "workflows.sqlite3"
        with self.patched_environ():
            task, hook = self.prompt_task("ended-session")
            self.payload("route", "--task", task, "--json")
            with ledger.reserve("killed", 1, 1, 60, task=task):
                self.call("track", "interrupt", input=hook)
                self.assertEqual(ledger.get_task(task, "claude")["status"], "stopping")
                with closing(sqlite3.connect(str(dbfile))) as db, db:
                    db.execute("UPDATE leases SET expires=0")
                self.prompt_task("other-session")
            row = ledger.get_task(task, "claude")
            self.assertEqual(row["status"], "abandoned")
            self.assertIsNotNone(row["ended"])

    def test_stopping_task_is_unfinished_and_takes_no_new_work(self):
        import cmd_workflow as cli
        with self.patched_environ():
            routed, routed_hook = self.prompt_task("routed")
            self.payload("route", "--task", routed, "--json")
            prompted, prompted_hook = self.prompt_task("prompted")
            idle, idle_hook = self.prompt_task("idle")
            with ledger.reserve("first", 1, 1, 60, task=routed), ledger.reserve("second", 1, 1, 60, task=prompted):
                for hook in (routed_hook, prompted_hook, idle_hook):
                    self.call("track", "stop", input=hook)
                report = self.payload("metrics", "report", "--json")
                self.assertEqual((report["workflow"]["open"], report["workflow"]["completed"]), (1, 0))
                self.assertEqual((report["prompts"]["open"], report["prompts"]["answered"]), (1, 1))
                self.assertEqual(router.history(cli.workflow.identity(self.root), "logic"), {})
                self.assertIsNone(ledger.active_task("claude", "routed"))
                self.assertIn("The task has ended", self.call("route", "--task", routed, status=1).stderr)
                cli.settle(task=routed)
                self.assertEqual(ledger.get_task(routed, "claude")["status"], "stopping")
            cli.settle(task=routed)
            self.assertEqual(ledger.get_task(routed, "claude")["status"], "unverified")

    def test_older_builds_can_still_write_leases_next_to_task_links(self):
        dbfile = Path(self.env["ORQUESTA_DATA"]) / "workflows.sqlite3"
        dbfile.parent.mkdir()
        with closing(sqlite3.connect(str(dbfile))) as db, db:
            db.execute("""CREATE TABLE leases (id TEXT PRIMARY KEY, account TEXT NOT NULL, slots INTEGER NOT NULL,
                          expires REAL NOT NULL, worktree TEXT)""")
        with self.patched_environ():
            task = ledger.start_task("claude", "repo", self.root, "logic")
            with ledger.reserve("newer", 1, 1, 60, task=task), closing(sqlite3.connect(str(dbfile))) as db, db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("INSERT INTO leases VALUES (?, ?, ?, ?, ?)", ("older", "older", 1, 0, None))
                self.assertEqual(db.execute("SELECT task FROM lease_tasks").fetchall(), [(task,)])
                db.execute("DELETE FROM leases")
                self.assertEqual(db.execute("SELECT task FROM lease_tasks").fetchall(), [])

    def test_benchmark_requires_held_out_cases_and_measured_savings(self):
        pairs = [{
            "trial": str(index), "case": f"case-{index}", "provider": "claude", "kind": "logic", "split": "holdout",
            "base": "a" * 40, "brief_hash": "b" * 64, "budget_seconds": 60,
            "baseline": {"accepted": index != 0, "tokens": 200, "usd": 2, "seconds": 15,
                         "first_pass": True, "escaped_defects": int(index == 0)},
            "workflow": {"accepted": True, "tokens": 100, "usd": 1, "seconds": 10,
                         "first_pass": True, "escaped_defects": 0},
        } for index in range(5)]
        self.assertFalse(compare(pairs[:1], "claude")[0]["qualifies"])
        self.assertTrue(compare(pairs, "claude")[0]["qualifies"])
        pairs[-1]["workflow"]["usd"] = None
        self.assertFalse(compare(pairs, "claude")[0]["qualifies"])
