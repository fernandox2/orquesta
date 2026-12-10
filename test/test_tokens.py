import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from support import OrquestaTestCase, write_file


class TokensTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.default = Path(self.home, ".claude")
        self.second = self.default.with_name(".claude-second")
        self.now = datetime.now(timezone.utc)

    def event(self, request, model, values, days=0, block=0):
        return json.dumps({
            "type": "assistant",
            "timestamp": (self.now - timedelta(days=days)).isoformat(),
            "requestId": request,
            "apiBlockIndex": block,
            "message": {
                "id": f"msg_{request}",
                "model": model,
                "usage": dict(zip((
                    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens",
                ), values)),
            },
        })

    def session(self, account, project, name, *lines):
        return write_file(str(account / "projects" / project / name), "\n".join(lines) + "\n")

    def command(self, *args, env=None):
        result = self.run_orquesta("tokens", *args, env_extra=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if "--json" in args else result.stdout

    def seed(self):
        self.session(
            self.default, "-work-alpha", "session.jsonl",
            *(self.event("req1", "big", (2, 100, 1000, 50), block=block) for block in range(3)),
            self.event("req2", "small", (1, 10, 20, 5), days=1),
            "invalid json {{{",
            '{"type":"user","message":{"content":"hi"}}',
            self.event("old", "big", (999, 999, 999, 999), days=10),
            '{"type":"assistant","timestamp":"never","message":{"model":"x","usage":{}}}',
        )
        self.session(self.default, "-work-alpha", "session/subagents/agent-a1.jsonl",
                     self.event("sub1", "small", (3, 30, 300, 7)), self.event("sub2", "small", (4, 40, 400, 8)))
        self.session(self.default, "-work-alpha", "session/subagents/agent-a1.meta.json",
                     json.dumps({"agentType": "Explore"}))
        self.session(self.default, "-work-alpha", "session/subagents/agent-a2.jsonl",
                     self.event("sub3", "big", (5, 50, 500, 9)))
        self.session(self.default, "-work-alpha", "session/subagents/agent-a2.meta.json", "{}")
        self.session(self.default, "-work-alpha", "session/subagents/agent-a3.jsonl",
                     self.event("sub4", "big", (6, 60, 600, 10)))
        self.session(self.default, "-work-beta", "session2.jsonl", self.event("req3", "big", (20, 200, 2000, 100)))
        self.session(self.second, "-work-alpha", "session3.jsonl", self.event("req4", "big", (1, 1, 1, 1)))

    def test_aggregation_deduplication_dates_and_project_filter(self):
        self.seed()
        usage = self.command("--since", "7d", "--json")
        director = usage["director"]
        self.assertEqual(director["total"]["pedidos"], 3)
        self.assertEqual(director["total"]["entrada"], 23)
        self.assertEqual(director["modelos"]["big"]["cache_leida"], 3000)
        self.assertEqual(usage["subagentes"]["Explore"]["total"]["pedidos"], 2)
        self.assertEqual(usage["subagentes"]["subagente"]["total"]["pedidos"], 2)
        self.assertEqual(usage["total"]["total"]["pedidos"], 7)
        self.assertEqual(usage["total"]["total"]["salida"], 189)
        self.assertEqual(usage["cuentas"], ["default"])
        self.assertNotIn("formato", usage)
        for args, expected in (
            (("--project", "beta"), 1),
            (("--since", "30d"), 8),
            (("--since", (self.now + timedelta(days=2)).date().isoformat()), 0),
            (("--since", (self.now - timedelta(days=20)).date().isoformat()), 8),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.command(*args, "--json")["total"]["total"]["pedidos"], expected)

    def test_active_and_all_accounts_and_english_table(self):
        self.seed()
        all_usage = self.command("--all", "--json")
        self.assertEqual(all_usage["cuentas"], ["default", "second"])
        self.assertEqual(all_usage["total"]["total"]["pedidos"], 8)
        active = self.command("--json", env={"CLAUDE_CONFIG_DIR": str(self.second)})
        self.assertEqual(active["cuentas"], ["second"])
        self.assertEqual(active["total"]["total"]["pedidos"], 1)
        table = self.command()
        self.assertIn("\ndirector\n", table)
        self.assertIn("\nsubagents · Explore\n", table)
        self.assertIn("\nsubagents · subagent\n", table)
        self.assertIn("requests", table)
        self.assertIn("3,000", table)
        self.assertNotIn("Warning:", table)
        small = next(line.split() for line in table.splitlines() if line.startswith("  small "))
        self.assertEqual(small[1], "1")
        empty = self.command(env={"CLAUDE_CONFIG_DIR": os.path.join(self.tmp, "empty account")})
        self.assertIn("no usage", empty)

    def test_partial_and_unknown_formats_keep_known_tokens_and_report_missing_fields(self):
        self.session(
            self.default, "gamma", "session.jsonl",
            self.event("good", "big", (5, 50, 500, 9)),
            self.unknown("bad"),
            self.unknown("bad", block=1),
        )
        self.session(self.default, "gamma", "session/subagents/agent-g1.jsonl", self.unknown("sub-bad"))
        self.session(self.default, "gamma", "session/subagents/agent-g1.meta.json", '{"agentType":"Explore"}')
        result = self.command("--json")
        total = result["director"]["total"]
        self.assertEqual(total["pedidos"], 1)
        self.assertEqual(total["cache_escrita"] + total["entrada"] + total["salida"], 64)
        self.assertEqual(result["formato"]["total"], {
            "respuestas": 2, "falta": ["message.usage.input_tokens"],
        })
        self.assertEqual({role: data["respuestas"] for role, data in result["formato"]["por_rol"].items()},
                         {"Explore": 1, "director": 1})
        self.assertEqual(result["subagentes"]["Explore"]["total"]["pedidos"], 0)
        detail = "unknown format (missing message.usage.input_tokens) · check with orquesta formats"
        text = self.command()
        self.assertIn(f"\nsubagents · Explore\n  {detail}\n", text)
        self.assertIn(f"Warning: 2 responses with {detail}\n", text)
        big = next(line.split() for line in text.splitlines() if line.startswith("  big "))
        self.assertEqual(big[1], "1")

        self.session(self.second, "delta", "session.jsonl", self.unknown("only-bad"))
        text = self.command(env={"CLAUDE_CONFIG_DIR": str(self.second)})
        self.assertIn(f"\ndirector\n  {detail}\n", text)
        self.assertNotIn("no usage", text)
        self.assertIn(f"Warning: 1 response with {detail}\n", text)
        missing = json.loads(self.unknown("no-usage"))
        del missing["message"]["usage"]
        self.session(self.second, "delta", "session.jsonl", self.unknown("only-bad"), json.dumps(missing))
        text = self.command(env={"CLAUDE_CONFIG_DIR": str(self.second)})
        self.assertIn("Warning: 2 responses with unknown format (missing message.usage.input_tokens, message.usage)", text)

    def unknown(self, request, block=0):
        event = json.loads(self.event(request, "big", (1, 7, 0, 5), block=block))
        del event["message"]["usage"]["input_tokens"]
        return json.dumps(event)

    def cost_state(self, cost, added=10, removed=2, unknown=False):
        return json.dumps({
            "type": "cost-state", "sessionId": "s", "totalCostUSD": cost, "totalLinesAdded": added,
            "totalLinesRemoved": removed, "hasUnknownModelCost": unknown, "modelUsage": {},
        })

    def compact(self):
        return json.dumps({"type": "system", "subtype": "compact_boundary", "compactMetadata": {}})

    def with_cwd(self, line, cwd):
        data = json.loads(line)
        data["cwd"] = cwd
        return json.dumps(data)

    def seed_sessions(self):
        self.session(
            self.default, "-work-repo", "costly.jsonl",
            self.with_cwd(self.event("a1", "big", (1, 100, 1000, 5), days=2), "/work/repo/.claude/worktrees/feature/plugin"),
            self.with_cwd(self.event("a2", "big", (2, 200, 3000, 5), days=1), "/work/repo/.claude/worktrees/feature/plugin"),
            self.event("a2", "big", (2, 200, 3000, 5), days=1, block=1),
            self.event("a3", "big", (3, 300, 5000, 5)),
            self.compact(), self.compact(),
            self.cost_state(50.0, 1234, 56),
        )
        self.session(self.default, "-work-repo", "costly/subagents/agent-x.jsonl", self.event("s1", "big", (9, 9, 9, 9)))
        self.session(self.default, "-work-repo", "costly/subagents/agent-x.meta.json", "{}")
        self.session(self.default, "-work-beta", "cheap.jsonl",
                     self.with_cwd(self.event("b1", "big", (1, 1, 1, 1)), "C:\\work\\beta\\.worktrees\\staging\\pr-b"), self.cost_state(5.5))
        self.session(self.default, "-work-beta", "nocost.jsonl", self.event("c1", "big", (1, 1, 1, 1)),
                     self.event("c2", "big", (1, 1, 1, 1)), self.event("c3", "big", (1, 1, 1, 1)))
        self.session(self.default, "-work-beta", "unknowncost.jsonl",
                     self.with_cwd(self.event("d1", "big", (1, 1, 1, 1)), "/work/delta/"),
                     self.cost_state(99.0, unknown=True))

    def test_sessions_rows_order_and_fields(self):
        self.seed_sessions()
        result = self.command("--sessions", "--json")
        self.assertEqual(result["accounts"], ["default"])
        self.assertIsNone(result["project"])
        self.assertNotIn("unknown_format", result)
        rows = result["sessions"]
        self.assertEqual([row["session"] for row in rows], ["costly", "cheap", "nocost", "unknowncost"])
        costly, cheap, nocost, unknowncost = rows
        self.assertEqual(costly["project"], "repo/feature")
        self.assertEqual(costly["api_usd"], 50.0)
        self.assertEqual(costly["requests"], 3)
        self.assertEqual(costly["context_p50"], 3202)
        self.assertEqual(costly["context_first"], 1101)
        self.assertEqual(costly["compactions"], 2)
        self.assertEqual((costly["lines_added"], costly["lines_removed"]), (1234, 56))
        self.assertEqual(costly["started"], (self.now - timedelta(days=2)).astimezone().strftime("%Y-%m-%d"))
        self.assertEqual(cheap["project"], "beta/staging")
        self.assertEqual(nocost["project"], "unknown")
        self.assertEqual(unknowncost["project"], "delta")
        self.assertIsNone(nocost["api_usd"])
        self.assertIsNone(nocost["lines_added"])
        self.assertIsNone(unknowncost["api_usd"])
        self.assertEqual(unknowncost["lines_added"], 10)

    def test_sessions_count_requests_older_than_since(self):
        self.session(self.default, "-work-old", "long.jsonl",
                     self.event("o1", "big", (1, 1, 1, 1), days=20), self.event("o2", "big", (1, 1, 1, 1)))
        row = self.command("--sessions", "--since", "1d", "--json")["sessions"][0]
        self.assertEqual(row["requests"], 2)
        self.assertEqual(row["started"], (self.now - timedelta(days=20)).astimezone().strftime("%Y-%m-%d"))

    def test_sessions_last_cost_state_wins(self):
        self.session(self.default, "-work-repo", "resumed.jsonl", self.event("r1", "big", (1, 1, 1, 1)),
                     self.cost_state(1.0, 1, 1), self.event("r2", "big", (1, 1, 1, 1)), self.cost_state(7.0, 5, 3))
        row = self.command("--sessions", "--json")["sessions"][0]
        self.assertEqual((row["api_usd"], row["lines_added"], row["lines_removed"]), (7.0, 5, 3))

    def test_sessions_all_keeps_the_copy_with_more_requests(self):
        self.session(self.default, "-work-repo", "same.jsonl", self.event("x1", "big", (1, 1, 1, 1)))
        self.session(self.second, "-work-repo", "same.jsonl", self.event("x1", "big", (1, 1, 1, 1)),
                     self.event("x2", "big", (1, 1, 1, 1)))
        rows = self.command("--sessions", "--all", "--json")["sessions"]
        self.assertEqual([(row["account"], row["requests"]) for row in rows], [("second", 2)])

    def test_sessions_text_table(self):
        self.seed_sessions()
        text = self.command("--sessions", "--project", "repo")
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("Director sessions since "))
        self.assertTrue(lines[0].endswith(" · default · project «repo»"))
        self.assertEqual(lines[1], "")
        self.assertEqual(lines[2].split(), ["started", "account", "project", "API", "USD", "requests", "context",
                                            "p50", "first", "context", "compactions", "lines"])
        self.assertEqual(lines[3].split()[1:], ["default", "repo/feature", "50.00", "3", "3,202", "1,101", "2", "+1,234", "-56"])
        self.assertEqual(lines[-1], "1 session")
        rows = [line.split() for line in self.command("--sessions").splitlines()[3:7]]
        self.assertEqual([row[3] for row in rows], ["50.00", "5.50", "unknown", "unknown"])
        self.assertEqual([row[-1] for row in rows[2:]], ["unknown", "-2"])
        empty = self.command("--sessions", env={"CLAUDE_CONFIG_DIR": os.path.join(self.tmp, "empty account")})
        self.assertIn("\n  no sessions\n", empty)
        self.assertTrue(empty.endswith("0 sessions\n"))

    def test_sessions_text_shows_ten_rows_and_json_lists_all(self):
        for index in range(11):
            self.session(self.default, "-work-many", f"s{index}.jsonl",
                         self.event(f"m{index}", "big", (1, 1, 1, 1)), self.cost_state(float(index)))
        text = self.command("--sessions")
        lines = text.splitlines()
        self.assertEqual(len(lines), 2 + 1 + 10 + 2)
        self.assertEqual(lines[-1], "11 sessions · --json lists all")
        self.assertEqual(len(self.command("--sessions", "--json")["sessions"]), 11)

    def test_sessions_report_unknown_format(self):
        self.session(self.default, "gamma", "session.jsonl", self.event("good", "big", (1, 1, 1, 1)), self.unknown("bad"))
        result = self.command("--sessions", "--json")
        self.assertEqual(result["unknown_format"], {"responses": 1, "missing": ["message.usage.input_tokens"]})
        self.assertIn("Warning: 1 response with unknown format (missing message.usage.input_tokens)",
                      self.command("--sessions"))

    def test_usage_errors(self):
        for args in (("--since", "never"), ("--other",), ("--project", "--json")):
            result = self.run_orquesta("tokens", *args)
            self.assertEqual((result.returncode, result.stdout), (64, ""))
            self.assertIn("orquesta tokens: usage:", result.stderr)
