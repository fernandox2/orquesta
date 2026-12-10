import json
import os
import shutil
import sys
from pathlib import Path
from unittest import mock, skipUnless

from support import IS_WINDOWS, OrquestaTestCase, write_file

import cmd_formats


def write_fixture(claude, *mutaciones):
    shutil.rmtree(claude, ignore_errors=True)


    def renombrar(documento, ruta):
        *camino, clave = ruta.split(".")
        actual = documento
        for parte in camino:
            actual = actual.get(parte) if isinstance(actual, dict) else None
        if isinstance(actual, dict) and clave in actual:
            actual[clave + "_cambiado"] = actual.pop(clave)


    def mutado(tipo, documento):
        for mutacion in mutaciones:
            destino, _, ruta = mutacion.partition(":")
            if destino == tipo:
                renombrar(documento, ruta)
        return documento


    def escribir(ruta, lineas, momento=None):
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w", encoding="utf-8", newline="\n") as archivo:
            for linea in lineas:
                archivo.write((linea if isinstance(linea, str) else json.dumps(linea)) + "\n")
        if momento is not None:
            os.utime(ruta, (momento, momento))


    def respuesta(pedido, modelo="modelo-x", **uso):
        base = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3, "output_tokens": 4}
        base.update(uso)
        return mutado("respuesta", {
            "type": "assistant", "timestamp": "2026-01-02T00:00:00.000Z", "requestId": pedido,
            "message": {"id": "msg_" + pedido, "model": modelo, "usage": base},
        })


    proyecto = os.path.join(claude, "projects", "-proyecto")
    escribir(os.path.join(proyecto, "sesion.jsonl"), [
        {"type": "user", "message": {"content": "hola"}},
        {"type": "assistant", "timestamp": "2026-01-01T00:00:00.000Z", "requestId": "viejo",
         "message": {"id": "msg_viejo", "model": "modelo-x", "usage": {}}},
        respuesta("nuevo"),
        {"type": "assistant", "timestamp": "2026-01-02T00:00:01.000Z", "requestId": "sintetico",
         "message": {"id": "msg_sintetico", "model": "<synthetic>", "usage": {}}},
        mutado("costo", {
            "type": "cost-state", "sessionId": "sesion", "totalCostUSD": 1.5, "totalLinesAdded": 3,
            "totalLinesRemoved": 1, "hasUnknownModelCost": False, "modelUsage": {},
        }),
    ], 2000000000)
    subagentes = os.path.join(proyecto, "sesion", "subagents")
    escribir(os.path.join(subagentes, "agent-a1.jsonl"), [respuesta("sub1")], 1900000000)
    escribir(os.path.join(subagentes, "agent-a1.meta.json"), [mutado("meta", {"agentType": "Explore"})], 1900000000)
    escribir(os.path.join(claude, "orquesta-cuota.json"), [mutado("cuota", {
        "five_hour": {"used_percentage": 10, "resets_at": 1893456000},
        "seven_day": {"used_percentage": 20, "resets_at": 1893456000},
        "actualizado": 1,
    })])


class FormatsTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.claude = Path(self.tmp) / ".claude-test account"
        self.env.update(
            ORQUESTA_ACCOUNTS=str(self.claude),
            ORQUESTA_PYTHON=sys.executable,
        )
        self.fake("claude", 'print("9.9.9 (Claude Code)")')
        self.fake("codex", 'print("codex-cli 9.9.9")')

    def formats(self, status=0):
        result = self.run_orquesta("formats")
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def checks(self, output):
        return [line.strip() for line in output.splitlines() if line.startswith("  ")]

    def assert_all_ok(self, output):
        self.assertEqual(len(self.checks(output)), 4)
        self.assertTrue(all(line.endswith(": ok") for line in self.checks(output)), output)

    def fixture(self, *mutations):
        write_fixture(self.claude, *mutations)

    def test_current_formats_versions_accounts_and_no_writes(self):
        self.fixture()
        before = {
            path: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in self.claude.rglob("*") if path.is_file()
        }
        output = self.formats()
        self.assert_all_ok(output)
        for item in ("claude: 9.9.9 (Claude Code)", "Claude · test account", "latest response: ok"):
            self.assertIn(item, output)
        after = {
            path: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in self.claude.rglob("*") if path.is_file()
        }
        self.assertEqual(after, before)
        self.assertEqual(self.fake_calls("codex"), [])

    def test_only_latest_transcript_and_meta_are_checked(self):
        self.fixture()
        subagents = self.claude / "projects" / "-proyecto" / "sesion" / "subagents"
        transcript = subagents / "agent-a1.jsonl"
        original = transcript.read_text(encoding="utf-8")
        write_file(transcript, original.replace('"input_tokens"', '"entry"'))
        os.utime(transcript, (1900000000, 1900000000))
        self.assert_all_ok(self.formats())
        os.utime(transcript, (2100000000, 2100000000))
        self.assertIn("latest response: unknown format (missing message.usage.input_tokens)", self.formats(1))

        self.fixture()
        old_meta = Path(write_file(subagents / "agent-a2.meta.json", "{}\n"))
        os.utime(old_meta, (1800000000, 1800000000))
        self.assert_all_ok(self.formats())
        os.utime(old_meta, (2100000000, 2100000000))
        self.assertIn("subagent (agent-*.meta.json): unknown format (missing agentType)", self.formats(1))

        self.fixture()

    def test_quota_snapshot_keeps_exact_missing_field_and_null_is_no_data(self):
        self.fixture()
        result = self.run_orquesta(
            "statusline", input='{"rate_limits":{"five_hour":{"resets_at":1893456000}}}',
            env_extra={"CLAUDE_CONFIG_DIR": str(self.claude)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        output = self.checks(self.formats(1))
        self.assertIn("orquesta-cuota.json: unknown format (missing rate_limits.five_hour.used_percentage)", output)

        self.fixture()
        write_file(self.claude / "orquesta-cuota.json", '{"five_hour":null,"seven_day":null,"actualizado":1}')
        self.assertIn("orquesta-cuota.json: no data", self.checks(self.formats()))

    def test_schema_changes_report_one_precise_check(self):
        for mutation, label, field in (
            ("respuesta:message.usage.input_tokens", "latest response", "message.usage.input_tokens"),
            ("cuota:five_hour.used_percentage", "orquesta-cuota.json", "five_hour.used_percentage"),
            ("meta:agentType", "subagent (agent-*.meta.json)", "agentType"),
            ("respuesta:message.model", "latest response", "message.model"),
            ("respuesta:timestamp", "latest response", "timestamp"),
            ("costo:totalCostUSD", "session cost (cost-state)", "totalCostUSD"),
        ):
            with self.subTest(mutation=mutation):
                self.fixture(mutation)
                output = self.formats(1)
                self.assertIn("with unknown format", output)
                self.assertIn(f"{label}: unknown format (missing {field})", self.checks(output))
                if mutation.startswith("cuota:"):
                    self.assertEqual(sum("unknown format" in line for line in self.checks(output)), 1)

    def test_cost_state_is_searched_in_recent_director_transcripts(self):
        self.fixture()
        project = self.claude / "projects" / "-proyecto"
        newest = Path(write_file(project / "otra.jsonl", '{"type":"user","message":{"content":"hola"}}\n'))
        os.utime(newest, (2100000000, 2100000000))
        self.assertIn("session cost (cost-state): ok", self.checks(self.formats()))

        self.fixture("costo:totalCostUSD")
        newest = Path(write_file(project / "otra.jsonl", '{"type":"user","message":{"content":"hola"}}\n'))
        os.utime(newest, (2100000000, 2100000000))
        self.assertIn("session cost (cost-state): unknown format (missing totalCostUSD)", self.checks(self.formats(1)))

    def test_missing_cost_state_is_no_data(self):
        self.fixture()
        session = self.claude / "projects" / "-proyecto" / "sesion.jsonl"
        lines = [line for line in session.read_text(encoding="utf-8").splitlines() if "cost-state" not in line]
        write_file(session, "\n".join(lines) + "\n")
        os.utime(session, (2000000000, 2000000000))
        self.assertIn("session cost (cost-state): no data", self.checks(self.formats()))

    def test_legacy_environment_config_and_usage(self):
        self.fixture()
        self.env["ORQUESTA_CUENTAS"] = self.env.pop("ORQUESTA_ACCOUNTS")
        self.assert_all_ok(self.formats())
        self.assert_all_ok(self.formats())
        result = self.run_orquesta("formats", "--unknown")
        self.assertEqual(result.returncode, 64)

    def test_missing_cli_versions(self):
        with mock.patch.object(cmd_formats, "which", return_value=None):
            self.assertEqual(cmd_formats.version_de("claude"), "not installed")

    @skipUnless(IS_WINDOWS, "Windows path lists with drive letters and spaces")
    def test_windows_account_paths_with_spaces_and_backslashes(self):
        self.fixture()
        other_claude = Path(self.tmp) / ".claude-second account"
        write_fixture(other_claude)
        self.env["ORQUESTA_ACCOUNTS"] = os.pathsep.join(map(str, (self.claude, other_claude)))
        output = self.formats()
        self.assertEqual(len(self.checks(output)), 8)
        self.assertIn("Claude · second account", output)
