import json
import os
import shutil
import sys
from pathlib import Path
from unittest import mock, skipUnless

from support import IS_WINDOWS, OrquestaTestCase, write_file

import cmd_formats


def write_fixture(claude, codex, *mutaciones):
    for carpeta in (claude, codex):
        shutil.rmtree(carpeta, ignore_errors=True)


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
    ], 2000000000)
    subagentes = os.path.join(proyecto, "sesion", "subagents")
    escribir(os.path.join(subagentes, "agent-a1.jsonl"), [respuesta("sub1")], 1900000000)
    escribir(os.path.join(subagentes, "agent-a1.meta.json"), [mutado("meta", {"agentType": "Explore"})], 1900000000)
    escribir(os.path.join(claude, "orquesta-cuota.json"), [mutado("cuota", {
        "five_hour": {"used_percentage": 10, "resets_at": 1893456000},
        "seven_day": {"used_percentage": 20, "resets_at": 1893456000},
        "actualizado": 1,
    })])


    def contexto():
        return mutado("contexto", {"model": "gpt-x", "effort": "high"})


    def conteo(usado, *tipos):
        documento = {
            "type": "token_count",
            "info": {"total_token_usage": {"input_tokens": 10, "cached_input_tokens": 5, "output_tokens": 3,
                                           "reasoning_output_tokens": 1, "total_tokens": 13}},
            "rate_limits": {"primary": {"used_percent": usado, "window_minutes": 10080, "resets_at": 1893456000},
                            "secondary": None, "plan_type": "pro"},
        }
        for tipo in ("conteo", *tipos):
            mutado(tipo, documento)
        return documento


    def sesion(identificador, **extra):
        if "id-raro" in mutaciones:
            return mutado("sesion", {"id": [identificador], **{clave: [valor] for clave, valor in extra.items()}})
        return mutado("sesion", {"id": identificador, **extra})


    sin_payload = "sin-payload" in mutaciones
    escenario = next((m.partition(":")[2] for m in mutaciones if m.startswith("escenario:")), "base")


    def linea(tipo, payload):
        return {"timestamp": "2026-01-01T00:00:00.000Z", "type": tipo, ("data" if sin_payload else "payload"): payload}


    def registro(dia, identificador, lineas, hora="00-00-00"):
        nombre = "rollout-2026-01-%sT%s-%s.jsonl" % (dia, hora, identificador)
        escribir(os.path.join(codex, "sessions", "2026", "01", dia, nombre), lineas)


    def sesion_normal(dia, identificador, hora="00-00-00", *tipos):
        registro(dia, identificador, [linea("session_meta", sesion(identificador)), linea("turn_context", contexto()),
                                      linea("event_msg", conteo(30.0, *tipos))], hora)


    def padre_de_revision(dia):
        registro(dia, "padre-de-revision", [linea("session_meta", sesion("revision"))])


    def hija_de_revision(dia):
        registro(dia, "hija", [linea("session_meta", sesion("hija", parent_thread_id="revision")),
                               linea("turn_context", contexto()), linea("event_msg", conteo(31.0, "conteo-hija"))])


    os.makedirs(codex, exist_ok=True)
    with open(os.path.join(codex, "auth.json"), "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write("{}\n")
    if escenario == "base":
        sin_conteo = "sin-conteo" in mutaciones
        registro("01", "padre", [linea("session_meta", sesion("padre")), linea("turn_context", contexto()),
                                 linea("event_msg", conteo(30.0)), linea("event_msg", {"type": "token_count", "info": None, "rate_limits": None})])
        registro("02", "hija", [linea("session_meta", sesion("hija", parent_thread_id="padre")), linea("turn_context", contexto()),
                                linea("event_msg", conteo(31.0))])
        actual = [linea("session_meta", sesion("actual")), linea("turn_context", contexto())]
        registro("03", "actual", actual if sin_conteo else actual + [linea("event_msg", conteo(32.0))])
    elif escenario == "revision-reciente":
        sesion_normal("01", "normal", "00-00-00", "conteo-normal")
        padre_de_revision("02")
        hija_de_revision("03")
    elif escenario == "hija-lejana":
        padre_de_revision("01")
        hija_de_revision("02")
        for orden in range(55):
            sesion_normal("03", "normal%02d" % orden, "10-00-%02d" % orden)
    elif escenario == "solo-revision":
        padre_de_revision("01")
        hija_de_revision("02")


class FormatsTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.claude = Path(self.tmp) / ".claude-test account"
        self.codex = Path(self.tmp) / ".codex-test account"
        self.env.update(
            ORQUESTA_ACCOUNTS=str(self.claude), ORQUESTA_CODEX_ACCOUNTS=str(self.codex),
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
        self.assertEqual(len(self.checks(output)), 8)
        self.assertTrue(all(line.endswith(": ok") for line in self.checks(output)), output)

    def fixture(self, *mutations):
        write_fixture(self.claude, self.codex, *mutations)

    def test_current_formats_versions_accounts_and_no_writes(self):
        self.fixture()
        before = {
            path: (path.read_bytes(), path.stat().st_mtime_ns)
            for root in (self.claude, self.codex) for path in root.rglob("*") if path.is_file()
        }
        output = self.formats()
        self.assert_all_ok(output)
        for item in ("claude: 9.9.9 (Claude Code)", "codex: codex-cli 9.9.9",
                     "Claude · test account", "Codex · codex-test account", "latest response: ok"):
            self.assertIn(item, output)
        after = {
            path: (path.read_bytes(), path.stat().st_mtime_ns)
            for root in (self.claude, self.codex) for path in root.rglob("*") if path.is_file()
        }
        self.assertEqual(after, before)

    def test_only_latest_transcript_meta_and_codex_entries_are_checked(self):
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
        old_rollout = self.codex / "sessions" / "2026" / "01" / "01" / "rollout-2026-01-01T00-00-00-padre.jsonl"
        write_file(old_rollout, old_rollout.read_text(encoding="utf-8").replace('"used_percent"', '"used"'))
        self.assert_all_ok(self.formats())

    def test_missing_payload_invalid_id_and_missing_count(self):
        self.fixture("sin-payload")
        output = self.formats(1)
        self.assertIn("turn_context: unknown format (missing turn_context.model)", output)
        self.assertIn("token_count: unknown format (missing event_msg.token_count)", output)
        self.fixture("id-raro")
        self.assertIn("session_meta: unknown format (missing session_meta.id)", self.formats(1))
        self.fixture("sin-conteo")
        self.assertIn("token_count: unknown format (missing event_msg.token_count)", self.formats(1))

    def test_review_child_is_selected_even_after_fifty_rollouts(self):
        self.fixture("escenario:revision-reciente")
        self.assert_all_ok(self.formats())
        self.fixture("escenario:revision-reciente", "conteo-normal:rate_limits.primary.used_percent")
        output = self.formats(1)
        self.assertIn("token_count: unknown format (missing rate_limits.primary.used_percent)", self.checks(output))
        self.assertIn("review child session · token_count: ok", self.checks(output))

        self.fixture("escenario:hija-lejana")
        self.assertIn("review child session · session_meta: ok", self.checks(self.formats()))
        self.fixture("escenario:hija-lejana", "conteo-hija:info.total_token_usage.input_tokens")
        output = self.checks(self.formats(1))
        self.assertIn("review child session · token_count: unknown format (missing info.total_token_usage.input_tokens)", output)
        self.assertIn("token_count: ok", output)

        self.fixture("escenario:solo-revision")
        self.assert_all_ok(self.formats())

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
            ("conteo:rate_limits.primary.used_percent", "token_count", "rate_limits.primary.used_percent"),
            ("conteo:info.total_token_usage.input_tokens", "token_count", "info.total_token_usage.input_tokens"),
            ("conteo:rate_limits", "token_count", "rate_limits"),
            ("conteo:info", "token_count", "info"),
            ("respuesta:message.usage.input_tokens", "latest response", "message.usage.input_tokens"),
            ("cuota:five_hour.used_percentage", "orquesta-cuota.json", "five_hour.used_percentage"),
            ("meta:agentType", "subagent (agent-*.meta.json)", "agentType"),
            ("contexto:model", "turn_context", "turn_context.model"),
            ("sesion:id", "session_meta", "session_meta.id"),
            ("respuesta:message.model", "latest response", "message.model"),
            ("respuesta:timestamp", "latest response", "timestamp"),
        ):
            with self.subTest(mutation=mutation):
                self.fixture(mutation)
                output = self.formats(1)
                self.assertIn("with unknown format", output)
                self.assertIn(f"{label}: unknown format (missing {field})", self.checks(output))
                if mutation.startswith("cuota:"):
                    self.assertEqual(sum("unknown format" in line for line in self.checks(output)), 1)

    def test_missing_review_child_sources_and_codex_account(self):
        self.fixture()
        shutil.rmtree(self.codex / "sessions" / "2026" / "01" / "02")
        output = self.checks(self.formats())
        self.assertIn("review child session · session_meta: no data", output)
        self.assertIn("review child session · token_count: no data", output)
        self.assertTrue(all(line.endswith(": ok") for line in output if not line.startswith("review child session")))
        shutil.rmtree(self.codex / "sessions")
        shutil.rmtree(self.claude)
        self.claude.mkdir()
        output = self.checks(self.formats())
        self.assertEqual(len(output), 8)
        self.assertTrue(all(line.endswith(": no data") for line in output))
        (self.codex / "auth.json").unlink()
        self.assertIn("Codex · no signed-in accounts", self.formats())

    def test_legacy_environment_config_and_usage(self):
        self.fixture()
        self.env["ORQUESTA_CUENTAS"] = self.env.pop("ORQUESTA_ACCOUNTS")
        self.env["ORQUESTA_CODEX_CUENTAS"] = self.env.pop("ORQUESTA_CODEX_ACCOUNTS")
        self.assert_all_ok(self.formats())
        self.env.pop("ORQUESTA_CODEX_CUENTAS")
        self.git("config", "--global", "orquesta.codexCuentas", str(self.codex))
        self.assert_all_ok(self.formats())
        result = self.run_orquesta("formats", "--unknown")
        self.assertEqual(result.returncode, 64)

    def test_missing_cli_versions(self):
        with mock.patch.object(cmd_formats, "which", return_value=None):
            self.assertEqual(cmd_formats.version_de("claude"), "not installed")
            self.assertEqual(cmd_formats.version_de("codex"), "not installed")

    @skipUnless(IS_WINDOWS, "Windows path lists with drive letters and spaces")
    def test_windows_account_paths_with_spaces_and_backslashes(self):
        self.fixture()
        other_claude = Path(self.tmp) / ".claude-second account"
        other_codex = Path(self.tmp) / ".codex-second account"
        write_fixture(other_claude, other_codex)
        self.env["ORQUESTA_ACCOUNTS"] = os.pathsep.join(map(str, (self.claude, other_claude)))
        self.env["ORQUESTA_CODEX_ACCOUNTS"] = os.pathsep.join(map(str, (self.codex, other_codex)))
        output = self.formats()
        self.assertEqual(len(self.checks(output)), 16)
        self.assertIn("Claude · second account", output)
        self.assertIn("Codex · codex-second account", output)
