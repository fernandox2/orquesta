import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest import skipUnless

from support import IS_WINDOWS, PLUGIN, OrquestaTestCase, find_shell, wait_until, write_file

import orquesta_ledger as ledger
import orquesta_policy as policy
from orquesta_cuenta import instalar_explore, route_enabled, sincronizar_copia_estable, trial_arm


class SessionStartTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.copy_plugin(commands=True)
        self.source = Path(self.plugin_root)
        plugin = Path(PLUGIN)
        for part in ("agents", "extras", "shell"):
            shutil.copytree(plugin / part, self.source / part)
        self.rules = plugin / "rules.md"
        shutil.copy2(self.rules, self.source / self.rules.name)
        self.account = Path(self.home) / ".claude-test account"
        self.account.mkdir()
        self.marker = self.account / "orquesta-levels"
        write_file(self.marker, "legacy\n")
        self.env["CLAUDE_CONFIG_DIR"] = str(self.account)
        self.env["ORQUESTA_SHELL_RC"] = str(Path(self.home) / ".zshrc")
        self.cwd = Path(self.tmp) / "project with spaces"
        self.cwd.mkdir()
        self.fake(
            "session_probe",
            '''
            import time
            time.sleep(2.5)
            with open(LOG + ".finished", "a", encoding="utf-8") as handle:
                handle.write(ARGV[0] + "\\n")
            ''',
        )
        suffix = ".cmd" if IS_WINDOWS else ""
        for command in ("clean", "memory"):
            write_file(
                self.source / "lib" / ("cmd_" + command + ".py"),
                "import subprocess\n"
                "def main(argv):\n"
                f"    return subprocess.call([{str(Path(self.bin) / ('session_probe' + suffix))!r}, {command!r}, *argv])\n",
            )
        self.finished = Path(self.calls_dir) / "session_probe.jsonl.finished"

    def start(self, source="startup", cwd=None, session=None, **options):
        cwd = self.cwd if cwd is None else cwd
        entry = {"source": source, "cwd": str(cwd), **({"session_id": session} if session else {})}
        result = self.run_orquesta("hook", "session-start", input=json.dumps(entry), **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def context(self, result):
        context = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(context["hookEventName"], "SessionStart")
        self.assertTrue(0 < len(context["additionalContext"]) < 10000)
        return context["additionalContext"]

    def test_non_startup_sources(self):
        rules = self.rules.read_text(encoding="utf-8").strip()
        for source in ("clear", "compact"):
            with self.subTest(source=source):
                self.assertEqual(self.context(self.start(source)), rules)
        for source in ("resume", "unknown"):
            with self.subTest(source=source):
                self.assertEqual(self.start(source).stdout, "")
        self.assertFalse(self.fake_calls("session_probe"))

    def test_retired_mode_only_announces_the_migration_once(self):
        self.git("init", "-q", cwd=self.cwd)
        for args in (("orquesta.mode", "mixed"), ("--global", "orquesta.modo", "Mixto")):
            with self.subTest(args=args):
                (self.account / "orquesta-provider-migration").unlink(missing_ok=True)
                self.git("config", *args, cwd=self.cwd)
                self.assertEqual(self.context(self.start("clear")), self.rules.read_text().strip())
                self.assertIn("Orquesta 3 uses Claude models", self.context(self.start()))
                self.assertNotIn("Orquesta 3 uses Claude models", self.context(self.start()))
                self.git("config", *args[:-2], "--unset-all", args[-2], cwd=self.cwd)
        self.wait_for_probes(4)

    def wait_for_probes(self, count):
        self.assertTrue(wait_until(lambda: len(self.fake_calls("session_probe")) == count))
        self.assertTrue(wait_until(
            lambda: self.finished.exists() and len(self.finished.read_text(encoding="utf-8").splitlines()) == count
        ))

    def output(self, source="startup"):
        stdout = self.start(source).stdout
        return json.loads(stdout) if stdout else {}

    def test_new_account_only_measures_and_is_told_once(self):
        self.marker.unlink()
        self.assertEqual(self.output("clear"), {})
        self.assertFalse(self.marker.exists())
        first = self.output()
        self.assertEqual(list(first), ["systemMessage"])
        self.assertTrue(first["systemMessage"].startswith("Orquesta is measuring usage only."))
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "default\n")
        self.assertEqual(self.output(), {})
        self.wait_for_probes(2)

    def test_new_account_with_routing_on_gets_no_notice(self):
        self.marker.unlink()
        self.git("config", "--global", "orquesta.route", "true")
        self.assertEqual(self.context(self.start()), self.rules.read_text(encoding="utf-8").strip())
        self.assertNotIn("systemMessage", self.output())
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "default\n")
        self.wait_for_probes(2)

    def test_account_with_a_stable_copy_stays_legacy_and_is_told_once(self):
        self.marker.unlink()
        sincronizar_copia_estable(self.source, self.account, True)
        rules = self.rules.read_text(encoding="utf-8").strip()
        self.assertEqual(self.context(self.start("clear")), rules)
        first = self.output()
        self.assertEqual(first["hookSpecificOutput"]["additionalContext"], rules)
        self.assertTrue(first["systemMessage"].startswith("Orquesta 3.1 makes routing"))
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "legacy\n")
        self.assertNotIn("systemMessage", self.output())
        self.wait_for_probes(2)

    def test_startup_installs_no_stable_copy_that_configure_did_not(self):
        self.marker.unlink()
        write_file(self.account / "orquesta" / "estado.json", "{}")
        self.assertEqual(self.output()["systemMessage"][:33], "Orquesta is measuring usage only.")
        self.assertEqual([path.name for path in (self.account / "orquesta").iterdir()], ["estado.json"])
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "default\n")
        self.wait_for_probes(1)

    def test_route_config_overrides_the_account_level(self):
        self.git("init", "-q", cwd=self.cwd)
        rules = self.rules.read_text(encoding="utf-8").strip()
        for level, value, expected in (
            ("legacy", "false", False), ("default", "true", True), ("default", "yes", True),
            ("legacy", "invalid", True), ("default", "invalid", False),
        ):
            for scope in ("--global", "--local"):
                with self.subTest(level=level, value=value, scope=scope):
                    write_file(self.marker, level + "\n")
                    self.git("config", scope, "orquesta.route", value, cwd=self.cwd)
                    stdout = self.start("clear").stdout
                    self.git("config", scope, "--unset", "orquesta.route", cwd=self.cwd)
                    context = json.loads(stdout)["hookSpecificOutput"]["additionalContext"] if stdout else ""
                    self.assertEqual(context, rules if expected else "")

    def test_trial_arm_is_stable_and_covers_both_arms(self):
        arms = [trial_arm(f"session-{index}") for index in range(40)]
        self.assertEqual(arms, [trial_arm(f"session-{index}") for index in range(40)])
        self.assertEqual(set(arms), {"on", "off"})
        digest = hashlib.sha256(b"session-0").digest()[0]
        self.assertEqual(trial_arm("session-0"), "on" if digest % 2 == 0 else "off")

    def test_trial_turns_routing_off_for_half_of_the_sessions_only_where_it_is_on(self):
        self.git("init", "-q", cwd=self.cwd)
        rules = self.rules.read_text(encoding="utf-8").strip()
        on = next(f"s{index}" for index in range(100) if trial_arm(f"s{index}") == "on")
        off = next(f"s{index}" for index in range(100) if trial_arm(f"s{index}") == "off")
        self.git("config", "--global", "orquesta.route", "true")
        self.git("config", "--global", "orquesta.trial", "true")
        self.assertEqual(self.context(self.start("clear", session=on)), rules)
        self.assertEqual(self.start("clear", session=off).stdout, "")
        self.assertEqual(self.context(self.start("clear")), rules)
        self.git("config", "--global", "orquesta.route", "false")
        self.assertEqual(self.start("clear", session=on).stdout, "")
        self.assertEqual(self.start("clear", session=off).stdout, "")

    def test_route_enabled_applies_the_trial_per_session(self):
        self.git("init", "-q", cwd=self.cwd)
        self.git("config", "--global", "orquesta.trial", "true")
        on = next(f"s{index}" for index in range(100) if trial_arm(f"s{index}") == "on")
        off = next(f"s{index}" for index in range(100) if trial_arm(f"s{index}") == "off")
        previous = dict(os.environ)
        os.environ.update(self.env)
        try:
            cwd, account = str(self.cwd), str(self.account)
            self.assertTrue(route_enabled(cwd, account, on))
            self.assertFalse(route_enabled(cwd, account, off))
            self.assertTrue(route_enabled(cwd, account))
            self.assertTrue(route_enabled(cwd, account, ""))
            self.git("config", "--global", "orquesta.route", "false")
            self.assertFalse(route_enabled(cwd, account, on))
        finally:
            os.environ.clear()
            os.environ.update(previous)

    def test_provider_notice_survives_without_rules(self):
        write_file(self.marker, "default\n")
        self.git("config", "--global", "orquesta.mode", "mixed")
        context = self.context(self.start())
        self.assertEqual(context, "Orquesta 3 uses Claude models in this plugin. "
                                  "Install Orquesta for Codex for Codex work.")
        self.wait_for_probes(1)

    def test_startup_launches_detached_cleanup_and_links_only_configured_memory(self):
        def run_detached(probes, completed):
            self.assertEqual(self.context(self.start()), self.rules.read_text(encoding="utf-8").strip())
            self.assertTrue(wait_until(lambda: len(self.fake_calls("session_probe")) == probes))
            finished = self.finished.read_text(encoding="utf-8").splitlines() if self.finished.exists() else []
            self.assertEqual(len(finished), completed)
            self.wait_for_probes(probes)

        run_detached(1, 0)
        self.assertEqual(list(self.account.iterdir()), [self.marker])
        write_file(self.account / "orquesta" / "memoria-central", "central")
        for source in ("clear", "compact"):
            self.start(source)
        self.assertEqual(len(self.fake_calls("session_probe")), 1)
        run_detached(3, 1)
        calls = self.fake_calls("session_probe")
        self.assertCountEqual([call["argv"] for call in calls], [
            ["clean", "--quiet", "--every", "10"],
            ["clean", "--quiet", "--every", "10"],
            ["memory", "link", "--quiet"],
        ])
        self.assertTrue(all(Path(call["cwd"]).samefile(self.cwd) for call in calls))

    def test_startup_mirrors_commands_and_refreshes_only_untouched_explore(self):
        sincronizar_copia_estable(self.source, self.account, True)
        instalar_explore(self.source, self.account)
        stable = self.account / "orquesta"
        probe = self.source / "lib" / "cmd_mirror_probe.py"
        write_file(probe, "# updated command\n")
        write_file(self.source / "shell" / "nested" / "probe", "probe")
        for file in ("bin/orquesta-gone", "lib/gone.py", "shell/stale"):
            write_file(stable / file, "stale")
        explore = self.account / "agents" / "Explore.md"
        original = explore.read_bytes()
        new = original + b"\nUpdated Explore\n"
        (self.source / "extras" / "Explore.md").write_bytes(new)

        self.start("clear")
        self.assertFalse((stable / "lib" / probe.name).exists())
        self.assertEqual(explore.read_bytes(), original)

        self.start()
        self.wait_for_probes(1)
        self.assertEqual((stable / "lib" / probe.name).read_bytes(), probe.read_bytes())
        self.assertEqual((stable / "shell" / "nested" / "probe").read_text(encoding="utf-8"), "probe")
        self.assertEqual((stable / "shell" / "orquesta.zsh").read_bytes(), (self.source / "shell" / "orquesta.zsh").read_bytes())
        for file in ("bin/orquesta-gone", "lib/gone.py", "shell/stale"):
            self.assertFalse((stable / file).exists())
        self.assertTrue(os.access(stable / "bin" / "orquesta", os.X_OK))
        self.assertEqual(explore.read_bytes(), new)
        state = json.loads((stable / "estado.json").read_text(encoding="utf-8"))
        self.assertEqual(state["explore_sha256"], hashlib.sha256(new).hexdigest())
        self.assertEqual(list(stable.rglob(".orquesta-*")), [])
        self.assertEqual(list(explore.parent.rglob(".orquesta-*")), [])

        explore.write_bytes(b"User's Explore\n")
        (self.source / "extras" / "Explore.md").write_bytes(new + b"Another update\n")
        self.start()
        self.wait_for_probes(2)
        self.assertEqual(explore.read_bytes(), b"User's Explore\n")

    def test_startup_refreshes_the_stable_rules_and_implementer(self):
        sincronizar_copia_estable(self.source, self.account, True)
        stable = self.account / "orquesta"
        self.git("init", "-q", cwd=self.cwd)
        write_file(stable / "rules-codex.md", "retired")
        files = ("rules.md", "agents/implementer.md")
        for relative in files:
            write_file(self.source / relative, relative + "\n")
        expected = "rules.md"
        self.assertEqual(self.context(self.start()), expected)
        self.wait_for_probes(1)
        for relative in files:
            self.assertEqual((stable / relative).read_bytes(), (self.source / relative).read_bytes())
        self.assertFalse((stable / "rules-codex.md").exists())
        self.plugin_root = stable
        self.assertEqual(self.context(self.start("clear")), expected)

    def test_mirror_skips_missing_optional_rules_and_agent(self):
        for relative in ("rules.md", "agents/implementer.md"):
            (self.source / relative).unlink()
        sincronizar_copia_estable(self.source, self.account, True)
        stable = self.account / "orquesta"
        self.assertTrue((stable / "bin" / "orquesta").is_file())
        self.assertEqual((stable / "extras" / "Explore.md").read_bytes(),
                         (self.source / "extras" / "Explore.md").read_bytes())

    def test_invalid_input_missing_cwd_and_missing_rules_are_tolerated(self):
        for data in ('{"source":', "", "[]"):
            with self.subTest(data=data):
                result = self.run_orquesta("hook", "session-start", input=data)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        if not IS_WINDOWS:
            if not find_shell("sh"):
                self.skipTest("sh not found")
            closed = subprocess.run(
                [find_shell("sh"), "-c", 'exec "$1" hook session-start <&-', "sh", str(self.source / "bin" / "orquesta")],
                env=self.env, capture_output=True, timeout=10,
            )
            self.assertEqual((closed.returncode, closed.stdout, closed.stderr), (0, b"", b""))
        self.start(cwd=self.cwd / "missing")
        self.wait_for_probes(1)
        (self.source / self.rules.name).unlink()
        self.assertEqual(self.start().stdout, "")
        self.wait_for_probes(2)

    @skipUnless(IS_WINDOWS, "Windows Git Bash hook invocation")
    def test_windows_git_bash_quoted_hook_path(self):
        bash = find_shell("bash")
        if not bash:
            self.skipTest("Git Bash not found")
        hooks = json.loads((Path(PLUGIN) / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        template = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("\\", str(self.source))
        command = template.replace("${CLAUDE_PLUGIN_ROOT}", str(self.source))
        result = subprocess.run(
            [bash, "-c", command],
            input=json.dumps({"source": "startup", "cwd": str(self.cwd)}).encode("utf-8"),
            env=dict(self.env, ORQUESTA_PYTHON=sys.executable.replace("\\", "/")), capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.context(result), self.rules.read_text(encoding="utf-8").strip())
        self.wait_for_probes(1)


class PreCompactTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "main checkout"), remote=False))
        self.git("config", "--global", "orquesta.route", "true")

    def compact(self, session="compacting", **options):
        result = self.run_orquesta("hook", "pre-compact", input=json.dumps({
            "session_id": session, "cwd": str(self.repo), "trigger": "auto", "custom_instructions": "",
        }), **options)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertLess(len(result.stdout), 2000)
        return result.stdout

    def start_task(self, root, session="compacting", route=None):
        with self.patched_environ():
            task = ledger.start_task("claude", "repo", root, "logic", session=session)
            if route:
                ledger.decide_task(task, "claude", "repo", root, "logic", route)

    def test_prints_the_instructions_and_the_last_routed_task_of_the_session(self):
        instructions = self.compact()
        self.assertTrue(instructions.startswith("Keep verbatim: the worktree path and branch in use"))
        self.assertNotIn("Last routed task", instructions)
        worktree = Path(self.tmp) / "task checkout"
        self.git("worktree", "add", "-qb", "task-branch", str(worktree), cwd=self.repo)
        self.start_task(self.repo)
        self.assertEqual(self.compact(), instructions)
        self.start_task(worktree, route="delegate")
        self.start_task(self.repo)
        self.start_task(self.repo, session="other", route="direct")
        output = self.compact()
        self.assertEqual(
            output,
            f"{instructions.rstrip()}\nLast routed task worktree: {worktree}\nLast routed task branch: task-branch\n",
        )

    def test_prints_nothing_with_routing_off(self):
        self.git("config", "--global", "orquesta.route", "false")
        self.assertEqual(self.compact(), "")

    def test_broken_ledger_keeps_the_static_instructions(self):
        instructions = self.compact()
        write_file(Path(self.env["ORQUESTA_DATA"]) / ledger.DB_NAME, "not a database")
        self.assertEqual(self.compact(), instructions)

    def test_hooks_register_pre_compact_for_both_triggers(self):
        hooks = json.loads((Path(PLUGIN) / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        entry, = hooks["hooks"]["PreCompact"]
        self.assertEqual(entry["matcher"], "manual|auto")
        self.assertTrue(entry["hooks"][0]["command"].endswith(" hook pre-compact"))


class GuardTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "main checkout"), remote=False))
        write_file(self.repo / ".gitignore", "ignored.txt\n")
        write_file(self.repo / "tracked.txt", "tracked\n")
        self.git("add", ".gitignore", "tracked.txt", cwd=self.repo)
        self.git("commit", "-qm", "add tracked file", cwd=self.repo)
        self.git("remote", "add", "origin", "unused-local-origin", cwd=self.repo)
        self.worktree = Path(self.tmp) / "task checkout"
        self.git("worktree", "add", "-qb", "task", str(self.worktree), cwd=self.repo)
        self.marker = Path(self.home) / ".claude" / "orquesta-levels"
        write_file(self.marker, "legacy\n")

    def verdict(self):
        result = self.guard(self.repo / "tracked.txt")
        if result.returncode == 2:
            self.assertEqual(result.stdout, "")
            self.assertIn("main checkout", result.stderr)
            return "block"
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        if not result.stdout:
            return "off"
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual((output["hookEventName"], output["permissionDecision"]), ("PreToolUse", "ask"))
        self.assertIn("main checkout", output["permissionDecisionReason"])
        return "ask"

    def test_isolation_level_follows_config_then_policy_then_account(self):
        isolated = '{"version": 1, "isolation": "worktree"}'
        for level, policy, configured, direct, expected in (
            ("default", None, None, None, "off"),
            ("legacy", None, None, None, "block"),
            ("default", None, "block", None, "block"),
            ("default", None, "ask", None, "ask"),
            ("legacy", None, "ask", None, "ask"),
            ("legacy", None, "off", None, "off"),
            ("default", None, "sometimes", None, "off"),
            ("legacy", None, "sometimes", None, "block"),
            ("default", isolated, None, None, "block"),
            ("default", isolated, "off", None, "off"),
            ("default", '{"version": 1}', None, None, "off"),
            ("default", '{"version": 1, "isolation": "none"}', None, None, "off"),
            ("default", "{not json", None, None, "off"),
            ("legacy", "{not json", None, None, "block"),
            ("default", isolated, "block", "true", "off"),
        ):
            with self.subTest(level=level, policy=policy, configured=configured, direct=direct):
                write_file(self.marker, level + "\n")
                if policy:
                    write_file(self.repo / ".orquesta.json", policy)
                for key, value in (("orquesta.isolate", configured), ("orquesta.direct", direct)):
                    if value:
                        self.git("config", key, value, cwd=self.repo)
                try:
                    self.assertEqual(self.verdict(), expected)
                finally:
                    (self.repo / ".orquesta.json").unlink(missing_ok=True)
                    for key, value in (("orquesta.isolate", configured), ("orquesta.direct", direct)):
                        if value:
                            self.git("config", "--unset", key, cwd=self.repo)
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "default\n")

    def record(self, session, minutes_ago, ended_minutes_ago=None, root=None, provider="claude",
               kind="unclassified", status=None):
        now = time.time()
        with self.patched_environ():
            repo = ledger.repository_key(self.repo, policy.git_path(self.repo, "--git-common-dir"))
            task = ledger.start_task(provider, repo, root or self.repo, kind, session=session)
            ended = None if ended_minutes_ago is None else now - ended_minutes_ago * 60
            with ledger.connect() as db, db:
                db.execute("UPDATE tasks SET started=?, ended=?, status=? WHERE id=?",
                           (now - minutes_ago * 60, ended,
                            status or ("open" if ended is None else "accepted"), task))
        return repo, task

    def auto_guard(self, session="me"):
        return self.run_orquesta("hook", "guard", input=json.dumps({
            "tool_name": "Edit", "tool_input": {"file_path": str(self.repo / "tracked.txt")},
            "session_id": session,
        }))

    def clear_tasks(self):
        with self.patched_environ(), ledger.connect() as db, db:
            db.execute("DELETE FROM tasks")

    def claimant(self):
        with self.patched_environ(), ledger.connect() as db:
            rows = db.execute("SELECT session FROM checkout_claims").fetchall()
        return [row["session"] for row in rows]

    def assert_allowed(self, session="me"):
        result = self.auto_guard(session)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def assert_claimed_by_another(self, session="me"):
        result = self.auto_guard(session)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("another session is editing this main checkout", result.stderr)

    def test_auto_lets_a_lone_session_claim_the_checkout(self):
        self.git("config", "orquesta.isolate", "auto", cwd=self.repo)
        self.assert_allowed(None)
        self.assertEqual(self.claimant(), [])
        self.assert_allowed()
        self.assertEqual(self.claimant(), ["me"])
        self.assert_allowed()
        self.record("me", 5)
        self.assert_claimed_by_another(None)
        self.assertEqual(self.claimant(), ["me"])

    def test_auto_keeps_the_claim_of_an_active_session(self):
        self.git("config", "orquesta.isolate", "auto", cwd=self.repo)
        for label, task in (
            ("open", dict(minutes_ago=60)),
            ("stopping", dict(minutes_ago=60, status="stopping")),
            ("ended recently", dict(minutes_ago=60, ended_minutes_ago=10)),
        ):
            with self.subTest(label):
                self.clear_tasks()
                self.record("other", **task)
                self.assert_allowed("other")
                self.assert_claimed_by_another()
                self.assertEqual(self.claimant(), ["other"])

    def test_auto_passes_the_claim_of_an_inactive_session_only_from_a_clean_checkout(self):
        self.git("config", "orquesta.isolate", "auto", cwd=self.repo)
        for label, task in (
            ("ended long ago", dict(minutes_ago=60, ended_minutes_ago=31)),
            ("abandoned open task", dict(minutes_ago=13 * 60)),
        ):
            with self.subTest(label):
                self.clear_tasks()
                with self.patched_environ(), ledger.connect() as db, db:
                    db.execute("DELETE FROM checkout_claims")
                self.assert_allowed("other")
                self.record("other", **task)
                write_file(self.repo / "tracked.txt", "uncommitted\n")
                self.assert_claimed_by_another()
                self.assertEqual(self.claimant(), ["other"])
                write_file(self.repo / "tracked.txt", "tracked\n")
                write_file(self.repo / "untracked.txt", "untracked\n")
                self.assert_allowed()
                self.assertEqual(self.claimant(), ["me"])

    def test_auto_blocks_a_resumed_older_session_and_keeps_the_one_editing(self):
        self.git("config", "orquesta.isolate", "auto", cwd=self.repo)
        self.record("older", 2000, ended_minutes_ago=1999)
        self.record("me", 60)
        self.assert_allowed()
        write_file(self.repo / "tracked.txt", "edited\n")
        self.record("older", 1)
        self.assert_claimed_by_another("older")
        self.assert_allowed()
        self.assertEqual(self.claimant(), ["me"])

    def test_auto_blocks_a_critical_task(self):
        self.git("config", "orquesta.isolate", "auto", cwd=self.repo)
        for kind, route_kind in (("critical", None), ("logic", "critical")):
            with self.subTest(kind=kind, route_kind=route_kind):
                self.clear_tasks()
                repo, task = self.record("me", 5, kind=kind)
                if route_kind:
                    with self.patched_environ():
                        ledger.decide_task(task, "claude", repo, self.repo, kind, {"kind": route_kind})
                result = self.auto_guard()
                self.assertEqual(result.returncode, 2)
                self.assertIn("the current task is critical", result.stderr)
                self.assertIn("EnterWorktree", result.stderr)
                self.assertEqual(self.claimant(), [])

    def test_unmarked_account_is_legacy_only_with_an_installed_launcher(self):
        self.marker.unlink()
        self.assertEqual(self.verdict(), "off")
        write_file(self.marker.parent / "orquesta" / "bin" / "orquesta", "")
        self.assertEqual(self.verdict(), "block")
        self.assertFalse(self.marker.exists())

    def guard(self, file=None, cwd=None, key="file_path"):
        return self.run_orquesta("hook", "guard", input=json.dumps({
            "tool_name": "NotebookEdit" if key == "notebook_path" else "Edit",
            "tool_input": {} if file is None else {key: str(file)},
            "cwd": str(cwd or self.tmp),
        }))

    def test_blocks_paths_in_main_checkout(self):
        for file, cwd, key in (
            (self.repo / "tracked.txt", None, "file_path"),
            (self.repo / "new.txt", None, "file_path"),
            (self.repo / "nested" / "missing" / "new.txt", None, "file_path"),
            ("tracked.txt", self.repo, "file_path"),
            (self.repo / "notebook.ipynb", None, "notebook_path"),
        ):
            with self.subTest(file=file, key=key):
                result = self.guard(file, cwd, key)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("main checkout", result.stderr)
                self.assertIn("EnterWorktree", result.stderr)
                self.assertIn("git config orquesta.direct true", result.stderr)

    def test_allows_worktrees_ignored_paths_and_paths_outside_git(self):
        other = Path(self.git_repo(os.path.join(self.tmp, "no remote"), remote=False))
        for file in (self.worktree / "tracked.txt", self.worktree / "new.txt", self.repo / "ignored.txt",
                     other / "file.txt", Path(self.tmp) / "outside.txt", None):
            with self.subTest(file=file):
                result = self.guard(file)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

        for data in ('{"tool_name":"Edit"}', '{"tool_name": ', ""):
            with self.subTest(data=data):
                result = self.run_orquesta("hook", "guard", input=data)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_allows_direct_config_and_legacy_alias(self):
        self.git("config", "orquesta.directo", "true", cwd=self.repo)
        self.assertEqual(self.guard(self.repo / "tracked.txt").returncode, 0)
        self.git("config", "orquesta.direct", "false", cwd=self.repo)
        self.assertEqual(self.guard(self.repo / "tracked.txt").returncode, 2)
        self.git("config", "orquesta.direct", "true", cwd=self.repo)
        self.assertEqual(self.guard(self.repo / "tracked.txt").returncode, 0)

    @skipUnless(IS_WINDOWS, "Windows drive-letter and separator comparison")
    def test_windows_accepts_mixed_case_and_separators(self):
        for base, expected in ((self.repo, 2), (self.worktree, 0)):
            path = str(base / "tracked.txt")
            for variant in (path[0].upper() + path[1:], path[0].lower() + path[1:].replace("\\", "/")):
                with self.subTest(variant=variant):
                    self.assertEqual(self.guard(variant).returncode, expected)
