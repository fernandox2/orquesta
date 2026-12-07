import datetime
import json
import os
import sys
import time
from pathlib import Path
from unittest import skipIf, skipUnless

from support import IS_WINDOWS, OrquestaTestCase, write_file


def iso(epoca):
    return datetime.datetime.fromtimestamp(epoca, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_known_fixture(datos, cuenta_a, cuenta_b, base):
    ahora = int(time.time())
    cierre = ahora - 86400


    def tarea(nombre):
        return os.path.join(base, nombre)


    def evento(nombre, quien, segundos_antes, **campos):
        return {"v": 1, "ts": iso(cierre - segundos_antes), "evento": nombre, "repo": base,
                "tarea": tarea(quien), "worktree": campos.pop("worktree", tarea(quien)), "rama": "feat/" + quien, **campos}


    def cierre_de(quien, clase, implementador, rondas, hallazgos, ci, comparacion=None, hallazgos_revisor=None):
        return evento("cierre", quien, 0, clase=clase, implementador=implementador, rondas=rondas,
                      hallazgos=hallazgos, hallazgos_revisor=hallazgos_revisor, comparacion=comparacion,
                      pr=None, ci_primer_intento=ci)


    def revision(quien, entrada, cache, salida, antes, despues):
        return evento("revision", quien, 1800, cuenta="codex", modelo="m", esfuerzo="high", sesion="r",
                      segundos=30, salida="ok", codigo=0,
                      tokens={"entrada": entrada, "cache": cache, "salida": salida, "razonamiento": 0},
                      cuota_antes=antes, cuota_despues=despues, informe="")


    def verificacion(quien, comando, intento, ok, worktree=None, segundos_antes=10800):
        return evento("verificacion", quien, segundos_antes - intento, comando=comando, codigo=0 if ok else 1, ok=ok,
                      segundos=1.0, intento=intento, **({"worktree": worktree} if worktree else {}))


    def corrida(quien, entrada, cache, salida, antes, despues, worktree=None, segundos=60, segundos_antes=7200):
        return evento("codex", quien, segundos_antes, clase="normal", cuenta="codex", modelo="m", esfuerzo="high",
                      sesion="s", ronda=1, segundos=segundos, salida="ok", codigo=0,
                      tokens={"entrada": entrada, "cache": cache, "salida": salida, "razonamiento": 0},
                      cuota_antes=antes, cuota_despues=despues, archivos=[], informe="",
                      **({"worktree": worktree} if worktree else {}))


    def ventanas(cinco, reinicia_cinco, semanal, reinicia_semanal):
        return [{"minutos": 300, "usado": cinco, "reinicia": reinicia_cinco},
                {"minutos": 10080, "usado": semanal, "reinicia": reinicia_semanal}]


    eventos = [
        verificacion("s1", "npm test", 1, False), verificacion("s1", "npm test", 2, True),
        verificacion("s1", "lint", 1, True),
        verificacion("s2", "npm test", 1, True),
        verificacion("c1", "npm test", 1, True),
        verificacion("c2", "npm test", 1, True),
        verificacion("k1", "npm test", 1, False),
        verificacion("k1", "npm test", 1, True, worktree=tarea("k1") + "--codex"),
        corrida("c1", 1000, 400, 200, ventanas(10, 100, 20, 900), ventanas(15, 100, 22, 900)),
        corrida("c1", 500, 100, 100, ventanas(15, 100, 22, 900), ventanas(12, 200, 23, 900), segundos_antes=3600),
        corrida("c2", 2000, 500, 300, ventanas(20, 100, 23, 900), ventanas(25, 100, 24, 900)),
        corrida("k1", 3000, 1000, 500, ventanas(5, 100, 5, 900), ventanas(8, 100, 6, 900),
                worktree=tarea("k1") + "--codex", segundos=120),
        revision("c1", 800, 300, 100, ventanas(12, 200, 23, 900), ventanas(14, 200, 24, 900)),
        revision("s1", 400, 0, 100, ventanas(5, 200, 5, 900), ventanas(6, 200, 5, 900)),
        cierre_de("s1", "normal", "sonnet", 1, 2, True, hallazgos_revisor=1),
        cierre_de("s2", "normal", "sonnet", None, 0, False, hallazgos_revisor=3),
        cierre_de("c1", "normal", "codex", 2, 1, True, hallazgos_revisor=0),
        cierre_de("c2", "mecanico", "codex", 0, None, None),
        cierre_de("k1", "dificil", "codex", 1, 0, True,
                  {"ganador": "codex", "hallazgos_sonnet": 3, "hallazgos_codex": 0}),
    ]
    os.makedirs(datos, exist_ok=True)
    with open(os.path.join(datos, "metricas.jsonl"), "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write("esto no es json\n")
        for e in eventos:
            archivo.write(json.dumps(e) + "\n")


    def respuesta(pedido, cwd, antes, entrada, escrita, leida, salida):
        return json.dumps({"type": "assistant", "timestamp": iso(cierre - antes), "requestId": pedido, "cwd": cwd,
                           "message": {"id": "msg_" + pedido, "model": "modelo-x",
                                       "usage": {"input_tokens": entrada, "cache_creation_input_tokens": escrita,
                                                 "cache_read_input_tokens": leida, "output_tokens": salida}}})


    def escribir(ruta, lineas, meta=None):
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w", encoding="utf-8", newline="\n") as archivo:
            archivo.write("\n".join(lineas) + "\n")
        if meta:
            with open(ruta[: -len(".jsonl")] + ".meta.json", "w", encoding="utf-8", newline="\n") as archivo:
                json.dump({"agentType": meta}, archivo)


    proyecto_a = os.path.join(cuenta_a, "projects", "-base")
    escribir(os.path.join(proyecto_a, "sesion1.jsonl"), [
        respuesta("d1", tarea("s1"), 5000, 10, 100, 1000, 40),
        respuesta("d2", tarea("s1") + "/sub", 4900, 0, 50, 500, 50),
        respuesta("d3", tarea("s2"), 5000, 20, 80, 0, 100),
        respuesta("d4", tarea("c1"), 5000, 10, 10, 0, 30),
        respuesta("d5", tarea("c2"), 5000, 5, 5, 0, 10),
        respuesta("d6", tarea("k1"), 5000, 10, 40, 0, 50),
        respuesta("d7", base + "/otro", 5000, 999, 999, 999, 999),
        respuesta("d8", tarea("s1"), 20 * 86400, 777, 777, 777, 777),
        respuesta("d9", tarea("s1") + "-vecina", 5000, 888, 888, 888, 888),
        "no es json",
    ])
    proyecto_b = os.path.join(cuenta_b, "projects", "-base", "sesion2", "subagents")
    implementador = "orquesta:implementador"
    escribir(os.path.join(proyecto_b, "agent-1.jsonl"), [respuesta("i1", tarea("s1"), 6000, 100, 400, 2000, 500)], implementador)
    escribir(os.path.join(proyecto_b, "agent-2.jsonl"), [respuesta("i2", tarea("s2"), 6000, 50, 250, 0, 200)], implementador)
    escribir(os.path.join(proyecto_b, "agent-3.jsonl"), [
        respuesta("i3", tarea("k1"), 7200, 100, 400, 0, 500),
        respuesta("i4", tarea("k1"), 6600, 0, 0, 0, 200),
    ], implementador)
    escribir(os.path.join(proyecto_b, "agent-4.jsonl"), [respuesta("o1", tarea("s1"), 6000, 7, 0, 0, 3)], "Explore")

    with open(os.path.join(datos, "cuota.jsonl"), "w", encoding="utf-8", newline="\n") as archivo:
        for desplazamiento, usado, reinicia in (
            (-8 * 86400, 50, ahora - 4 * 86400),
            (-8 * 86400 + 600, 40, ahora - 4 * 86400),
            (-86400, 10, ahora + 3 * 86400),
            (-3600, 30, ahora + 3 * 86400),
            (-600, 20, ahora + 3 * 86400),
        ):
            archivo.write(json.dumps({"v": 1, "ts": iso(ahora + desplazamiento), "plataforma": "claude", "cuenta": "cuenta1",
                                      "ventanas": {"five_hour": {"used_percentage": 1, "resets_at": ahora},
                                                   "seven_day": {"used_percentage": usado, "resets_at": reinicia}}}) + "\n")


def write_unknown_fixture(datos, cuenta, base):
    cierre = int(time.time()) - 86400
    FALTA = {"estado": "desconocido", "falta": ["info.total_token_usage.input_tokens"]}


    def tarea(nombre):
        return os.path.join(base, nombre)


    def evento(nombre, quien, segundos_antes, **campos):
        return {"v": 1, "ts": iso(cierre - segundos_antes), "evento": nombre, "repo": base, "tarea": tarea(quien),
                "worktree": tarea(quien), "rama": "feat/" + quien, **campos}


    def corrida(quien, tokens, segundos_antes=7200, **extra):
        return evento("codex", quien, segundos_antes, clase="normal", cuenta="codex", modelo="m", esfuerzo="high",
                      sesion="s", ronda=1, segundos=60, salida="ok", codigo=0, tokens=tokens, cuota_antes=None,
                      cuota_despues=None, archivos=[], informe="", **extra)


    def revision(quien, tokens, **extra):
        return evento("revision", quien, 1800, cuenta="codex", modelo="m", esfuerzo="high", sesion="r", segundos=30,
                      salida="ok", codigo=0, tokens=tokens, cuota_antes=None, cuota_despues=None, informe="", **extra)


    def cierre_de(quien, implementador, comparacion=None):
        return evento("cierre", quien, 0, clase="normal", implementador=implementador, rondas=0, hallazgos=0,
                      hallazgos_revisor=None, comparacion=comparacion, pr=None, ci_primer_intento=True)


    eventos = [
        corrida("c1", {"entrada": 1000, "cache": 400, "salida": 200, "razonamiento": 0}),
        corrida("c1", None, 3600, formato=FALTA),
        revision("c1", None, formato=FALTA),
        corrida("c2", None, formato=FALTA),
        corrida("k1", {"entrada": 2000, "cache": 500, "salida": 300, "razonamiento": 0}, worktree=tarea("k1") + "--codex"),
        cierre_de("s1", "sonnet"),
        cierre_de("s2", "sonnet"),
        cierre_de("s3", "sonnet"),
        cierre_de("s4", "sonnet"),
        cierre_de("c1", "codex"),
        cierre_de("c2", "codex"),
        cierre_de("k1", "codex", {"ganador": "codex", "hallazgos_sonnet": 1, "hallazgos_codex": 0}),
    ]
    os.makedirs(datos, exist_ok=True)
    with open(os.path.join(datos, "metricas.jsonl"), "w", encoding="utf-8", newline="\n") as archivo:
        for e in eventos:
            archivo.write(json.dumps(e) + "\n")


    def respuesta(pedido, cwd, antes, **uso):
        completo = {"input_tokens": 10, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000,
                    "output_tokens": 40}
        completo.update(uso)
        return json.dumps({"type": "assistant", "timestamp": iso(cierre - antes), "requestId": pedido, "cwd": cwd,
                           "message": {"id": "msg_" + pedido, "model": "modelo-x", "usage": completo}})


    def sin_entrada(pedido, cwd, antes):
        texto = json.loads(respuesta(pedido, cwd, antes))
        del texto["message"]["usage"]["input_tokens"]
        return json.dumps(texto)


    proyecto = os.path.join(cuenta, "projects", "-base")
    subagentes = os.path.join(proyecto, "sesion", "subagents")
    os.makedirs(subagentes, exist_ok=True)
    with open(os.path.join(proyecto, "sesion.jsonl"), "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write(respuesta("d1", tarea("c1"), 5000) + "\n")
        archivo.write(sin_entrada("d2", tarea("c1"), 4900) + "\n")
        for pedido, quien in (("d3", "s2"), ("d4", "s3"), ("d5", "k1"), ("d6", "s4")):
            archivo.write(respuesta(pedido, tarea(quien), 5000) + "\n")


    def implementador(numero, lineas):
        with open(os.path.join(subagentes, "agent-%d.jsonl" % numero), "w", encoding="utf-8", newline="\n") as archivo:
            archivo.write("\n".join(lineas) + "\n")
        with open(os.path.join(subagentes, "agent-%d.meta.json" % numero), "w", encoding="utf-8", newline="\n") as archivo:
            json.dump({"agentType": "orquesta:implementador"}, archivo)


    implementador(1, [sin_entrada("i1", tarea("s1"), 6000)])
    implementador(2, [sin_entrada("i2", tarea("s2"), 6000)])
    implementador(3, [respuesta("i3", tarea("s3"), 6000, input_tokens=100, cache_creation_input_tokens=400,
                                cache_read_input_tokens=2000, output_tokens=500)])
    implementador(4, [sin_entrada("i4", tarea("k1"), 6000)])
    implementador(5, [respuesta("i5", tarea("s4"), 6000, input_tokens=1, cache_creation_input_tokens=2,
                                cache_read_input_tokens=0, output_tokens=3), sin_entrada("i6", tarea("s4"), 5900)])


def write_small_sample(datos, base):
    cierre = int(time.time()) - 86400
    FALTA = {"estado": "desconocido", "falta": ["info.total_token_usage.input_tokens"]}


    def evento(nombre, quien, segundos_antes, **campos):
        tarea = os.path.join(base, quien)
        return {"v": 1, "ts": iso(cierre - segundos_antes), "evento": nombre, "repo": base, "tarea": tarea,
                "worktree": tarea, "rama": "feat/" + quien, **campos}


    eventos = []
    for orden in range(1, 6):
        quien = "m%d" % orden
        tokens = {"entrada": 1000, "cache": 400, "salida": 200, "razonamiento": 0} if orden == 1 else None
        eventos.append(evento("codex", quien, 7200, clase="normal", cuenta="codex", modelo="m", esfuerzo="high",
                              sesion="s", ronda=1, segundos=60, salida="ok", codigo=0, tokens=tokens, cuota_antes=None,
                              cuota_despues=None, archivos=[], informe="", **({} if tokens else {"formato": FALTA})))
        eventos.append(evento("cierre", quien, 0, clase="normal", implementador="codex", rondas=0, hallazgos=0,
                              hallazgos_revisor=None, comparacion=None, pr=None, ci_primer_intento=True))
    os.makedirs(datos, exist_ok=True)
    with open(os.path.join(datos, "metricas.jsonl"), "w", encoding="utf-8", newline="\n") as archivo:
        for e in eventos:
            archivo.write(json.dumps(e) + "\n")


class MetricsTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "main repo"), remote=False))
        self.task = Path(self.tmp) / "task with spaces"
        self.git("worktree", "add", "-qb", "feat/metrics", str(self.task), cwd=self.repo)
        self.data = Path(self.env["ORQUESTA_DATA"])
        self.log = self.data / "metricas.jsonl"
        self.account_a = Path(self.tmp) / "account A"
        self.account_b = Path(self.tmp) / "account B"
        self.env["ORQUESTA_ACCOUNTS"] = os.pathsep.join(map(str, (self.account_a, self.account_b)))
        self.env["ORQUESTA_PYTHON"] = sys.executable
        self.runs = Path(write_file(Path(self.tmp) / "runs.json", "[]"))
        self.fake("gh", f"""
            from pathlib import Path
            if os.environ.get("ORQUESTA_TEST_GH_FAIL"):
                sys.exit(1)
            if ARGV[:2] == ["pr", "view"]:
                print(json.dumps({{"number": 12, "url": "https://example.test/pull/12"}}))
            elif ARGV[:2] == ["run", "list"]:
                print(Path({str(self.runs)!r}).read_text(encoding="utf-8"))
            else:
                sys.exit(2)
            """)

    def metrics(self, *args, cwd=None, status=0, env_extra=None):
        result = self.run_orquesta("metrics", *args, cwd=cwd or self.task, env_extra=env_extra)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result

    def events(self, kind=None):
        if not self.log.is_file():
            return []
        entries = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        return [entry for entry in entries if not kind or entry["evento"] == kind]

    def last(self, kind):
        return self.events(kind)[-1]

    def close(self, *extra, clase="normal", implementer="sonnet", **options):
        return self.metrics("close", "--class", clase, "--implementer", implementer, *extra, **options)

    def report(self, *args, **options):
        return json.loads(self.metrics("report", "--json", *args, **options).stdout)

    def test_verify_exit_status_argv_and_attempt_history(self):
        self.fake("project-check", 'sys.exit(3 if ARGV == ["fails"] else 0)')
        for arg, status in (("fails", 3), ("passes", 0), ("fails", 3), ("passes", 0), ("passes", 0)):
            self.metrics("verify", "--", "project-check", arg, status=status)

        events = self.events("verificacion")
        failed = events[0]
        self.assertEqual(
            tuple(failed[key] for key in ("evento", "comando", "codigo", "ok", "intento", "tarea", "worktree", "rama")),
            ("verificacion", "project-check fails", 3, False, 1, str(self.task), str(self.task), "feat/metrics"),
        )
        self.assertEqual(events[1]["v"], 1)
        self.assertRegex(events[1]["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(events[1]["repo"], str(self.repo))
        self.assertEqual([event["intento"] for event in events], [1, 1, 2, 2, 3])
        self.metrics("verify", "--", "nonexistent-orquesta-fixture", status=127)
        missing = self.last("verificacion")
        self.assertEqual((missing["codigo"], missing["ok"]), (127, False))
        self.metrics("verify", status=64)
        self.metrics("verify", "--", status=64)

    def test_verify_outside_repo_preserves_stdout_and_does_not_record(self):
        self.fake("project-check", 'sys.stdout.buffer.write(b"hello\\n"); sys.stdout.flush(); sys.exit(5)')
        self.metrics("verify", "--", "project-check", status=5)
        before = self.log.read_bytes()
        result = self.metrics("verify", "--", "project-check", cwd=self.tmp, status=5)
        self.assertEqual(result.stdout, "hello\n")
        self.assertIn("without recording metrics", result.stderr)
        self.assertEqual(self.log.read_bytes(), before)

    @skipIf(IS_WINDOWS, "uses the POSIX sh executable")
    def test_verify_records_the_quoted_shell_command(self):
        self.metrics("verify", "--", "sh", "-c", "exit 3", status=3)
        self.assertEqual(self.last("verificacion")["comando"], "sh -c 'exit 3'")

    @skipUnless(IS_WINDOWS, "Windows npm.cmd executable resolution")
    def test_windows_verify_resolves_npm_cmd_and_returns_three(self):
        self.fake("npm", "sys.exit(3)")
        self.assertTrue((Path(self.bin) / "npm.cmd").is_file())
        self.metrics("verify", "--", "npm", "test with spaces", status=3)
        self.assertEqual(self.fake_calls("npm")[0]["argv"], ["test with spaces"])
        self.assertEqual(self.last("verificacion")["codigo"], 3)

    def test_close_first_ci_head_pr_and_legacy_class(self):
        runs = [
            {"headSha": "zzz", "conclusion": "", "status": "in_progress", "createdAt": "2026-01-01T09:00:00Z"},
            {"headSha": "bbb", "conclusion": "success", "status": "completed", "createdAt": "2026-01-01T11:00:00Z"},
            {"headSha": "aaa", "conclusion": "success", "status": "completed", "createdAt": "2026-01-01T10:05:00Z"},
            {"headSha": "aaa", "conclusion": "failure", "status": "completed", "createdAt": "2026-01-01T10:00:00Z"},
        ]
        write_file(self.runs, json.dumps(runs))
        result = self.close("--rounds", "2", "--findings", "1")
        event = self.last("cierre")
        self.assertIs(event["ci_primer_intento"], False)
        self.assertEqual(event["pr"], {"numero": 12, "url": "https://example.test/pull/12"})
        self.assertEqual(tuple(event[key] for key in ("clase", "implementador", "rondas", "hallazgos", "comparacion")),
                         ("normal", "sonnet", 2, 1, None))
        self.assertIn("Closure recorded: task with spaces · class normal · sonnet", result.stdout)
        self.assertEqual(self.fake_calls("gh")[1]["argv"][:4], ["run", "list", "--branch", "feat/metrics"])

        runs[3]["conclusion"] = "skipped"
        runs[1]["conclusion"] = "failure"
        write_file(self.runs, json.dumps(runs))
        result = self.close(clase="mecánico", implementer="director")
        event = self.last("cierre")
        self.assertIs(event["ci_primer_intento"], True)
        self.assertEqual(event["clase"], "mecanico")
        self.assertIsNone(event["rondas"])
        self.assertIn("class mechanical", result.stdout)

    def test_close_gh_failure_and_no_ci(self):
        self.close(env_extra={"ORQUESTA_TEST_GH_FAIL": "1"})
        event = self.last("cierre")
        self.assertIsNone(event["pr"])
        self.assertIsNone(event["ci_primer_intento"])
        calls = self.fake_calls("gh")
        self.close("--no-ci")
        event = self.last("cierre")
        self.assertIsNone(event["pr"])
        self.assertIsNone(event["ci_primer_intento"])
        self.assertEqual(self.fake_calls("gh"), calls)

    def test_close_reviewer_findings_and_usage(self):
        result = self.close("--findings", "1", "--reviewer-findings", "2", "--no-ci")
        self.assertEqual(self.last("cierre")["hallazgos_revisor"], 2)
        self.assertIn("findings 1 · reviewer findings 2 ·", result.stdout)
        self.close("--reviewer-findings", "0", "--no-ci")
        self.assertEqual(self.last("cierre")["hallazgos_revisor"], 0)
        result = self.close("--no-ci")
        self.assertIsNone(self.last("cierre")["hallazgos_revisor"])
        self.assertIn("reviewer findings — ·", result.stdout)
        self.close("--reviewer-findings", "many", status=64)
        self.close(clase="unknown", status=64)
        self.metrics("close", "--class", "normal", status=64)
        self.close("--winner", "codex", status=64)
        self.close("--no-ci", cwd=self.tmp, status=1)

    def test_close_counts_implementation_rounds_and_preserves_disk_aliases(self):
        records = [
            {"v": 1, "ts": "2026-01-01T00:00:00Z", "evento": "codex", "tarea": str(self.task),
             "worktree": worktree, "ronda": count}
            for count, worktree in ((1, str(self.task)), (2, str(self.task)), (3, str(self.task)), (1, str(self.task) + "--codex"))
        ]
        write_file(self.log, "".join(json.dumps(row) + "\n" for row in records))
        self.close("--no-ci", clase="hard", implementer="codex")
        self.assertEqual(self.last("cierre")["rondas"], 2)
        self.assertEqual(self.last("cierre")["clase"], "dificil")
        self.close("--rounds", "5", "--no-ci", clase="dificil", implementer="codex")
        self.assertEqual(self.last("cierre")["rondas"], 5)
        self.close("--no-ci", clase="mechanical")
        self.assertEqual(self.last("cierre")["clase"], "mecanico")

    def test_close_comparison_removes_only_separate_worktree_and_decrements_active_key(self):
        separate = str(self.task) + "--codex"
        self.git("worktree", "add", "-q", "--detach", separate, "HEAD", cwd=self.repo)
        self.git("worktree", "lock", "--reason", "orquesta-comparacion", separate, cwd=self.repo)
        self.git("config", "--global", "orquesta.comparar", "2")

        def compare(winner, sonnet="1", codex="1"):
            return self.close("--winner", winner, "--sonnet-findings", sonnet, "--codex-findings", codex, "--no-ci")

        compare("codex", "3", "0")
        self.assertEqual(self.last("cierre")["comparacion"], {"ganador": "codex", "hallazgos_sonnet": 3, "hallazgos_codex": 0})
        self.assertFalse(Path(separate).exists())
        self.assertNotIn("--codex", self.git("worktree", "list", "--porcelain", cwd=self.repo))
        self.assertTrue(self.task.is_dir())
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.comparar"), "1")
        result = compare("tie")
        self.assertEqual(self.last("cierre")["comparacion"]["ganador"], "empate")
        self.assertIn("comparison winner tie", result.stdout)
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.comparar"), "0")
        compare("sonnet")
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.comparar"), "0")
        self.git("config", "--global", "orquesta.comparar", "4")
        self.close("--no-ci")
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.comparar"), "4")
        self.git("config", "--global", "orquesta.compare", "2")
        compare("empate")
        self.assertEqual(self.last("cierre")["comparacion"]["ganador"], "empate")
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.compare"), "1")
        self.assertEqual(self.git("config", "--global", "--get", "orquesta.comparar"), "4")
        comparisons = self.report()["comparaciones"]
        self.assertEqual(comparisons["codex_empato"], 2)
        self.assertIn("tie", {task["ganador"] for task in comparisons["tareas"]})

    def test_report_legacy_events_savings_quality_comparisons_and_quota(self):
        write_known_fixture(str(self.data), str(self.account_a), str(self.account_b), os.path.join(self.tmp, "work"))
        data = self.report()
        tasks = {task["nombre"]: task for task in data["tareas"]}
        sample = data["muestra"]
        self.assertEqual((sample["tareas"], sample["comparaciones"]), (5, 1))
        self.assertEqual(sample["por_implementador"], {"sonnet": {"normal": 2}, "codex": {"normal": 1, "mechanical": 1, "hard": 1}})
        sonnet = tasks["s1"]["claude"]
        self.assertEqual((sonnet["director"]["nuevos"], sonnet["director"]["cache"]), (250, 1500))
        self.assertEqual(sonnet["implementador"]["nuevos"], 1000)
        self.assertEqual((sonnet["otros"]["nuevos"], sonnet["total"]["nuevos"]), (10, 1260))
        implementation = tasks["c1"]["codex"]["tarea"]
        self.assertEqual((implementation["tokens_nuevos"], implementation["corridas"]), (1300, 2))
        self.assertEqual(implementation["cuota"], {"300": 17, "10080": 3})
        self.assertEqual(tasks["s1"]["codex"]["tarea"]["corridas"], 0)
        review = tasks["c1"]["codex"]["revision"]
        self.assertEqual(review["tokens_nuevos"], 600)
        self.assertEqual(review["cuota"], {"300": 2, "10080": 1})

        savings = data["ahorro"]
        self.assertEqual(savings["claude"]["sonnet"], {"n": 2, "director": 225, "implementador": 750, "total": 980})
        self.assertEqual(savings["codex"]["tokens_nuevos"], 1550)
        self.assertEqual(savings["codex"]["cuota"], {"300": 11, "10080": 2})
        self.assertEqual(savings["sonnet_evitado"], {"tokens": 1750, "tareas_de_codex": 2, "base_n": 3})
        self.assertEqual(savings["revision"], {
            "n": 2, "n_tokens": 2, "tokens_nuevos": 550, "cuota": {"300": 1.5, "10080": 0.5},
        })

        quality = {(row["implementador"], row["clase"]): row for row in data["calidad"]}
        normal = quality["sonnet", "normal"]
        self.assertEqual(normal["verificacion_primer_intento"], {"valor": 50, "n": 2, "muestra_chica": True})
        self.assertEqual((normal["rondas"]["valor"], normal["hallazgos"]["valor"], normal["ci_primer_intento"]["valor"]),
                         (1.0, 1.0, 50))
        for key, value, count in ((("sonnet", "normal"), 2.0, 2), (("codex", "normal"), 0.0, 1), (("codex", "mechanical"), None, 0)):
            with self.subTest(quality=key):
                self.assertEqual(quality[key]["hallazgos_revisor"], {"valor": value, "n": count, "muestra_chica": True})
        self.assertIsNone(quality["codex", "mechanical"]["ci_primer_intento"]["valor"])
        self.assertEqual(quality["codex", "hard"]["verificacion_primer_intento"]["valor"], 100)
        self.assertTrue(normal["hallazgos"]["muestra_chica"])

        comparisons = data["comparaciones"]
        self.assertEqual((comparisons["codex_gano"], comparisons["codex_empato"], comparisons["codex_perdio"]), (1, 0, 0))
        self.assertEqual(comparisons["razon_de_tokens_codex_sobre_sonnet"]["valor"], 2.08)
        self.assertEqual(comparisons["tareas"], [{
            "tarea": "k1", "clase": "hard", "ganador": "codex",
            "sonnet": {"verificacion_primer_intento": False, "hallazgos": 3, "tokens_nuevos": 1200, "minutos": 10.0},
            "codex": {"verificacion_primer_intento": True, "hallazgos": 0, "tokens_nuevos": 2500, "minutos": 2.0},
        }])
        quota = data["cuota_semanal"]["default"]
        self.assertEqual([(row["pico"], row["tareas"], row["tareas_de_codex"]) for row in quota], [(50, 0, 0), (30, 5, 3)])

        output = self.metrics("report").stdout
        for section in ("Sample", "Savings", "Quality by implementer and class", "Comparisons", "Claude weekly quota"):
            self.assertIn(section, output.splitlines())
        self.assertIn("reviewer findings", output)
        self.assertIn("Codex reviews per task, median across 2 tasks: 550 * new tokens · quota 5h 1.5% · 7d 0.5%", output)
        self.assertIn("small sample", output)
        self.assertIn("1,750", output)
        self.assertNotIn("formato", data)
        self.assertNotIn("Notice:", output)

    def test_report_recognizes_the_2_0_implementer(self):
        write_known_fixture(str(self.data), str(self.account_a), str(self.account_b), os.path.join(self.tmp, "work"))
        meta, = self.account_b.rglob("agent-1.meta.json")
        write_file(meta, json.dumps({"agentType": "orquesta:implementer"}))
        tasks = {task["nombre"]: task for task in self.report()["tareas"]}
        self.assertEqual(tasks["s1"]["claude"]["implementador"]["nuevos"], 1000)
        self.assertEqual(tasks["s1"]["claude"]["otros"]["nuevos"], 10)

    def test_report_excludes_unknown_usage_and_still_reports_known_data(self):
        write_unknown_fixture(str(self.data), str(self.account_a), os.path.join(self.tmp, "work"))
        data = self.report()
        tasks = {task["nombre"]: task for task in data["tareas"]}
        savings = data["ahorro"]
        self.assertEqual(tasks["c1"]["codex"]["tarea"]["tokens_nuevos"], 800)
        self.assertIsNone(tasks["c2"]["codex"]["tarea"]["tokens_nuevos"])
        self.assertEqual(savings["codex"]["tokens_nuevos"], 800)
        self.assertIsNone(savings["revision"]["tokens_nuevos"])
        self.assertEqual(data["formato"], {
            "codex": {"corridas": 3, "falta": ["info.total_token_usage.input_tokens"]},
            "claude": {"respuestas": 5, "falta": ["message.usage.input_tokens"]},
        })
        self.assertEqual(tasks["c1"]["claude"]["director"]["pedidos"], 1)
        self.assertEqual(tasks["s1"]["claude"]["implementador"]["pedidos"], 0)
        for name in ("c1", "s1", "s2", "s4", "k1"):
            self.assertIn("formato", tasks[name]["claude"])
        self.assertNotIn("formato", tasks["s3"]["claude"])
        self.assertEqual([tasks[name]["claude"]["formato"]["respuestas"] for name in ("s2", "s4")], [1, 1])
        self.assertEqual(savings["claude"]["sonnet"], {
            "n": 1, "director": 150, "implementador": 1000, "total": 1150,
        })
        self.assertEqual((savings["sonnet_evitado"]["base_n"], savings["sonnet_evitado"]["tokens"]), (1, 2000))
        comparisons = data["comparaciones"]
        self.assertIsNone(comparisons["tareas"][0]["sonnet"]["tokens_nuevos"])
        self.assertEqual(comparisons["tareas"][0]["codex"]["tokens_nuevos"], 1800)
        self.assertIsNone(comparisons["razon_de_tokens_codex_sobre_sonnet"]["valor"])
        self.assertEqual((savings["codex"]["n"], savings["codex"]["n_tokens"]), (2, 1))
        self.assertEqual((savings["revision"]["n"], savings["revision"]["n_tokens"]), (1, 0))

        output = self.metrics("report").stdout
        self.assertIn("Notice: 3 runs from Codex excluded from token totals due to unknown format "
                      "(missing info.total_token_usage.input_tokens) · check with orquesta formats", output)
        self.assertIn("Notice: 5 responses from Claude excluded due to unknown format "
                      "(missing message.usage.input_tokens) · check with orquesta formats", output)
        comparison_row = next(row.split() for row in output.splitlines() if row.startswith("  k1 "))
        self.assertEqual((comparison_row[5], comparison_row[9]), ("—", "1,800"))
        self.assertIn("Codex per task, median across 2 tasks: 800 * new tokens (among 1 with known tokens) · quota —", output)
        self.assertIn("Codex reviews per task, median across 1 tasks: — new tokens (among 0 with known tokens) · quota —", output)

    def test_report_small_sample_and_date_usage(self):
        write_small_sample(str(self.data), os.path.join(self.tmp, "work"))
        savings = self.report()["ahorro"]["codex"]
        self.assertEqual((savings["n"], savings["n_tokens"]), (5, 1))
        self.assertIn("Codex per task, median across 5 tasks: 800 * new tokens (among 1 with known tokens) · quota —",
                      self.metrics("report").stdout)
        self.assertEqual(self.report("--since", "0d")["muestra"]["tareas"], 0)
        self.assertEqual(self.report("--since", "2000-01-01")["muestra"]["tareas"], 5)
        self.metrics("report", "--since", "yesterday", status=64)
        self.metrics("unknown", status=64)
        self.metrics("report", env_extra={"ORQUESTA_DATA": os.path.join(self.tmp, "empty")})
