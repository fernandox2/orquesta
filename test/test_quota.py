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
        self.codex1 = Path(self.tmp, "codex", ".codex")
        self.codex2 = self.codex1.with_name(".codex-2")
        self.codex3 = self.codex1.with_name(".codex-3")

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

    def codex_configured(self, *accounts):
        self.env["ORQUESTA_CODEX_ACCOUNTS"] = os.pathsep.join(map(str, accounts))
        self.fake("codex")

    def codex_window(self, used, minutes=10080, reset=None):
        return {"used_percent": used, "window_minutes": minutes, "resets_at": self.week if reset is None else reset}

    def codex_event(self, primary, secondary=None):
        return self.codex_limits_event({"primary": primary, "secondary": secondary, "plan_type": "pro"})

    def codex_limits_event(self, limits):
        return {"type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": limits}}

    def codex_log(self, account, *events, day="2026/01/01", name="session"):
        self.json_file(account / "auth.json", {})
        return write_file(str(account / "sessions" / day / f"rollout-{name}.jsonl"),
                          "".join(json.dumps(event) + "\n" for event in events))

    def clear_logs(self, *accounts):
        for account in accounts:
            path = account / "sessions"
            if path.is_dir():
                shutil.rmtree(path)

    def only_codex_rows(self, env=None):
        return [line for line in self.command(env=env).splitlines() if line.startswith("  codex")]

    def test_codex_listing_order_windows_mode_reserve_and_account_discovery(self):
        self.codex_configured(self.codex1, self.codex2, self.codex3)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(26)))
        self.codex_log(self.codex2, self.codex_event(self.codex_window(10, 300, self.hour), self.codex_window(40)))
        self.json_file(self.codex3 / "auth.json", {})
        rows = self.command().splitlines()
        weekly, hourly = self.clock_text(self.week, True), self.clock_text(self.hour)
        self.assertEqual(rows, [
            self.list_line("default", "no data", True), self.list_line("account2", "no data"),
            self.list_line("account3", "no data"), self.list_line("codex", f"7d 26% (↻ {weekly})"),
            self.list_line("codex-2", f"5h 10% (↻ {hourly}) · 7d 40% (↻ {weekly})"),
            self.list_line("codex-3", "no data"),
        ])
        self.codex_log(self.codex1, self.codex_event(self.codex_window(95, reset=self.past)))
        self.assertEqual(self.only_codex_rows()[0], self.list_line("codex", "7d 0%"))
        self.codex_log(self.codex1, self.codex_event(self.codex_window(5, 60, self.hour)))
        self.assertEqual(self.only_codex_rows()[0], self.list_line("codex", f"60min 5% (↻ {hourly})"))
        self.config("orquesta.modo", "mixto")
        self.assertEqual(self.command().splitlines()[-1], "mixed mode · reserve 20% · pending comparisons 0")
        self.config("orquesta.codexReserva", "35")
        self.config("orquesta.comparar", "3")
        self.assertEqual(self.command().splitlines()[-1], "mixed mode · reserve 35% · pending comparisons 3")
        self.config("--unset", "orquesta.modo")

        self.assertEqual(len(self.command(env={"ORQUESTA_CODEX_ACCOUNTS": str(self.tmp)}).splitlines()), 3)
        home = Path(self.home)
        for name in (".codex", ".codex-2"):
            self.json_file(home / name / "auth.json", {})
        (home / ".codex-unauthenticated").mkdir()
        env = {"ORQUESTA_CODEX_ACCOUNTS": ""}
        self.assertEqual(self.only_codex_rows(env), [self.list_line("codex", "no data"), self.list_line("codex-2", "no data")])
        self.config("orquesta.codexCuentas", str(home / ".codex-2"))
        self.assertEqual(self.only_codex_rows(env), [self.list_line("codex-2", "no data")])
        self.assertEqual(self.only_codex_rows({"ORQUESTA_CODEX_ACCOUNTS": str(home / ".codex")}),
                         [self.list_line("codex", "no data")])

    def test_codex_reads_large_logs_and_checks_only_five_recent_logs(self):
        self.codex_configured(self.codex1)
        valid = self.codex_event(self.codex_window(44))
        line = self.list_line("codex", f"7d 44% (↻ {self.clock_text(self.week, True)})")
        filler = {"type": "response_item", "payload": {"text": "x" * 1000}}
        large = {"type": "response_item", "payload": {"text": "y" * 600000}}
        self.codex_log(self.codex1, valid, *([filler] * 700), large, self.codex_limits_event(None))
        self.assertEqual(self.only_codex_rows(), [line])
        self.clear_logs(self.codex1)
        self.codex_log(self.codex1, valid, day="2026/01/15")
        for day in range(2, 6):
            self.codex_log(self.codex1, self.codex_limits_event(None), day=f"2026/02/{day:02}")
        self.assertEqual(self.only_codex_rows(), [line])
        self.codex_log(self.codex1, self.codex_limits_event(None), day="2026/02/06")
        self.assertEqual(self.only_codex_rows(), [self.list_line("codex", "no data")])
        self.codex_log(self.codex1, self.codex_event(self.codex_window(12)), day="2026/03/01")
        self.assertIn("7d 12%", self.only_codex_rows()[0])

    def check_recommend(self, expected, kind="normal", env=None):
        self.assertEqual(self.command("--recommend", kind, env=env), expected)

    def recommendation(self, used, model="default", effort="high", account="codex", action="codex", reason=None):
        suffix = f' reason="{reason}"' if reason else ""
        return f"{action} account={account} model={model} effort={effort} free={100 - used}%{suffix}"

    def test_recommendation_contract_modes_models_classes_and_reserve(self):
        self.codex_configured(self.codex1, self.codex2)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(26)))
        self.codex_log(self.codex2, self.codex_event(self.codex_window(40)))
        self.check_recommend('claude reason="orquesta.mode is not mixed"')
        self.config("orquesta.modo", "mixto")
        self.check_recommend(self.recommendation(26))
        write_file(str(self.codex1 / "config.toml"), 'model = "gpt-from-config"\n')
        try:
            import tomllib
        except ImportError:
            model = "default"
        else:
            model = "gpt-from-config"
        self.check_recommend(self.recommendation(26, model=model))
        self.config("orquesta.codexModelo", "gpt-forced")
        self.check_recommend(self.recommendation(26, model="gpt-forced"))
        self.config("--unset", "orquesta.codexModelo")
        for effort, classes in (("medium", ("mechanical", "mecanico", "mecánico")), ("xhigh", ("hard", "dificil", "difícil"))):
            for kind in classes:
                self.check_recommend(self.recommendation(26, model=model, effort=effort), kind)
        self.assertEqual(self.fake_calls("claude"), [])
        self.config("orquesta.comparar", "2")
        self.check_recommend(self.recommendation(26, model=model, action="compare"))
        self.config("orquesta.comparar", "0")
        self.check_recommend(self.recommendation(26, model=model))
        self.codex_log(self.codex1, self.codex_event(self.codex_window(90)))
        self.codex_log(self.codex2, self.codex_event(self.codex_window(85)))
        self.check_recommend('claude reason="Codex has 15% free, below the 20% reserve"')
        self.config("orquesta.codexReserve", "10")
        self.check_recommend(self.recommendation(85, account="codex-2"))
        self.config("orquesta.codexReserve", "15")
        self.check_recommend('claude reason="Codex has 15% free, below the 15% reserve"')
        self.config("--unset", "orquesta.codexReserve")
        self.check_recommend('claude reason="no signed-in Codex accounts"', env={"ORQUESTA_CODEX_ACCOUNTS": self.tmp})
        with self.patched_environ(), mock.patch.object(platform, "which", return_value=None):
            self.assertEqual(cmd_quota.codex_lib.recomendar("normal", self.tmp, self.now)["motivo"], "codex is not installed")
        for args in ((), ("enormous",), ("normal", "hard")):
            result = self.run_orquesta("quota", "--recommend", *args)
            self.assertEqual((result.returncode, result.stdout), (64, ""))
            self.assertIn("--recommend <mechanical|normal|hard>", result.stderr)

    def test_recommendation_ties_expired_windows_and_most_used_window(self):
        self.codex_configured(self.codex1, self.codex2)
        self.config("orquesta.mode", "mixed")
        for first, second, expected in (
            ((40, self.week), (40, self.hour), self.recommendation(40, account="codex-2")),
            ((40, self.hour), (40, self.week), self.recommendation(40)),
            ((95, self.past), (50, self.week), self.recommendation(0)),
        ):
            self.codex_log(self.codex1, self.codex_event(self.codex_window(first[0], reset=first[1])))
            self.codex_log(self.codex2, self.codex_event(self.codex_window(second[0], reset=second[1])))
            self.check_recommend(expected)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(10, 300, self.hour), self.codex_window(70)))
        self.check_recommend(self.recommendation(50, account="codex-2"))

    def test_recommendation_claude_limit_and_account_selection(self):
        self.codex_configured(self.codex1, self.codex2)
        self.config("orquesta.mode", "mixed")
        self.codex_log(self.codex1, self.codex_event(self.codex_window(90)))
        self.codex_log(self.codex2, self.codex_event(self.codex_window(85)))
        env = {"CLAUDE_CONFIG_DIR": str(self.second)}
        reserve = 'claude reason="Codex has 15% free, below the 20% reserve"'
        limit = "claude at limit"
        preferred = self.recommendation(85, account="codex-2", reason=limit)
        for short, weekly, short_reset, weekly_reset, expected in (
            (50, 50, None, None, reserve), (85, 10, None, None, preferred),
            (84, 79, None, None, reserve), (10, 80, None, None, preferred),
            (95, 90, self.past, self.past, reserve), (95, 80, self.past, None, preferred),
        ):
            with self.subTest(short=short, weekly=weekly, expires=short_reset):
                self.save_quota(self.second, short, weekly, short_reset, weekly_reset)
                self.check_recommend(expected, env=env)
        self.cache(self.second).unlink()
        self.check_recommend(reserve, env=env)
        self.save_quota(self.second, 90, 10)
        for first, second, expected in (
            (88, 92, self.recommendation(88, reason=limit)),
            (98, 95, self.recommendation(95, account="codex-2", reason=limit)),
            (98, 96, 'claude reason="claude and codex at limit"'),
        ):
            self.codex_log(self.codex1, self.codex_event(self.codex_window(first)))
            self.codex_log(self.codex2, self.codex_event(self.codex_window(second)))
            self.check_recommend(expected, env=env)
        self.codex_log(self.codex2, self.codex_event(self.codex_window(85)))
        self.config("orquesta.compare", "2")
        self.check_recommend(preferred, env=env)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(26)))
        self.check_recommend(self.recommendation(26, reason=limit), env=env)
        self.config("--unset", "orquesta.compare")
        self.check_recommend(self.recommendation(26, reason=limit), env=env)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(90)))
        self.check_recommend(reserve, env={"CLAUDE_CONFIG_DIR": str(self.third)})
        self.save_quota(self.default, 90, 10)
        self.check_recommend(preferred)
        with self.patched_environ(), mock.patch.object(platform, "which", return_value=None):
            self.assertEqual(cmd_quota.codex_lib.recomendar("normal", self.tmp, self.now)["accion"], "claude")
        self.config("orquesta.mode", "claude")
        self.check_recommend('claude reason="orquesta.mode is not mixed"', env=env)

    def test_unknown_codex_formats_and_fallback_across_logs(self):
        self.codex_configured(self.codex1)
        self.config("orquesta.mode", "mixed")
        bad_window = self.codex_event({"usado": 5, "window_minutes": 10080})
        no_limits = {"type": "event_msg", "payload": {"type": "token_count", "info": None}}
        no_payload = {"type": "event_msg", "data": {"type": "token_count", "info": None}}
        context = {"type": "turn_context", "payload": {"model": "gpt-x"}}
        missing_context = {"type": "turn_context", "data": {"model": "gpt-x"}}
        empty = self.codex_limits_event(None)
        valid = self.codex_event(self.codex_window(44))
        for events, fields in (
            ([bad_window], ("rate_limits.primary.used_percent",)),
            ([context], ("event_msg.token_count",)),
            ([self.codex_event({"used_percent": 5, "resets_at": self.week})], ("rate_limits.primary.window_minutes",)),
            ([self.codex_limits_event("unknown")], ("rate_limits",)),
            ([self.codex_event(None)], ("rate_limits.primary", "rate_limits.secondary")),
            ([no_limits], ("rate_limits",)),
            ([missing_context, no_payload], ("payload",)),
            ([valid, missing_context, no_payload], ("payload",)),
        ):
            with self.subTest(fields=fields):
                self.codex_log(self.codex1, *events)
                self.assertEqual(self.only_codex_rows(), [self.list_line("codex", self.unknown_text(*fields))])
                self.check_recommend('claude reason="unknown Codex quota format"')
        self.save_quota(self.second, 90, 10)
        self.check_recommend('claude reason="unknown Codex quota format"', env={"CLAUDE_CONFIG_DIR": str(self.second)})
        self.codex_configured(self.codex1, self.codex2)
        self.codex_log(self.codex2, self.codex_event(self.codex_window(40)))
        for event in (bad_window, no_limits):
            self.codex_log(self.codex1, event)
            self.check_recommend(self.recommendation(40, account="codex-2"))
            rows = self.only_codex_rows()
            self.assertIn("unknown format", rows[0])
            self.assertIn("7d 40%", rows[1])
        self.codex_configured(self.codex1)
        for events in ([empty], [context, empty], [{"type": "session_meta", "payload": {"id": "x"}}]):
            self.codex_log(self.codex1, *events)
            self.assertEqual(self.only_codex_rows(), [self.list_line("codex", "no data")])
            self.check_recommend(self.recommendation(0))
        self.codex_log(self.codex1, valid)
        for events in ([bad_window], [missing_context, no_payload]):
            self.codex_log(self.codex1, *events, day="2026/02/01")
            self.assertIn("7d 44%", self.only_codex_rows()[0])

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

    def test_statusline_codex_cache_and_repo_mode(self):
        self.codex_configured(self.codex1, self.codex2)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(26)))
        self.codex_log(self.codex2, self.codex_event(self.codex_window(70)))
        rate = {"rate_limits": {"five_hour": {"used_percentage": 10}}}
        prefix = "account2 │ 5h 10%"
        cache = self.second / "orquesta-codex-cuota.json"
        self.assertEqual(self.statusline(rate, self.second), prefix)
        self.assertFalse(cache.exists())
        self.config("orquesta.mode", "mixed")
        self.assertEqual(self.statusline(rate, self.second), prefix + " │ codex 26%")
        self.assertEqual(json.loads(cache.read_text(encoding="utf-8"))["usado"], 26)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(80)))
        self.codex_log(self.codex2, self.codex_event(self.codex_window(72)))
        self.assertEqual(self.statusline(rate, self.second), prefix + " │ codex 26%")
        self.json_file(cache, {"actualizado": self.now - 61, "usado": 26})
        self.assertEqual(self.statusline(rate, self.second), prefix + " │ codex \033[33m72%\033[0m")
        self.json_file(cache, {"actualizado": self.now - 61, "usado": 72})
        self.codex_log(self.codex1, self.codex_event(self.codex_window(88)))
        self.codex_log(self.codex2, self.codex_event(self.codex_window(90)))
        self.assertEqual(self.statusline(rate, self.second), prefix + " │ codex \033[31m88%\033[0m")
        self.assertEqual(sorted(os.listdir(self.second)), ["orquesta-codex-cuota.json", "orquesta-cuota.json"])
        cache.unlink()
        self.assertEqual(self.statusline({**rate, "pr": {"number": 7}}, self.second),
                         prefix + " │ codex \033[31m88%\033[0m │ PR #7")
        cache.unlink()
        with mock.patch.dict(self.env, {"ORQUESTA_CODEX_ACCOUNTS": self.tmp}):
            self.assertEqual(self.statusline(rate, self.second), prefix)
            self.assertFalse(cache.exists())
        self.codex_log(self.codex1, self.codex_event({"usado": 5, "window_minutes": 10080}))
        with mock.patch.dict(self.env, {"ORQUESTA_CODEX_ACCOUNTS": str(self.codex1)}):
            self.assertEqual(self.statusline(rate, self.second), prefix + " │ codex ?")
            self.assertFalse(cache.exists())
            self.assertEqual(self.statusline({**rate, "pr": {"number": 7}}, self.second), prefix + " │ codex ? │ PR #7")
        self.codex_log(self.codex2, self.codex_event(self.codex_window(70)))
        self.assertEqual(self.statusline(rate, self.second), prefix + " │ codex \033[33m70%\033[0m")
        self.assertEqual(json.loads(cache.read_text(encoding="utf-8"))["usado"], 70)
        cache.unlink()

        self.config("--unset", "orquesta.mode")
        mixed = self.git_repo(os.path.join(self.tmp, "repo-mixed"), remote=False)
        claude = self.git_repo(os.path.join(self.tmp, "repo-claude"), remote=False)
        self.config("orquesta.mode", "mixed", cwd=mixed)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(26)))
        mixed_line = self.statusline({**rate, "workspace": {"current_dir": mixed}}, self.second)
        claude_line = self.statusline({**rate, "workspace": {"current_dir": claude}}, self.second)
        self.assertIn("5h 10% │ codex 26%", mixed_line)
        self.assertIn("5h 10%", claude_line)
        self.assertNotIn("codex", claude_line)
        self.config("orquesta.mode", "mixed")
        for path in (self.tmp, os.path.join(self.tmp, "missing")):
            cache.unlink()
            self.assertIn("5h 10% │ codex 26%",
                          self.statusline({**rate, "workspace": {"current_dir": path}}, self.second))

    def test_stable_copy_lists_and_recommends_with_cache_from_statusline(self):
        self.codex_configured(self.codex1)
        self.codex_log(self.codex1, self.codex_event(self.codex_window(26)))
        self.config("orquesta.mode", "mixed")
        self.config("orquesta.codexModel", "gpt-test")
        account = Path(self.home, ".claude-stable")
        sincronizar_copia_estable(self.plugin_root, str(account), True)
        stable = account / "orquesta"
        for relative in ("lib/cmd_quota.py", "lib/orquesta_codex.py", "lib/orquesta_cuenta.py", "lib/orquesta_registro.py",
                         "bin/orquesta", "bin/orquesta.cmd", "lib/cmd_statusline.py"):
            self.assertEqual((stable / relative).read_bytes(), (Path(self.plugin_root) / relative).read_bytes())
        self.assertEqual(self.statusline({"rate_limits": {"five_hour": {"used_percentage": 10}}}, account, stable),
                         "stable │ 5h 10% │ codex 26%")
        history = Path(self.env["ORQUESTA_DATA"], "cuota.jsonl")
        (entry,) = history.read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(entry)["cuenta"], "stable")
        self.assertEqual(self.only_codex_rows(), [self.list_line("codex", f"7d 26% (↻ {self.clock_text(self.week, True)})")])
        self.check_recommend(self.recommendation(26, model="gpt-test"))
