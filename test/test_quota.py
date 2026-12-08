import json
import os
import shutil
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from support import IS_WINDOWS, OrquestaTestCase, write_file

import cmd_quota
import orquesta_platform as platform
from orquesta_cuenta import sincronizar_copia_estable


class QuotaTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.accounts = [Path(self.home, ".claude")]
        self.accounts.extend(Path(self.tmp, "accounts with spaces", f".claude-account{i}") for i in (2, 3))
        for account in self.accounts:
            account.mkdir(parents=True)
        self.default, self.second, self.third = self.accounts
        self.env["ORQUESTA_ACCOUNTS"] = os.pathsep.join(map(str, self.accounts))
        self.fake("claude", """
            if ARGV != ["auth", "status", "--json"] or os.environ.get("ORQUESTA_FAKE_AUTH_FAILURE"):
                sys.exit(2)
            account = os.environ.get("CLAUDE_CONFIG_DIR", "default")
            denied = os.environ.get("ORQUESTA_FAKE_SIGNED_OUT", "").split(os.pathsep)
            print(json.dumps({"loggedIn": account not in denied}))
        """)
        self.now = int(time.time())
        self.past, self.hour, self.week = self.now - 600, self.now + 3600, self.now + 172800

    def config(self, *args, cwd=None):
        args = ("--global", *args) if cwd is None else args
        return self.git("config", *args, cwd=cwd)

    def command(self, *args, env=None, cwd=None):
        result = self.run_orquesta("quota", *args, cwd=cwd, env_extra=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip("\n")

    def check_pick(self, expected, env=None, exclude=None):
        args = ("--exclude", str(exclude)) if exclude is not None else ()
        self.assertEqual(self.command("--pick", *args, env=env), str(expected))

    def cache(self, account):
        return account / "orquesta-cuota.json"

    def json_file(self, path, data):
        return write_file(str(path), json.dumps(data) + "\n")

    def read_cache(self, account):
        return json.loads(self.cache(account).read_text(encoding="utf-8"))

    def save_quota(self, account, short, long, reset_short=None, reset_long=None):
        windows = {
            "five_hour": {"used_percentage": short, "resets_at": self.hour if reset_short is None else reset_short},
            "seven_day": {"used_percentage": long, "resets_at": self.week if reset_long is None else reset_long},
        }
        self.json_file(self.cache(account), {"actualizado": self.now, **windows})
        return windows

    def clock_text(self, timestamp, weekday=False):
        moment = datetime.fromtimestamp(timestamp)
        return (("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[moment.weekday()] + " "
                if weekday else "") + moment.strftime("%H:%M")

    def list_line(self, label, value, current=False):
        return ("* " if current else "  ") + label.ljust(10) + value

    def unknown_text(self, *fields):
        return f"unknown format (missing {', '.join(fields)}) · check with orquesta formats"

    def test_pick_orders_by_effective_short_then_weekly_use_and_falls_back(self):
        self.save_quota(self.default, 95, 50, reset_short=self.past)
        self.save_quota(self.second, 41, 62)
        self.check_pick(self.third)
        self.save_quota(self.default, 95, 0, reset_short=self.past)
        self.check_pick(self.default)
        self.save_quota(self.default, 95, 50, self.past, self.past)
        self.save_quota(self.third, 30, 60)
        self.check_pick(self.default)
        self.save_quota(self.default, 10, 95)
        self.check_pick(self.third)
        self.save_quota(self.second, 30, 70)
        self.save_quota(self.third, 30, 40)
        self.check_pick(self.third)
        for account, weekly in zip(self.accounts, (97, 92, 95)):
            self.save_quota(account, 10, weekly)
        self.check_pick(self.second)
        for account in self.accounts:
            self.save_quota(account, 80, 20)
        self.check_pick(self.default)
        for account in self.accounts:
            self.cache(account).unlink()
        self.check_pick(self.default)

    def test_listing_marks_current_account_and_path_resolves_alias_and_native_paths(self):
        self.save_quota(self.default, 95, 50, reset_short=self.past)
        self.save_quota(self.second, 41, 62)
        weekly = self.clock_text(self.week, weekday=True)
        short = self.clock_text(self.hour)
        self.assertEqual(self.command().splitlines(), [
            self.list_line("default", f"5h 0% · 7d 50% (↻ {weekly})", current=True),
            self.list_line("account2", f"5h 41% (↻ {short}) · 7d 62% (↻ {weekly})"),
            self.list_line("account3", "no data"),
        ])
        link = Path(self.tmp, "linked account")
        platform.link_dir(str(self.third), str(link))
        for active, index in ((self.second, 1), (self.third, 2), (link, 2), (self.tmp, None)):
            with self.subTest(active=active):
                rows = self.command(env={"CLAUDE_CONFIG_DIR": str(active)}).splitlines()
                self.assertEqual([i for i, row in enumerate(rows) if row.startswith("* ")],
                                 [index] if index is not None else [])
        for label, path in (("account2", self.second), ("default", self.default), ("cuenta1", self.default)):
            self.assertEqual(self.command("--path", label), str(path))
        missing = self.run_orquesta("quota", "--path", "missing")
        self.assertEqual((missing.returncode, missing.stdout, missing.stderr),
                         (1, "", "orquesta quota: no account with label missing\n"))
        self.check_pick(self.third, env={"CLAUDE_CONFIG_DIR": str(self.second)})
        self.assertEqual(self.command("--path", "account2", env={
            "ORQUESTA_ACCOUNTS": "", "ORQUESTA_CUENTAS": os.pathsep.join(map(str, self.accounts)),
        }), str(self.second))

    def test_signed_out_unknown_session_and_default_auth_environment(self):
        self.save_quota(self.default, 95, 50, reset_short=self.past)
        self.save_quota(self.second, 41, 62)
        self.check_pick(self.third)
        denied = {"ORQUESTA_FAKE_SIGNED_OUT": str(self.third)}
        self.check_pick(self.default, env=denied)
        self.check_pick(self.third, env={**denied, "ORQUESTA_FAKE_AUTH_FAILURE": "1"})
        with self.patched_environ(), mock.patch.object(platform, "which", return_value=None):
            self.assertEqual(cmd_quota.pick_account(), str(self.third))
        signed_out = self.run_orquesta("quota", "--pick", env_extra={
            "ORQUESTA_FAKE_SIGNED_OUT": os.pathsep.join(["default", str(self.second), str(self.third)]),
        })
        self.assertEqual((signed_out.returncode, signed_out.stdout), (1, ""))
        self.assertIn("no accounts are signed in (run claude auth login", signed_out.stderr)
        rows = self.command(env={**denied, "CLAUDE_CONFIG_DIR": str(self.third)}).splitlines()
        self.assertEqual(rows[-1], self.list_line("account3", "not signed in", current=True))
        start = len(self.fake_calls("claude"))
        self.check_pick(self.default, env={
            "ORQUESTA_ACCOUNTS": os.pathsep.join((str(self.default), str(self.second))),
            "CLAUDE_CONFIG_DIR": str(self.second),
        })
        calls = self.fake_calls("claude")[start:]
        self.assertEqual(len(calls), 2)
        self.assertCountEqual([call["env"].get("CLAUDE_CONFIG_DIR") for call in calls], [None, str(self.second)])

    def test_exclude_requires_pick_and_matches_real_paths(self):
        for account, used in zip(self.accounts, (10, 30, 50)):
            self.save_quota(account, used, 20)
        alias = Path(self.tmp, "linked default")
        platform.link_dir(str(self.default), str(alias))
        self.check_pick(self.second, exclude=self.default)
        self.check_pick(self.second, exclude=alias)
        self.check_pick(self.default, exclude=self.third)
        self.check_pick(self.third, exclude=self.default, env={"ORQUESTA_FAKE_SIGNED_OUT": str(self.second)})
        empty = self.run_orquesta("quota", "--pick", "--exclude", str(self.default), env_extra={
            "ORQUESTA_ACCOUNTS": str(self.default),
        })
        self.assertEqual((empty.returncode, empty.stdout, empty.stderr), (1, "", "orquesta quota: no accounts\n"))
        for args in (("--pick", "--exclude"), ("--exclude", str(self.default))):
            self.assertEqual(self.run_orquesta("quota", *args).returncode, 2)

    @unittest.skipUnless(IS_WINDOWS, "uses a Windows drive and the Git Bash path form")
    def test_windows_exclude_accepts_git_bash_path_with_spaces(self):
        drive, tail = os.path.splitdrive(self.second)
        self.assertTrue(drive.endswith(":"))
        git_bash_path = f"/{drive[0].lower()}{tail.replace(os.sep, '/')}"
        self.check_pick(self.default, exclude=git_bash_path, env={
            "ORQUESTA_ACCOUNTS": os.pathsep.join(map(str, (self.second, self.default))),
        })

    def test_unknown_claude_quota_is_reported_and_ranked_after_known(self):
        windows = self.save_quota(self.default, 5, 10)
        del windows["five_hour"]["used_percentage"]
        self.json_file(self.cache(self.default), windows)
        self.save_quota(self.second, 41, 62)
        self.save_quota(self.third, 50, 60)
        self.assertEqual(self.command().splitlines()[0],
                         self.list_line("default", self.unknown_text("five_hour.used_percentage"), current=True))
        self.check_pick(self.second)
        self.check_pick(self.third, exclude=self.second)
        self.check_pick(self.default, env={"ORQUESTA_ACCOUNTS": str(self.default)})
        self.save_quota(self.default, 70, 70)
        windows = self.save_quota(self.second, 5, 5)
        del windows["seven_day"]["used_percentage"]
        self.json_file(self.cache(self.second), windows)
        self.check_pick(self.third)
        self.save_quota(self.default, 10, 91)
        self.check_pick(self.default, env={"ORQUESTA_ACCOUNTS": os.pathsep.join(map(str, self.accounts[:2]))})
        self.save_quota(self.default, 10, 95)
        self.save_quota(self.third, 20, 91)
        self.check_pick(self.third)
        windows = self.save_quota(self.default, 10, 20)
        marked = "rate_limits.seven_day.used_percentage"
        self.json_file(self.cache(self.default), {**windows, "formato": "desconocido", "falta": [marked]})
        self.assertEqual(self.command().splitlines()[0], self.list_line("default", self.unknown_text(marked), True))
        self.json_file(self.cache(self.default), {"actualizado": 1})
        self.assertEqual(self.command().splitlines()[0],
                         self.list_line("default", self.unknown_text("five_hour", "seven_day"), True))

    def statusline(self, data, account=None, root=None):
        if root is not None:
            self.plugin_root = str(root)
        env = {"CLAUDE_CONFIG_DIR": str(account)} if account is not None else {}
        text = data if isinstance(data, str) else json.dumps(data)
        result = self.run_orquesta("statusline", input=text, env_extra=env)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout.strip("\n")

    def test_statusline_cache_is_consumed_by_quota_and_handles_unknown_formats(self):
        red, yellow, reset = "\033[31m", "\033[33m", "\033[0m"
        windows = {
            "five_hour": {"used_percentage": 72, "resets_at": self.hour},
            "seven_day": {"used_percentage": 90, "resets_at": self.week},
        }
        hour, weekly = self.clock_text(self.hour), self.clock_text(self.week, True)
        full = {
            "model": {"display_name": "Opus"}, "effort": {"level": "high"},
            "worktree": {"name": "my-task", "branch": "feat/x"},
            "context_window": {"used_percentage": 42.4}, "rate_limits": windows, "pr": {"number": 12},
        }
        self.assertEqual(self.statusline(full, self.second),
                         f"account2 │ Opus · high │ my-task (feat/x) │ ctx 42% │ "
                         f"5h {yellow}72%{reset} ↻{hour} · 7d {red}90%{reset} ↻{weekly} │ PR #12")
        saved = self.read_cache(self.second)
        self.assertEqual(sorted(saved), ["actualizado", "five_hour", "historial", "seven_day"])
        self.assertEqual({name: saved[name] for name in windows}, windows)
        self.assertLess(abs(saved["actualizado"] - self.now), 60)
        self.assertEqual(sorted(os.listdir(self.second)), ["orquesta-cuota.json"])
        self.assertEqual(self.command(env={"CLAUDE_CONFIG_DIR": str(self.second)}).splitlines()[1],
                         self.list_line("account2", f"5h 72% (↻ {hour}) · 7d 90% (↻ {weekly})", True))

        cache = self.cache(self.second)
        for limits, display, fields, missing in (
            ({"seven_day": {"used_percentage": 30}}, "7d 30%", ["historial", "seven_day"], None),
            ({"five_hour": {}, "seven_day": {"used_percentage": 30}}, "5h ? · 7d 30%",
             ["falta", "formato", "historial", "seven_day"], ["rate_limits.five_hour.used_percentage"]),
            ({"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 30}}, "5h 10% · 7d 30%",
             ["five_hour", "historial", "seven_day"], None),
            ({"five_hour": {"used_percentage": 10}, "seven_day": {}}, "5h 10% · 7d ?",
             ["falta", "five_hour", "formato", "historial"], ["rate_limits.seven_day.used_percentage"]),
            ({"five_hour": {"used_percentage": "many"}}, "5h ?",
             ["falta", "formato"], ["rate_limits.five_hour.used_percentage"]),
            ({}, "quota ?", ["falta", "formato"], ["rate_limits.five_hour", "rate_limits.seven_day"]),
            ("many", "quota ?", ["falta", "formato"], ["rate_limits"]),
            ({"five_hour": None, "seven_day": {"used_percentage": 30}}, "7d 30%",
             ["historial", "seven_day"], None),
        ):
            with self.subTest(limits=limits):
                self.assertEqual(self.statusline({"rate_limits": limits}, self.second), "account2 │ " + display)
                saved = self.read_cache(self.second)
                self.assertEqual(sorted(saved), sorted(["actualizado", *fields]))
                if missing:
                    self.assertEqual((saved["formato"], saved["falta"]), ("desconocido", missing))
                    self.assertEqual(self.command(env={"CLAUDE_CONFIG_DIR": str(self.second)}).splitlines()[1],
                                     self.list_line("account2", self.unknown_text(*missing), True))
        cache.unlink()
        for data, expected in (
            ({}, ""), ('{"model":', ""),
            ({"model": {"display_name": "Sonnet"}}, "account2 │ Sonnet"),
            ({"rate_limits": None}, ""),
            ({"model": {"display_name": "Opus"}, "effort": None, "worktree": None,
              "context_window": {"used_percentage": None}, "pr": None}, "account2 │ Opus"),
            ({"rate_limits": {"five_hour": None}}, ""),
            ({"rate_limits": {"five_hour": None, "seven_day": None}}, ""),
        ):
            self.assertEqual(self.statusline(data, self.second), expected)
            self.assertFalse(cache.exists())
        self.assertEqual(self.statusline({"rate_limits": {
            "five_hour": {"used_percentage": 70}, "seven_day": {"used_percentage": 85},
        }}, self.second), f"account2 │ 5h {yellow}70%{reset} · 7d {red}85%{reset}")
        self.assertEqual(self.statusline({"rate_limits": {"five_hour": {"used_percentage": 69}}}, self.second),
                         "account2 │ 5h 69%")
        repo = self.git_repo(os.path.join(self.tmp, "test-repo"), remote=False)
        self.git("symbolic-ref", "HEAD", "refs/heads/test-branch", cwd=repo)
        for data, place in (
            ({"workspace": {"current_dir": repo}}, "test-repo (test-branch)"),
            ({"cwd": self.home}, "home"),
            ({"workspace": {"git_worktree": "other-worktree", "current_dir": repo}}, "other-worktree (test-branch)"),
        ):
            self.assertEqual(self.statusline(data), f"default │ {place}")
        self.statusline({"rate_limits": {"five_hour": {"used_percentage": 5}}})
        self.assertEqual(sorted(os.listdir(self.default)), ["orquesta-cuota.json"])

    def test_statusline_quota_history_preserves_disk_labels_and_throttles(self):
        history = Path(self.env["ORQUESTA_DATA"], "cuota.jsonl")

        def entries():
            return [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()]

        def record(short, weekly, account=self.second):
            windows = {
                "five_hour": {"used_percentage": short, "resets_at": self.hour},
                "seven_day": {"used_percentage": weekly, "resets_at": self.week},
            }
            self.statusline({"rate_limits": windows}, account)
            return windows

        def age(seconds):
            saved = self.read_cache(self.second)
            saved["historial"]["en"] = int(time.time()) - seconds
            self.json_file(self.cache(self.second), saved)

        windows = record(72, 90)
        (entry,) = entries()
        self.assertEqual((entry["v"], entry["plataforma"], entry["cuenta"], entry["ventanas"]),
                         (1, "claude", "account2", windows))
        self.assertRegex(entry["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(sorted(os.listdir(self.second)), ["orquesta-cuota.json"])
        record(72, 90)
        self.assertEqual(len(entries()), 1)
        record(73, 90)
        self.assertEqual(len(entries()), 1)
        age(585)
        record(73, 90)
        self.assertEqual(len(entries()), 1)
        age(615)
        record(73, 90)
        self.assertEqual(len(entries()), 2)
        self.assertEqual(entries()[1]["ventanas"]["five_hour"]["used_percentage"], 73)
        age(700)
        record(73, 90)
        self.assertEqual(len(entries()), 2)
        windows = record(5, 91)
        self.assertEqual(len(entries()), 3)
        self.statusline({"model": {"display_name": "Opus"}}, self.second)
        self.assertEqual(len(entries()), 3)
        self.assertEqual(self.read_cache(self.second)["historial"]["ventanas"], windows)
        record(1, 2, account=None)
        self.assertEqual(entries()[3]["cuenta"], "cuenta1")
        self.cache(self.second).unlink()
        self.statusline({"rate_limits": {"five_hour": {}, "seven_day": windows["seven_day"]}}, self.second)
        self.assertEqual(entries()[-1]["ventanas"], {"seven_day": windows["seven_day"]})
        self.statusline({"rate_limits": {}}, self.second)
        self.assertEqual(len(entries()), 5)

    def test_stable_copy_runs_the_provider_route_with_a_cached_claude_window(self):
        account = Path(self.home, ".claude-stable")
        sincronizar_copia_estable(self.plugin_root, str(account), True)
        stable = account / "orquesta"
        for relative in ("lib/orquesta_provider.py", "lib/orquesta_route.py", "lib/cmd_workflow.py", "bin/orquesta"):
            self.assertEqual((stable / relative).read_bytes(), (Path(self.plugin_root) / relative).read_bytes())
        self.assertEqual(self.statusline({"rate_limits": {"five_hour": {
            "used_percentage": 10, "resets_at": self.hour,
        }}}, account, stable).split(" ↻")[0], "stable │ 5h 10%")
        self.plugin_root = str(stable)
        result = json.loads(self.command("--json", env={"CLAUDE_CONFIG_DIR": str(account)}))
        self.assertEqual(result["provider"], "claude")
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["capacity"], 1)
