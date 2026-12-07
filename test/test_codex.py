import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import unittest

from support import IS_WINDOWS, OrquestaTestCase, wait_until, write_file

import orquesta_codex as codex_lib
from orquesta_platform import pid_alive


FAKE_CODEX = r'''
import glob
import signal
import time
import subprocess
from pathlib import Path

registro = os.path.dirname(LOG)
argumentos = ARGV
CAMPOS_DE_USO = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
numero = len(Path(LOG).read_text(encoding="utf-8").splitlines())
prefijo = os.path.join(registro, "llamada-%d" % numero)


def guardar(sufijo, texto):
    with open(prefijo + sufijo, "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write(texto)


def valor_de(bandera, empieza_con=""):
    for posicion, argumento in enumerate(argumentos[:-1]):
        if argumento == bandera and argumentos[posicion + 1].startswith(empieza_con):
            return argumentos[posicion + 1]
    return None


def emitir(evento):
    print(json.dumps(evento), flush=True)


def exit_cleanly(signum, frame):
    guardar(".sigterm", "0")
    sys.exit(0)


if os.environ.get("FAKE_CODEX_CLEAN_SIGTERM"):
    signal.signal(signal.SIGTERM, exit_cleanly)
guardar(".stdin", sys.stdin.read())
guardar(".pid", str(os.getpid()))

home = os.environ["CODEX_HOME"]
reanudar = argumentos[:2] == ["exec", "resume"]
sesion = argumentos[-2] if reanudar else "019a0000-0000-7000-8000-%012d" % numero
carpeta_de_registros = "otro-lugar" if os.environ.get("FALSO_REGISTRO_EN_OTRO_LADO") else "sessions"
existentes = glob.glob(os.path.join(home, carpeta_de_registros, "*", "*", "*", "rollout-*-%s.jsonl" % sesion))
sin_cuota = bool(os.environ.get("FALSO_SIN_CUOTA")) or home in os.environ.get("FALSO_SIN_CUOTA_EN", "").split(os.pathsep)
mensaje_de_cuota = "You've hit your usage limit. Try again later."
sys.stderr.write("test warning\n")
resume_falla_aqui = bool(os.environ.get("FALSO_RESUME_FALLA")) or home in os.environ.get("FALSO_RESUME_FALLA_EN", "").split(os.pathsep)
if reanudar and (resume_falla_aqui or not existentes):
    sys.stderr.write("No saved session found with ID %s\n" % sesion)
    sys.exit(1)
if sin_cuota and os.environ.get("FALSO_SIN_HILO"):
    emitir({"type": "error", "message": mensaje_de_cuota})
    emitir({"type": "turn.failed", "error": {"message": mensaje_de_cuota}})
    sys.exit(1)
emitir({"type": "thread.started", "thread_id": sesion})
emitir({"type": "turn.started"})
if os.environ.get("FALSO_ERROR_TRANSITORIO"):
    emitir({"type": "error", "message": "Reconnecting... 1/5"})
if os.environ.get("FAKE_CODEX_TREE"):
    middle = (
        "import signal, subprocess, sys, time; "
        'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]); '
        'signal.signal(signal.SIGTERM, lambda *_: (child.wait(), sys.exit(0))); '
        'print(child.pid, flush=True); time.sleep(30)'
    )
    child = subprocess.Popen([sys.executable, "-c", middle], stdout=subprocess.PIPE, text=True)
    signal.signal(signal.SIGTERM, lambda *_: (child.wait(), sys.exit(0)))
    grandchild = child.stdout.readline().strip()
    guardar(".tree", f"{child.pid} {grandchild}")
if float(os.environ.get("FALSO_DORMIR", "0")) > 0:
    time.sleep(float(os.environ["FALSO_DORMIR"]))

if os.environ.get("FALSO_FALLA"):
    emitir({"type": "turn.failed", "error": {"message": "simulated failure"}})
    sys.exit(1)

pedido = valor_de("-c", "model_reasoning_effort=")
esfuerzo = os.environ.get("FALSO_ESFUERZO_EFECTIVO") or (pedido.split("=", 1)[1] if pedido else "sin-esfuerzo")
modelo = os.environ.get("FALSO_MODELO_EFECTIVO") or valor_de("-m") or "gpt-predeterminado"

def escribir_registro(ruta_del_registro, lineas):
    os.makedirs(os.path.dirname(ruta_del_registro), exist_ok=True)
    with open(ruta_del_registro, "a", encoding="utf-8", newline="\n") as archivo:
        for linea in lineas:
            archivo.write(json.dumps(linea) + "\n")


def uso_visible(total):
    visible = dict(total, total_tokens=total["input_tokens"] + total["output_tokens"])
    if os.environ.get("FALSO_SIN_INPUT_TOKENS"):
        del visible["input_tokens"]
    return visible


def conteo(info, limites):
    payload = {"type": "token_count", "info": info, "rate_limits": limites}
    if os.environ.get("FALSO_SIN_INFO"):
        del payload["info"]
    if os.environ.get("FALSO_INFO_NULO"):
        payload["info"] = None
    return payload


def objeto_de_registro(momento, tipo, payload):
    return {"timestamp": momento, "type": tipo, ("data" if os.environ.get("FALSO_SIN_PAYLOAD") else "payload"): payload}


def lineas_de_uso(modelo, esfuerzo, total, gastado, usado, momento):
    info = {"total_token_usage": uso_visible(total), "last_token_usage": gastado}
    limites = {"primary": {"used_percent": usado, "window_minutes": 10080, "resets_at": int(os.environ["FALSO_REINICIA"])}, "secondary": None, "plan_type": "pro"}
    return [
        objeto_de_registro(momento, "turn_context", {"model": modelo, "effort": esfuerzo}),
        objeto_de_registro(momento, "event_msg", conteo(info, limites)),
    ]


if argumentos[:2] == ["exec", "review"]:
    gastado_en_revision = dict(zip(CAMPOS_DE_USO, (500, 200, 50, 10) if sin_cuota else (3000, 1900, 350, 80)))
    usado_en_revision = float(os.environ.get("FALSO_USADO_SIN_CUOTA", "100")) if sin_cuota else float(os.environ.get("FALSO_USADO", "31.0"))
    fecha_del_padre = os.environ.get("FALSO_DIA_DEL_PADRE", "2026-01-02")
    fecha_del_hijo = os.environ.get("FALSO_DIA_DEL_HIJO", fecha_del_padre)
    sin_registro = bool(os.environ.get("FALSO_REVISION_SIN_REGISTRO"))
    if not sin_registro:
        escribir_registro(
            os.path.join(home, "sessions", *fecha_del_padre.split("-"), "rollout-%sT00-00-00-%s.jsonl" % (fecha_del_padre, sesion)),
            [{"timestamp": "%sT00:00:00.000Z" % fecha_del_padre, "type": "session_meta", "payload": {"id": sesion}}],
        )
    for orden in range(1, (0 if sin_registro else int(os.environ.get("FALSO_REVISION_HIJOS", "1"))) + 1):
        hijo = "019a0000-0000-7000-9000-%012d" % (numero * 10 + orden)
        momento = "%sT00:00:0%d.000Z" % (fecha_del_hijo, orden)
        escribir_registro(
            os.path.join(home, "sessions", *fecha_del_hijo.split("-"), "rollout-%sT00-00-0%d-%s.jsonl" % (fecha_del_hijo, orden, hijo)),
            [{"timestamp": momento, "type": "session_meta",
              "payload": {"id": hijo, "parent_thread_id": sesion, "source": {"subagent": "review"}}}]
            + lineas_de_uso(modelo, esfuerzo, gastado_en_revision, gastado_en_revision, usado_en_revision + orden - 1, momento),
        )
    if sin_cuota:
        emitir({"type": "error", "message": mensaje_de_cuota})
        emitir({"type": "turn.failed", "error": {"message": mensaje_de_cuota}})
        sys.exit(1)
    emitir({"type": "turn.completed", "usage": gastado_en_revision if sin_registro else dict.fromkeys(CAMPOS_DE_USO, 0)})
    informe = valor_de("-o")
    if informe:
        with open(informe, "w", encoding="utf-8", newline="\n") as archivo:
            archivo.write("review report, call %d\n" % numero)
    sys.exit(0)

with open("existente.txt", "a", encoding="utf-8", newline="\n") as archivo:
    archivo.write("codex %d\n" % numero)
with open("nuevo-codex.txt", "w", encoding="utf-8", newline="\n") as archivo:
    archivo.write("creado por codex   \n")
with open("codex.bin", "wb") as archivo:
    archivo.write(b"\x00\xffcodex\x00")

def total_previo(rutas):
    total = dict.fromkeys(CAMPOS_DE_USO, 0)
    for linea in Path(rutas[0]).read_text(encoding="utf-8").splitlines() if rutas else []:
        try:
            objeto = json.loads(linea)
        except ValueError:
            continue
        info = objeto["payload"].get("info")
        if objeto["type"] == "event_msg" and isinstance(info, dict):
            total = {campo: info["total_token_usage"][campo] for campo in CAMPOS_DE_USO}
    return total


gastado = dict(zip(CAMPOS_DE_USO, (500, 200, 50, 10) if sin_cuota else (3000, 1900, 350, 80)))
previo = total_previo(existentes)
total = {campo: previo[campo] + gastado[campo] for campo in CAMPOS_DE_USO}
ruta = existentes[0] if existentes else os.path.join(
    home, carpeta_de_registros, "2026", "01", "02", "rollout-2026-01-02T00-00-00-%s.jsonl" % sesion
)
os.makedirs(os.path.dirname(ruta), exist_ok=True)
limites = {
    "primary": {
        "used_percent": float(os.environ.get("FALSO_USADO_SIN_CUOTA", "100")) if sin_cuota else float(os.environ.get("FALSO_USADO", "31.0")),
        "window_minutes": 10080,
        "resets_at": int(os.environ["FALSO_REINICIA"]),
    },
    "secondary": None,
    "plan_type": "pro",
}
info = {
    "total_token_usage": uso_visible(total),
    "last_token_usage": gastado,
}
registros = [
    ("turn_context", {"model": modelo, "effort": esfuerzo}),
    ("event_msg", conteo(info, limites)),
    ("event_msg", {"type": "token_count", "info": None, "rate_limits": None}),
]
with open(ruta, "a", encoding="utf-8", newline="\n") as archivo:
    for tipo, payload in registros:
        archivo.write(json.dumps(objeto_de_registro("2026-01-02T00:00:00.000Z", tipo, payload)) + "\n")

if os.environ.get("FALSO_HIJO_DE_CORRIDA"):
    hijo = "019a0000-0000-7000-9000-%012d" % numero
    gastado_del_hijo = dict(zip(CAMPOS_DE_USO, (100, 0, 10, 0)))
    escribir_registro(
        os.path.join(os.path.dirname(ruta), "rollout-2026-01-02T00-00-05-%s.jsonl" % hijo),
        [{"timestamp": "2026-01-02T00:00:05.000Z", "type": "session_meta", "payload": {"id": hijo, "parent_thread_id": sesion}}]
        + lineas_de_uso(modelo, esfuerzo, gastado_del_hijo, gastado_del_hijo, 31.0, "2026-01-02T00:00:05.000Z"),
    )

if sin_cuota:
    emitir({"type": "error", "message": mensaje_de_cuota})
    emitir({"type": "turn.failed", "error": {"message": mensaje_de_cuota}})
    sys.exit(1)

emitir({"type": "turn.completed", "usage": total})
informe = valor_de("-o")
if informe:
    with open(informe, "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write("Codex report, call %d\n" % numero)
'''


TOKENS = {"entrada": 3000, "cache": 1900, "salida": 350, "razonamiento": 80}
TOKEN_SUMMARY = "Tokens: 3,000 input (1,900 cached) · 350 output"
CHANGED_FILES = ["codex.bin", "existente.txt", "nuevo-codex.txt"]
CHANGED_STATUS = [" M existente.txt", "?? codex.bin", "?? nuevo-codex.txt"]
REVIEW_FALLBACK = (
    "Review the uncommitted changes in this worktree "
    "(git status, git diff HEAD for staged and unstaged changes, and new untracked files)"
)
OUT_OF_QUOTA = "All Codex accounts are out of quota"


def read(path):
    return path.read_text(encoding="utf-8")


def session(call):
    return f"019a0000-0000-7000-8000-{call:012d}"


def account_log(home, session_id):
    return home / "sessions/2026/01/02" / f"rollout-2026-01-02T00-00-00-{session_id}.jsonl"


def codex_argv(report, *, worktree=None, resume=None, review=False, model=None, effort="high"):
    command = ["exec"]
    if resume:
        command.append("resume")
    if review:
        command.append("review")
    command += ["--ignore-user-config", "--json"]
    if resume or review:
        command += ["-c", "sandbox_mode=" + ("read-only" if review else "workspace-write")]
    else:
        command += ["-C", str(worktree), "-s", "workspace-write"]
    command += ["-c", "approval_policy=never"]
    if not review:
        command += ["-c", "sandbox_workspace_write.network_access=true"]
    command += ["-c", f"model_reasoning_effort={effort}"]
    if model:
        command += ["-m", model]
    command += ["-o", str(report)]
    return command + [resume, "-"] if resume else command + ["-"]


class CodexTest(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.tmp)
        self.data = Path(self.env["ORQUESTA_DATA"])
        self.repo = Path(self.git_repo(str(self.root / "repo"), remote=False))
        self.git("config", "--global", "core.autocrlf", "false")
        self.files(self.repo, {
            ".gitignore": ".env\nconfig-local/\ndependencias/\n",
            ".worktreeinclude": ".env\nconfig-local/\n",
            "existente.txt": "linea inicial\n",
        })
        self.git("add", "-A", cwd=self.repo)
        self.git("commit", "-qm", "inicial", cwd=self.repo)
        self.homes = [self.root / "codex accounts" / name for name in
                      [".codex", ".codex-2", ".codex-3", ".codex-4", ".codex-5"]]
        self.first, self.second, *_ = self.homes
        self.reset = int(time.time()) + 259200
        self.env["FALSO_REINICIA"] = str(self.reset)
        self.reset_accounts()
        self.files(self.second, {
            "config.toml": 'model = "gpt-de-config"\nmodel_reasoning_effort = "low"\n\n[otra]\nmodel = "no-es-este"\n',
        })
        self.fake("codex", FAKE_CODEX)

    def files(self, base, contents):
        for relative, content in contents.items():
            write_file(os.fspath(base / relative), content)

    def set_account_list(self, homes):
        self.env["ORQUESTA_CODEX_ACCOUNTS"] = os.pathsep.join(map(str, homes))

    def write_account(self, home, used, unknown=False):
        primary = {"window_minutes": 10080}
        if unknown:
            primary["usado"] = 5
        else:
            primary.update(used_percent=used, resets_at=self.reset)
        name = f"rollout-2026-01-01T00-00-00-{home.name.lstrip('.')}.jsonl"
        events = [
            {"timestamp": "2026-01-01T00:00:00.000Z", "type": "session_meta", "payload": {"id": "previa"}},
            {"timestamp": "2026-01-01T00:00:01.000Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": None,
                "rate_limits": {"primary": primary, "secondary": None, "plan_type": "pro"},
            }},
        ]
        self.files(home, {
            "auth.json": "{}\n",
            f"sessions/2026/01/01/{name}": "".join(json.dumps(event) + "\n" for event in events),
        })

    def reset_accounts(self):
        for account, used in zip(self.homes, (60.0, 30.0, 40.0, 50.0, 55.0)):
            self.clear_account_log(account)
            self.write_account(account, used)
        self.set_account_list(self.homes[:2])

    def clear_account_log(self, account):
        if (account / "sessions").exists():
            shutil.rmtree(account / "sessions")

    def worktree(self, name):
        path = self.repo / ".claude/worktrees" / name
        self.git("worktree", "add", "-q", "-b", f"feat/{name}", str(path), cwd=self.repo)
        self.files(path, {
            ".env": "SECRETO\n", "config-local/a.json": "{}\n", "dependencias/pkg/index.js": "modulo\n",
        })
        return path

    def state(self, path):
        return Path(self.git("rev-parse", "--absolute-git-dir", cwd=path)) / "orquesta"

    def saved(self, path):
        return json.loads(read(path / "codex.json"))

    def status(self, path):
        # support.git strips leading spaces from porcelain output.
        lines = self.git("status", "--porcelain", "-uall", cwd=path).splitlines()
        if lines and lines[0].startswith("M "):
            lines[0] = " " + lines[0]
        return sorted(lines)

    def codex(self, path, *args, brief=None, code=0, via=None, **env):
        result = self.run_orquesta(
            "codex", *args, cwd=path, input=brief, env_extra={key: str(value) for key, value in env.items()}, via=via,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def start(self, path, *args, brief="x", **kwargs):
        return self.codex(path, *args, "--brief", "-", brief=brief, **kwargs)

    def calls(self):
        return self.fake_calls("codex")

    def call(self, number=-1):
        return self.calls()[number if number < 0 else number - 1]

    def call_home(self, number=-1):
        return self.call(number)["env"]["CODEX_HOME"]

    def call_file(self, suffix, number=-1):
        if number < 0:
            number += len(self.calls()) + 1
        return Path(self.calls_dir) / f"llamada-{number}.{suffix}"

    def events(self, kind="codex"):
        path = self.data / "metricas.jsonl"
        if not path.exists():
            return []
        return [event for event in map(json.loads, read(path).splitlines()) if event["evento"] == kind]

    def event(self, kind="codex"):
        return self.events(kind)[-1]

    def assert_fields(self, actual, **fields):
        self.assertEqual({field: actual[field] for field in fields}, fields)

    def assert_summary(self, result, *fragments):
        for fragment in fragments:
            self.assertIn(fragment, result.stdout)

    def assert_unknown(self, result, event, missing):
        self.assert_summary(result, f"Tokens: unknown format (missing {missing}) · check with orquesta formats")
        self.assertIsNone(event["tokens"])
        self.assertEqual(event["formato"], {"estado": "desconocido", "falta": [missing]})

    def assert_exit_three(self, result, effort):
        self.assertEqual(result.stdout.splitlines()[-1], f"Continue with: orquesta:implementer model=sonnet effort={effort}")
        self.assertEqual(result.stderr, "")

    def test_usage_and_location_rejections(self):
        outside = self.root / "outside"
        outside.mkdir()
        result = self.start(self.repo, brief="encargo", code=2)
        self.assertIn("linked worktree", result.stderr)
        self.start(outside, brief="encargo", code=2)
        self.assertFalse((self.data / "metricas.jsonl").exists())
        self.assertEqual(self.calls(), [])
        usage = self.codex(outside, code=2).stderr
        self.assertIn("3 out of quota", usage)
        self.assertIn("--review", usage)
        self.assertEqual(self.codex(outside, "--help").stdout, usage)
        for shell in ("/bin/sh", "Git Bash", "cmd /c"):
            self.assertIn(shell, usage)

        worktree = self.worktree("usage")
        for options in (
            ("--class", "raro", "--brief", "-"),
            ("--class", "normal", "--continue", "x"),
            ("--adopt", "--separate"),
            ("--max-minutes", "cero", "--brief", "-"),
            ("--brief", str(self.root / "no-existe.md")),
            ("--account", "nadie", "--brief", "-"),
            ("--continue", "x"),
        ):
            with self.subTest(options=options):
                self.codex(worktree, *options, brief="x", code=2)
        self.assertEqual(self.calls(), [])

    def test_new_and_continued_run(self):
        worktree = self.worktree("uno")
        state = self.state(worktree)
        report = state / "codex-1.md"
        result = self.start(
            worktree, brief="encargo de prueba", FALSO_MODELO_EFECTIVO="gpt-efectivo",
            FALSO_ESFUERZO_EFECTIVO="xhigh", FALSO_USADO=31.0,
        )
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.call()["argv"], codex_argv(report, worktree=worktree, model="gpt-de-config"))
        self.assertEqual(self.call_home(), str(self.second))
        self.assertEqual(self.call()["cwd"], str(worktree))
        instructions = read(self.call_file("stdin"))
        for fragment in (
            "You are the Orquesta implementer working in Codex", "root CLAUDE.md",
            "Do not commit, push or open a PR", "Eres el implementador: ejecutas el plan que te da el director",
        ):
            self.assertIn(fragment, instructions)
        self.assertNotIn("name: implementador", instructions)
        self.assertTrue(instructions.endswith("## Brief\n\nencargo de prueba\n"))
        self.assert_summary(
            result, "Codex: ok · account codex-2 · gpt-efectivo (xhigh) · ", TOKEN_SUMMARY,
            "Quota: 7d 30% → 31%", f"Worktree: {worktree} · 3 changed files", f"Report: {report}",
            "---\nCodex report, call 1",
        )
        event = self.event()
        self.assert_fields(
            event, evento="codex", clase="normal", cuenta="codex-2", modelo="gpt-efectivo", esfuerzo="xhigh",
            sesion=session(1), ronda=1, salida="ok", codigo=0, tokens=TOKENS,
            cuota_antes=[{"minutos": 10080, "usado": 30.0, "reinicia": self.reset}],
            cuota_despues=[{"minutos": 10080, "usado": 31.0, "reinicia": self.reset}],
            informe=str(report), repo=str(self.repo), tarea=str(worktree), worktree=str(worktree), rama="feat/uno", v=1,
        )
        self.assertEqual(sorted(event["archivos"]), CHANGED_FILES)
        self.assertNotIn("formato", event)
        self.assertIsInstance(event["segundos"], int)
        self.assertEqual(read(report), "Codex report, call 1\n")
        self.assertIn('"type": "thread.started"', read(state / "codex-1.jsonl"))
        self.assertEqual(read(state / "codex-1.err"), "test warning\n")
        self.assertFalse((state / "codex.pid").exists())
        self.assert_fields(
            self.saved(state), sesion=session(1), home=str(self.second), cuenta="codex-2",
            modelo="gpt-de-config", esfuerzo="high", clase="normal", ronda=1, acumulado=TOKENS,
        )
        self.assertEqual(self.status(worktree), CHANGED_STATUS)
        self.assertEqual(self.git("log", "--format=%s", "-n", "1", cwd=worktree), "inicial")
        self.assertEqual(self.git("worktree", "list", "--porcelain", cwd=worktree).count("worktree "), 2)

        result = self.codex(worktree, "--continue", "corrige X", FALSO_USADO=33.0)
        self.assertEqual(self.call()["argv"], codex_argv(
            state / "codex-2.md", resume=session(1), model="gpt-de-config",
        ))
        self.assertEqual(self.call_home(), str(self.second))
        self.assertEqual(self.call()["cwd"], str(worktree))
        instructions = read(self.call_file("stdin"))
        self.assertIn("Fixes from the director:\n\ncorrige X\n\nReport in English using the same format.", instructions)
        self.assertNotIn("You are the Orquesta implementer", instructions)
        event = self.event()
        self.assert_fields(event, ronda=2, sesion=session(1), cuenta="codex-2", modelo="gpt-de-config", esfuerzo="high")
        self.assertEqual(event["cuota_antes"][0]["usado"], 31.0)
        self.assertEqual(event["cuota_despues"][0]["usado"], 33.0)
        self.assert_summary(result, "Quota: 7d 31% → 33%", "Codex report, call 2", TOKEN_SUMMARY)
        self.assertIn('"input_tokens": 6000', read(state / "codex-2.jsonl"))
        self.assertEqual(event["tokens"], TOKENS)
        self.assert_fields(self.saved(state), acumulado={key: value * 2 for key, value in TOKENS.items()}, ronda=2)
        self.assertEqual(read(report), "Codex report, call 1\n")

    def test_class_account_model_and_brief_file(self):
        worktree = self.worktree("parameters")
        report = self.state(worktree) / "codex-1.md"
        self.start(worktree, "--account", "codex", "--class", "mecánico", FALSO_USADO=60.0)
        self.assertEqual(self.call_home(), str(self.first))
        self.assertEqual(self.call()["argv"], codex_argv(report, worktree=worktree, effort="medium"))
        self.assertEqual(self.event()["clase"], "mecanico")
        self.git("config", "--global", "orquesta.codexModelo", "gpt-legacy")
        self.git("config", "--global", "orquesta.codexModel", "gpt-forzado")
        self.start(worktree, "--class", "dificil", FALSO_USADO=33.0)
        self.assertEqual(self.call()["argv"], codex_argv(report, worktree=worktree, effort="xhigh", model="gpt-forzado"))
        self.assert_fields(self.event(), ronda=1, clase="dificil")
        self.git("config", "--global", "--unset", "orquesta.codexModel")
        brief = self.root / "brief with spaces.md"
        self.files(self.root, {brief.name: "encargo desde archivo\n"})
        self.codex(worktree, "--brief", str(brief))
        self.assertIn("## Brief\n\nencargo desde archivo", read(self.call_file("stdin")))
        self.assertIn("gpt-legacy", self.call()["argv"])
        self.git("config", "--global", "--unset", "orquesta.codexModelo")
        result = self.start(worktree, FALSO_ERROR_TRANSITORIO=1)
        self.assert_summary(result, "Codex: ok · account")
        self.assertEqual(self.event()["salida"], "ok")

    def test_accounts_and_program_required(self):
        worktree = self.worktree("missing")
        signed_out = self.root / "codex accounts" / ".sin-sesion"
        signed_out.mkdir()
        result = self.start(worktree, code=2, ORQUESTA_CODEX_ACCOUNTS=signed_out)
        self.assertIn("no signed-in Codex accounts", result.stderr)
        self.assertEqual(self.calls(), [])

        git = Path(shutil.which("git"))
        path = str(git.parent)
        if not IS_WINDOWS:
            only_git = self.root / "only-git"
            only_git.mkdir()
            (only_git / "git").symlink_to(git)
            path = os.pathsep.join((str(only_git), "/usr/bin", "/bin"))
        result = self.start(worktree, code=2, PATH=path, ORQUESTA_PYTHON=sys.executable)
        self.assertIn("codex is not on PATH", result.stderr)

    def test_separate_run_without_worktreeinclude(self):
        worktree = self.worktree("no-include")
        (worktree / ".worktreeinclude").unlink()
        self.start(worktree, "--separate")
        self.assertFalse((Path(f"{worktree}--codex") / ".env").exists())

    def test_timeout(self):
        worktree = self.worktree("timeout")
        state = self.state(worktree)
        start = time.monotonic()
        result = self.start(worktree, "--max-minutes", "0.02", code=124, FALSO_DORMIR=30)
        self.assert_summary(result, "Codex: timeout · account codex-2", "(Codex did not leave a report)")
        self.assertLess(time.monotonic() - start, 20)
        self.assertFalse(pid_alive(int(read(self.call_file("pid")))))
        event = self.event()
        self.assert_fields(event, salida="tiempo", codigo=None)
        self.assertIsNotNone(event["sesion"])
        self.assertFalse((state / "codex.pid").exists())

    @unittest.skipIf(IS_WINDOWS, "POSIX SIGTERM is delivered to the launcher process")
    def test_sigterm_cleans_up_active_codex(self):
        self.interrupt_codex(graceful=False)

    @unittest.skipIf(IS_WINDOWS, "POSIX SIGTERM handlers can exit cleanly")
    def test_sigterm_is_still_a_failure_when_codex_exits_cleanly(self):
        self.interrupt_codex(graceful=True)
        self.assertEqual(read(self.call_file("sigterm")), "0")

    def interrupt_codex(self, graceful):
        worktree = self.worktree("interrupted")
        state = self.state(worktree)
        launcher = Path(self.plugin_root) / "bin/orquesta"
        process = subprocess.Popen(
            [str(launcher), "codex", "--brief", "-"], cwd=worktree,
            env=dict(self.env, FALSO_DORMIR="30", FAKE_CODEX_CLEAN_SIGTERM="1" if graceful else ""),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        with process:
            try:
                process.stdin.write(b"x\n")
                process.stdin.close()
                pid_path = self.call_file("pid", 1)
                self.assertTrue(wait_until(lambda: pid_path.exists() and pid_path.stat().st_size))
                child = int(read(pid_path))
                self.assertTrue(pid_alive(child))
                self.assertTrue((state / "codex.pid").exists())
                process.send_signal(signal.SIGTERM)
                self.assertEqual(process.wait(timeout=20), 1)
                self.assertFalse(pid_alive(child))
                self.assertFalse((state / "codex.pid").exists())
                self.assert_fields(self.event(), salida="fallo", codigo=None, worktree=str(worktree))
                self.assertIn("Codex: failed · account codex-2", process.stdout.read().decode("utf-8"))
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=20)

    def test_codex_and_setup_failure(self):
        worktree = self.worktree("failures")
        result = self.start(worktree, code=1, FALSO_FALLA=1)
        self.assert_summary(result, "orquesta codex: simulated failure")
        self.assert_fields(self.event(), salida="fallo", codigo=1)
        count = len(self.calls())
        result = self.start(worktree, "--setup", "exit 3", code=1)
        self.assertIn("setup exited with code 3", result.stderr)
        self.assertEqual(len(self.calls()), count)
        self.assert_fields(self.event("preparacion"), comando="exit 3", codigo=3)

    def test_live_pid_refuses_run_and_dead_pid_is_replaced(self):
        worktree = self.worktree("concurrent")
        state = self.state(worktree)
        pid_file = state / "codex.pid"
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=self.env) as sleeper:
            try:
                self.files(state, {"codex.pid": f"{sleeper.pid}\n"})
                result = self.start(worktree, code=2)
                self.assertIn("a Codex run is already in progress", result.stderr)
                self.assertEqual(self.calls(), [])
                self.assertEqual(self.events(), [])
                self.assertEqual(int(read(pid_file)), sleeper.pid)
            finally:
                sleeper.terminate()
                sleeper.wait()
        self.start(worktree)
        self.assertFalse(pid_file.exists())

    def test_separate_run_and_adoption(self):
        worktree = self.worktree("comparison")
        separate = Path(f"{worktree}--codex")
        state = self.state(worktree)
        setup = "mkdir -p dependencias && echo instalado >dependencias/instalado"
        result = self.start(worktree, "--separate", "--setup", setup)
        self.assertTrue((separate / ".git").exists())
        block = next(
            block for block in self.git("worktree", "list", "--porcelain", cwd=worktree).split("\n\n")
            if block.startswith(f"worktree {separate.as_posix()}\n")
        )
        self.assertIn("detached", block)
        self.assertIn("locked", block)
        separate_state = self.state(separate)
        self.assertEqual(read(separate_state.parent / "locked").strip(), "orquesta-comparacion")
        self.assertEqual(read(separate / ".env"), "SECRETO\n")
        self.assertEqual(read(separate / "config-local/a.json"), "{}\n")
        self.assertFalse((separate / "dependencias/pkg").exists())
        self.assertEqual(read(separate / "dependencias/instalado").strip(), "instalado")
        self.assertFalse((worktree / "dependencias/instalado").exists())
        self.assert_fields(
            self.event("preparacion"), codigo=0, worktree=str(separate), tarea=str(worktree), comando=setup,
        )
        argv = self.call()["argv"]
        self.assertEqual(argv[argv.index("-C") + 1], str(separate))
        self.assertEqual(self.call()["cwd"], str(separate))
        self.assertEqual(self.status(separate), CHANGED_STATUS)
        self.assertEqual(self.status(worktree), [])
        self.assert_fields(
            self.event(), repo=str(self.repo), tarea=str(worktree), worktree=str(separate), rama="feat/comparison",
        )
        self.assertTrue((separate_state / "codex.json").exists())
        self.assertFalse((state / "codex.json").exists())
        self.assert_summary(result, f"Worktree: {separate} · 3 changed files")

        result = self.start(worktree, "--separate", code=2)
        self.assertIn("use --continue or close it", result.stderr)
        self.codex(worktree, "--separate", "--continue", "ajusta")
        self.assertEqual(self.call()["cwd"], str(separate))
        self.assertEqual(self.event()["ronda"], 2)
        self.codex(worktree, "--continue", "ajusta", code=2)
        self.codex(self.worktree("without-separate"), "--adopt", code=2)

        self.files(worktree, {"existente.txt": "linea inicial\ncambio de sonnet\n", "nuevo-sonnet.txt": "archivo nuevo\n"})
        separate_before = self.status(separate)
        expected_tracked = read(separate / "existente.txt")
        self.git("commit", "-q", "--allow-empty", "-m", "avanza la tarea", cwd=worktree)
        task_before = self.status(worktree)
        result = self.codex(worktree, "--adopt", code=2)
        self.assertIn("HEAD differs", result.stderr)
        self.assertEqual(self.status(worktree), task_before)
        backups = self.data / "comparar"
        self.assertFalse(backups.exists())
        self.git("reset", "-q", "--soft", "HEAD~1", cwd=worktree)

        self.files(separate_state, {"codex.pid": f"{os.getpid()}\n"})
        self.codex(worktree, "--adopt", code=2)
        self.assertEqual(self.status(worktree), task_before)
        (separate_state / "codex.pid").unlink()

        result = self.codex(worktree, "--adopt", GIT_CONFIG_COUNT=3,
                            GIT_CONFIG_KEY_0="diff.noprefix", GIT_CONFIG_VALUE_0="true",
                            GIT_CONFIG_KEY_1="apply.whitespace", GIT_CONFIG_VALUE_1="fix",
                            GIT_CONFIG_KEY_2="color.ui", GIT_CONFIG_VALUE_2="always")
        self.assertEqual(result.stderr, "")
        self.assertEqual(self.status(worktree), separate_before)
        self.assertEqual(read(worktree / "existente.txt"), expected_tracked)
        self.assertEqual(read(worktree / "nuevo-codex.txt"), "creado por codex   \n")
        for filename in ("nuevo-codex.txt", "codex.bin"):
            self.assertEqual((worktree / filename).read_bytes(), (separate / filename).read_bytes())
        self.assertFalse((worktree / "nuevo-sonnet.txt").exists())
        self.assertEqual(read(worktree / ".env"), "SECRETO\n")
        self.assertEqual(read(worktree / "dependencias/pkg/index.js"), "modulo\n")
        self.assertEqual(read(worktree / "config-local/a.json"), "{}\n")
        self.assertEqual(self.status(separate), separate_before)
        for tree in (worktree, separate):
            self.assertEqual(self.git("diff", "--cached", "--name-only", cwd=tree), "")
        self.assertEqual(self.git("stash", "list", cwd=worktree), "")
        self.assertEqual(self.git("log", "--format=%s", "-n", "1", cwd=worktree), "inicial")
        backup, = backups.glob("*-sonnet.patch")
        patch, = backups.glob("*-codex.patch")
        self.assertRegex(backup.name, r"^comparison-[0-9]{8}T[0-9]{6}-sonnet\.patch$")
        self.assertIn("nuevo-sonnet.txt", read(backup))
        self.assertIn("+cambio de sonnet", read(backup))
        self.assertNotIn("nuevo-codex.txt", read(backup))
        self.assertIn("nuevo-codex.txt", read(patch))
        self.assertIn("GIT binary patch", read(patch))
        self.assert_summary(result, f"Task backup: {backup}", "3 changed files")
        event = self.event("adopcion")
        self.assert_fields(event, respaldo=str(backup), parche_codex=str(patch), worktree=str(worktree))
        self.assertEqual(sorted(event["archivos"]), CHANGED_FILES)

        time.sleep(1)
        self.files(worktree, {"nuevo-sonnet.txt": "otra cosa\n"})
        self.codex(separate, "--adopt")
        self.assertEqual(self.status(worktree), separate_before)
        self.assertEqual(len(list(backups.glob("*-sonnet.patch"))), 2)

    def test_token_accumulation_without_session_log(self):
        worktree = self.worktree("stream-totals")
        state = self.state(worktree)
        self.start(worktree, FALSO_REGISTRO_EN_OTRO_LADO=1)
        self.assertEqual(self.event()["tokens"], TOKENS)
        self.assertEqual(self.saved(state)["acumulado"], TOKENS)
        self.codex(worktree, "--continue", "ajusta", FALSO_REGISTRO_EN_OTRO_LADO=1)
        self.assertEqual(self.event()["tokens"], TOKENS)
        saved = self.saved(state)
        self.assertEqual(saved.pop("acumulado"), {key: value * 2 for key, value in TOKENS.items()})
        self.files(state, {"codex.json": json.dumps(saved)})
        self.codex(worktree, "--continue", "otra vez", FALSO_REGISTRO_EN_OTRO_LADO=1)
        self.assertEqual(self.event()["tokens"], {key: value * 3 for key, value in TOKENS.items()})

    def attempts(self, count):
        return [(event["cuenta"], event["salida"], event["ronda"]) for event in self.events()[-count:]]

    def test_failover_copies_session_and_resumes(self):
        worktree = self.worktree("failover")
        state = self.state(worktree)
        result = self.start(worktree, "--account", "codex", brief="encargo del relevo", FALSO_SIN_CUOTA_EN=self.first)
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual([self.call_home(1), self.call_home(2)], list(map(str, self.homes[:2])))
        self.assertEqual(self.call(2)["argv"], codex_argv(state / "codex-2.md", resume=session(1)))
        self.assertEqual(
            read(self.call_file("stdin")),
            "The previous account ran out of quota. Pick up where you left off with the same brief and report format.\n",
        )
        previous = account_log(self.first, session(1))
        current = account_log(self.second, session(1))
        self.assertTrue(previous.exists())
        self.assertTrue(current.exists())
        self.assertTrue(current.read_bytes().startswith(previous.read_bytes()))
        self.assertGreater(current.stat().st_size, previous.stat().st_size)
        self.assertEqual(self.attempts(2), [("codex", "sin_cuota", 1), ("codex-2", "ok", 2)])
        exhausted, resumed = self.events()
        self.assertEqual(exhausted["sesion"], session(1))
        self.assertEqual(resumed["sesion"], session(1))
        self.assertEqual(exhausted["tokens"]["entrada"], 500)
        self.assertEqual(resumed["tokens"]["entrada"], 3000)
        self.assertIn('"input_tokens": 3500', read(state / "codex-2.jsonl"))
        self.assert_fields(self.saved(state), acumulado={"entrada": 3500, "cache": 2100, "salida": 400, "razonamiento": 90})
        self.assertEqual(exhausted["codigo"], 1)
        self.assertEqual(exhausted["cuota_despues"][0]["usado"], 100.0)
        self.assertEqual(resumed["cuota_antes"][0]["usado"], 30.0)
        self.assertEqual(resumed["cuota_despues"][0]["usado"], 31.0)
        self.assert_fields(self.saved(state), cuenta="codex-2", home=str(self.second), sesion=session(1), ronda=2)
        self.assertEqual(read(state / "encargo.md"), "encargo del relevo\n")
        self.assert_summary(
            result, "Account switch: codex → codex-2 (1 of 3)", "Codex: out of quota · account codex · ",
            "orquesta codex: You've hit your usage limit.", "Codex: ok · account codex-2 · ", "Codex report, call 2",
        )
        self.assertNotIn(OUT_OF_QUOTA, result.stdout)
        self.assertEqual(read(worktree / "existente.txt").count("\ncodex "), 2)
        self.assertFalse((state / "codex.pid").exists())

    def test_failover_keeps_model_and_effort_and_preserves_existing_log(self):
        worktree = self.worktree("failover-model")
        state = self.state(worktree)
        self.start(worktree, "--class", "hard", FALSO_SIN_CUOTA_EN=self.second)
        self.assertEqual([self.call_home(1), self.call_home(2)], [str(self.second), str(self.first)])
        self.assertEqual(self.call()["argv"], codex_argv(
            state / "codex-2.md", resume=session(1), model="gpt-de-config", effort="xhigh",
        ))
        self.assert_fields(self.event(), modelo="gpt-de-config", esfuerzo="xhigh")
        self.assert_fields(self.saved(state), modelo="gpt-de-config", esfuerzo="xhigh", clase="dificil")
        self.assertTrue(account_log(self.first, session(1)).exists())

        self.reset_accounts()
        worktree = self.worktree("failover-existing-log")
        existing = account_log(self.first, session(3))
        self.files(self.first, {existing.relative_to(self.first): "no pisar\n"})
        self.start(worktree, FALSO_SIN_CUOTA_EN=self.second)
        self.assertEqual(read(existing).splitlines()[0], "no pisar")
        self.assertEqual(len(self.calls()), 4)

    def test_failed_resume_restarts_with_original_brief(self):
        worktree = self.worktree("failed-resume")
        state = self.state(worktree)
        result = self.start(worktree, brief="encargo del reemplazo", FALSO_SIN_CUOTA_EN=self.second, FALSO_RESUME_FALLA=1)
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.call(2)["argv"][:2], ["exec", "resume"])
        argv = self.call(3)["argv"]
        self.assertEqual(argv[argv.index("-C") + 1], str(worktree))
        self.assertEqual(self.call_home(3), str(self.first))
        instructions = read(self.call_file("stdin"))
        self.assertIn("You are the Orquesta implementer working in Codex", instructions)
        self.assertIn("## Brief\n\nencargo del reemplazo\n\nA previous attempt stopped partway through this worktree.", instructions)
        self.assertEqual(self.attempts(3), [("codex-2", "sin_cuota", 1), ("codex", "fallo", 2), ("codex", "ok", 3)])
        _, failed, restarted = self.events()
        self.assert_fields(failed, sesion=session(1), cuota_despues=None)
        self.assertEqual(failed["cuota_antes"][0]["usado"], 60.0)
        self.assertEqual(restarted["cuota_antes"][0]["usado"], 60.0)
        self.assertEqual(restarted["cuota_despues"][0]["usado"], 31.0)
        self.assertEqual(restarted["sesion"], session(3))
        self.assert_fields(self.saved(state), cuenta="codex", sesion=session(3), ronda=3)
        self.assertEqual(read(state / "encargo.md"), "encargo del reemplazo\n")
        self.assert_summary(result, "Could not resume the session in codex: starting a new run with the original brief")

    def test_failover_before_session_started(self):
        worktree = self.worktree("no-thread")
        self.start(worktree, brief="encargo sin hilo", FALSO_SIN_CUOTA_EN=self.second, FALSO_SIN_HILO=1)
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.call(2)["argv"][:2], ["exec", "--ignore-user-config"])
        self.assertIn("encargo sin hilo\n\nA previous attempt stopped partway", read(self.call_file("stdin")))
        self.assertIsNone(self.events()[0]["sesion"])

    def test_all_accounts_exhausted_suggests_class_effort(self):
        for requested, stored, effort in (("mechanical", "mecanico", "medium"), ("normal", "normal", "high"), ("hard", "dificil", "max")):
            with self.subTest(requested=requested):
                self.reset_accounts()
                worktree = self.worktree("exhausted-" + requested)
                state = self.state(worktree)
                before = len(self.calls())
                result = self.start(worktree, "--class", requested, code=3, FALSO_SIN_CUOTA=1)
                self.assert_exit_three(result, effort)
                self.assert_summary(result, OUT_OF_QUOTA, "---\n(Codex did not leave a report)\nContinue with:")
                self.assertEqual(self.attempts(2), [("codex-2", "sin_cuota", 1), ("codex", "sin_cuota", 2)])
                self.assertEqual(len(self.calls()), before + 2)
                self.assertEqual(self.status(worktree), CHANGED_STATUS)
                self.assert_fields(self.saved(state), cuenta="codex", ronda=2, clase=stored)
                self.assertFalse((state / "codex.pid").exists())

    def test_failover_limit_and_exhausted_accounts_are_not_retried(self):
        self.set_account_list(self.homes)
        result = self.start(self.worktree("switch-limit"), code=3, FALSO_SIN_CUOTA=1)
        self.assertEqual(len(self.calls()), 4)
        self.assertEqual(self.attempts(4), [
            (f"codex-{number}", "sin_cuota", number - 1) for number in range(2, 6)
        ])
        self.assert_summary(
            result, "Account switch: codex-4 → codex-5 (3 of 3)", "Codex ran out of quota after 3 account switches",
        )
        self.assertNotIn(OUT_OF_QUOTA, result.stdout)
        self.assert_exit_three(result, "high")

        self.reset_accounts()
        result = self.start(self.worktree("apparent-quota"), code=3, FALSO_SIN_CUOTA=1, FALSO_USADO_SIN_CUOTA=50)
        self.assertEqual(len(self.calls()), 6)
        self.assert_summary(result, OUT_OF_QUOTA)

    def test_failover_chooses_the_most_free_account_and_skips_zero(self):
        third, fourth = self.homes[2:4]
        self.write_account(third, 10.0)
        self.write_account(fourth, 100.0)
        self.set_account_list(self.homes[:4])
        self.start(self.worktree("choose-replacement"), "--account", "codex-2", FALSO_SIN_CUOTA_EN=self.second)
        self.assertEqual([self.call_home(1), self.call_home(2)], [str(self.second), str(third)])
        self.assertEqual(len(self.calls()), 2)

        self.reset_accounts()
        self.write_account(fourth, 100.0)
        self.set_account_list([self.second, fourth])
        result = self.start(self.worktree("no-free-replacement"), code=3, FALSO_SIN_CUOTA_EN=self.second)
        self.assertEqual(len(self.calls()), 3)
        self.assert_summary(result, OUT_OF_QUOTA)

        self.reset_accounts()
        reset = self.reset
        self.reset = int(time.time()) - 3600
        self.write_account(fourth, 100.0)
        self.reset = reset
        self.set_account_list([self.second, fourth])
        self.start(self.worktree("reset-replacement"), "--account", "codex-2", FALSO_SIN_CUOTA_EN=self.second)
        self.assertEqual([self.call_home(4), self.call_home(5)], [str(self.second), str(fourth)])

    def test_continue_fails_over_with_corrections_and_requires_saved_brief_to_restart(self):
        worktree = self.worktree("continue-failover")
        state = self.state(worktree)
        self.start(worktree, brief="encargo de continuar")
        session_id = self.saved(state)["sesion"]
        self.codex(worktree, "--continue", "arregla X", FALSO_SIN_CUOTA_EN=self.second, FALSO_USADO_SIN_CUOTA=50)
        self.assertEqual(self.attempts(2), [("codex-2", "sin_cuota", 2), ("codex", "ok", 3)])
        self.assertIn("arregla X", read(self.call_file("stdin", 2)))
        self.assertEqual(self.call(3)["argv"], codex_argv(state / "codex-3.md", resume=session_id, model="gpt-de-config"))
        self.assertEqual(self.call_home(3), str(self.first))
        self.assert_fields(self.saved(state), cuenta="codex", sesion=session_id, ronda=3)
        self.assertEqual(read(state / "encargo.md"), "encargo de continuar\n")

        self.codex(
            worktree, "--continue", "otra corrección", FALSO_SIN_CUOTA_EN=self.first,
            FALSO_RESUME_FALLA_EN=self.second, FALSO_USADO_SIN_CUOTA=50,
        )
        self.assertEqual(len(self.calls()), 6)
        self.assertIn(
            "## Brief\n\nencargo de continuar\n\nFixes from the director:\n\notra corrección\n\nA previous attempt stopped partway",
            read(self.call_file("stdin")),
        )
        self.assertEqual(self.saved(state)["cuenta"], "codex-2")

        (state / "encargo.md").unlink()
        result = self.codex(
            worktree, "--continue", "sin encargo guardado", code=1, FALSO_SIN_CUOTA_EN=self.second,
            FALSO_RESUME_FALLA_EN=self.first, FALSO_USADO_SIN_CUOTA=50,
        )
        self.assertIn("the original brief (encargo.md) is missing", result.stderr)
        self.assertEqual(len(self.calls()), 8)

    def test_only_account_exhausted(self):
        self.set_account_list([self.second])
        result = self.start(self.worktree("one-account"), code=3, FALSO_SIN_CUOTA=1)
        self.assert_summary(result, OUT_OF_QUOTA)
        self.assert_exit_three(result, "high")

    def test_review_uses_diff_and_preserves_task_state(self):
        worktree = self.worktree("review")
        state = self.state(worktree)
        report = state / "revision-1.md"
        self.files(worktree, {
            "existente.txt": "linea inicial\nlinea cambiada en la revision\n",
            "nuevo-en-revision.txt": "contenido del archivo nuevo\n",
        })
        before = self.status(worktree)
        result = self.codex(worktree, "--review")
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(self.calls()), 1)
        argv = self.call()["argv"]
        self.assertEqual(argv, codex_argv(report, review=True, model="gpt-de-config"))
        self.assertTrue(set(argv).isdisjoint({"-s", "-C", "--uncommitted"}))
        self.assertEqual(self.call_home(), str(self.second))
        self.assertEqual(self.call()["cwd"], str(worktree))
        instructions = read(self.call_file("stdin"))
        for fragment in (
            "Review this uncommitted change against the goal implied by the diff.\n\nChanged files:",
            "Changed files:\n- existente.txt\n- nuevo-en-revision.txt\n",
            "+linea cambiada en la revision", "+contenido del archivo nuevo",
            "Full diff (git diff HEAD and new files):\n```diff\ndiff --git a/existente.txt b/existente.txt",
            "Read only the diff, those files and the project guide (AGENTS.md or CLAUDE.md). "
            "Open another file only to confirm a specific finding. Do not scan the repository. "
            "Batch file reads, use sed -n for line ranges, trim long output, and run the required checks together once.\n\nCriteria:",
            "- Scope: meet every requirement in the brief and stay within its scope.\n"
            "- Correctness: cover edge cases, errors, existing data and concurrency where applicable.\n"
            "- Tests: cover the requested behavior and fail without the fix.\n"
            "- Simplicity: reuse existing code and keep abstractions to a minimum.\n"
            "- Project rules: follow AGENTS.md or CLAUDE.md.",
            "Do not edit files. Report each finding in English with its path:line, severity (blocking or minor), and reason. "
            "If there are no findings, say so.",
        ):
            self.assertIn(fragment, instructions)
        for fragment in ("against the brief", "git status", "SECRETO"):
            self.assertNotIn(fragment, instructions)
        self.assert_summary(
            result, "Codex review: ok · account codex-2 · gpt-de-config (high) · ", TOKEN_SUMMARY,
            "Quota: 7d 30% → 31%", f"Worktree: {worktree}\n", f"Report: {report}", "---\nreview report, call 1",
        )
        self.assertNotIn("changed files", result.stdout)
        event = self.event("revision")
        self.assert_fields(
            event, cuenta="codex-2", modelo="gpt-de-config", esfuerzo="high", salida="ok", codigo=0,
            sesion=session(1), tokens=TOKENS, informe=str(report), repo=str(self.repo), tarea=str(worktree),
            worktree=str(worktree), rama="feat/review",
        )
        self.assertEqual(event["cuota_antes"][0]["usado"], 30.0)
        self.assertEqual(event["cuota_despues"][0]["usado"], 31.0)
        self.assertTrue({"ronda", "archivos", "formato"}.isdisjoint(event))
        self.assertEqual(self.events(), [])
        for suffix in (".md", ".jsonl", ".err"):
            self.assertTrue(report.with_suffix(suffix).exists())
        for name in ("codex.json", "encargo.md", "codex.pid"):
            self.assertFalse((state / name).exists())
        self.assertEqual(self.status(worktree), before)

        self.start(worktree, brief="encargo para revisar")
        saved = (state / "codex.json").read_bytes()
        self.codex(worktree, "--review")
        instructions = read(self.call_file("stdin"))
        self.assertIn("Review this uncommitted change against the brief:\n\nencargo para revisar\n\nChanged files:", instructions)
        self.assertNotIn("against the goal implied by the diff", instructions)
        self.assertEqual(self.event("revision")["informe"], str(state / "revision-2.md"))
        self.assertEqual((state / "codex.json").read_bytes(), saved)
        self.assertEqual(read(state / "encargo.md"), "encargo para revisar\n")

        self.codex(worktree, "--review", "--account", "codex")
        self.assertEqual(self.call_home(), str(self.first))
        self.assertEqual(self.call()["argv"], codex_argv(state / "revision-3.md", review=True))
        self.codex(worktree, "--review", "--brief", "-", brief="encargo directo")
        instructions = read(self.call_file("stdin"))
        self.assertIn("against the brief:\n\nencargo directo\n\nChanged files:", instructions)
        self.assertNotIn("encargo para revisar", instructions)
        self.assertEqual(read(state / "encargo.md"), "encargo para revisar\n")
        self.files(self.root, {"review brief.md": "encargo desde archivo de revisión\n"})
        self.codex(worktree, "--review", "--brief", str(self.root / "review brief.md"))
        self.assertIn("against the brief:\n\nencargo desde archivo de revisión", read(self.call_file("stdin")))
        before = len(self.calls())
        self.codex(worktree, "--review", "--brief", "-", brief="   ", code=2)
        self.codex(worktree, "--review", "--brief", str(self.root / "missing.md"), code=2)
        self.assertEqual(len(self.calls()), before)
        self.codex(worktree, "--review", FALSO_REVISION_HIJOS=2)
        event = self.event("revision")
        self.assertEqual(event["tokens"], {key: value * 2 for key, value in TOKENS.items()})
        self.assertEqual(event["cuota_despues"][0]["usado"], 32.0)

        clean = self.worktree("review-without-saved-brief")
        self.codex(clean, "--review", "--brief", "-", brief="encargo de sonnet")
        self.assertIn("against the brief:\n\nencargo de sonnet", read(self.call_file("stdin")))
        self.assertFalse((self.state(clean) / "encargo.md").exists())

    def test_review_large_diff_falls_back_to_worktree_instructions(self):
        worktree = self.worktree("large-diff")
        self.files(worktree, {"chico.txt": "archivo chico\n"})
        options = ("--review", "--brief", "-")
        self.codex(worktree, *options, brief="encargo con diff grande")
        self.assertIn("Changed files:\n- chico.txt", read(self.call_file("stdin")))
        self.files(worktree, {"enorme.txt": ("é" * 50 + "\n") * 1600})
        self.codex(worktree, *options, brief="encargo con diff grande")
        instructions = read(self.call_file("stdin"))
        self.assertIn(f"{REVIEW_FALLBACK} against this brief:\n\nencargo con diff grande\n\nCriteria:", instructions)
        for fragment in ("Changed files:", "é" * 10, "Read only the diff"):
            self.assertNotIn(fragment, instructions)
        self.assertIn("Do not edit files. Report each finding", instructions)

    def test_review_diff_handles_binary_dash_markdown_and_diff_drivers(self):
        worktree = self.worktree("diff-edge-cases")
        (worktree / "volcado.bin").write_bytes(bytes(200000))
        self.files(worktree, {
            "-": "contenido del archivo guion\n",
            "cercos.md": "texto\n```\notro texto\n",
            ".gitattributes": "*.conv diff=conv\n",
            "nuevo.conv": "texto del archivo conv\n",
            "existente.txt": "changed so Git can run the external diff\n",
        })
        self.git("config", "diff.conv.textconv", "echo CONVERTIDO", cwd=self.repo)
        external = self.root / ("external-diff.cmd" if IS_WINDOWS else "external-diff.sh")
        self.files(self.root, {
            external.name: "@echo EXTERNO\n" if IS_WINDOWS else "#!/bin/sh\necho EXTERNO\n",
        })
        external.chmod(0o755)
        self.codex(worktree, "--review", GIT_EXTERNAL_DIFF=external.as_posix())
        instructions = read(self.call_file("stdin"))
        for fragment in (
            "Changed files:", "Binary files /dev/null and b/volcado.bin differ", "+contenido del archivo guion",
            "\n````diff\n", "\n````\n\nRead only the diff", "+texto del archivo conv",
        ):
            self.assertIn(fragment, instructions)
        self.assertNotIn("EXTERNO", instructions)
        self.assertNotIn("CONVERTIDO", instructions)

    def test_review_nested_repository_falls_back(self):
        worktree = self.worktree("nested-repository")
        nested = worktree / "sub"
        nested.mkdir()
        self.git("init", "-q", cwd=nested)
        self.files(nested, {"a.txt": "dentro\n", "null": "null\n"})
        self.codex(worktree, "--review")
        instructions = read(self.call_file("stdin"))
        self.assertIn(f"{REVIEW_FALLBACK} against the goal implied by the diff.", instructions)
        self.assertNotIn("Changed files:", instructions)

    def test_review_child_logs_on_later_dates(self):
        for parent, child in (
            ("2026-01-02", "2026-01-03"), ("2026-01-02", "2026-01-05"), ("2026-01-31", "2026-02-01"),
        ):
            with self.subTest(parent=parent, child=child):
                self.reset_accounts()
                self.codex(self.worktree("review-" + child), "--review", FALSO_DIA_DEL_PADRE=parent, FALSO_DIA_DEL_HIJO=child)
                event = self.event("revision")
                self.assertEqual(event["tokens"], TOKENS)
                self.assertEqual(event["cuota_despues"][0]["usado"], 31.0)

    def test_review_restarts_on_other_account_and_exits_three_if_all_exhausted(self):
        worktree = self.worktree("review-failover")
        state = self.state(worktree)
        result = self.codex(worktree, "--review", FALSO_SIN_CUOTA_EN=self.second)
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual([self.call_home(1), self.call_home(2)], [str(self.second), str(self.first)])
        self.assertEqual(self.call()["argv"][:2], ["exec", "review"])
        self.assertEqual(read(self.call_file("stdin", 1)), read(self.call_file("stdin", 2)))
        self.assert_summary(
            result, "Account switch: codex-2 → codex (1 of 3)", "Codex review: out of quota · account codex-2 · ",
            "Codex review: ok · account codex · ",
        )
        former, latter = self.events("revision")
        self.assert_fields(former, cuenta="codex-2", salida="sin_cuota")
        self.assert_fields(latter, cuenta="codex", salida="ok")
        self.assertEqual(former["tokens"]["entrada"], 500)
        self.assertEqual(former["cuota_despues"][0]["usado"], 100.0)
        self.assertEqual(latter["cuota_antes"][0]["usado"], 60.0)
        self.assertEqual(latter["cuota_despues"][0]["usado"], 31.0)
        self.assertTrue((state / "revision-1.jsonl").exists())
        self.assertTrue((state / "revision-2.jsonl").exists())
        self.assertEqual(read(state / "revision-2.md"), "review report, call 2\n")

        self.reset_accounts()
        worktree = self.worktree("review-exhausted")
        result = self.codex(worktree, "--review", code=3, FALSO_SIN_CUOTA=1)
        self.assert_exit_three(result, "high")
        self.assert_summary(result, OUT_OF_QUOTA)
        self.assertEqual(len(self.calls()), 4)
        self.assertFalse((self.state(worktree) / "codex.pid").exists())

    def test_review_failure_and_timeout(self):
        worktree = self.worktree("review-failure")
        self.codex(worktree, "--review", code=1, FALSO_FALLA=1)
        self.assertEqual(self.event("revision")["salida"], "fallo")
        self.codex(worktree, "--review", "--max-minutes", "0.02", code=124, FALSO_DORMIR=30)
        self.assertEqual(self.event("revision")["salida"], "tiempo")

    def test_review_separate_requires_linked_worktree_and_uses_its_state(self):
        worktree = self.worktree("review-separate")
        separate = Path(f"{worktree}--codex")
        self.codex(worktree, "--review", "--separate", code=2)
        self.assertEqual(self.calls(), [])
        separate.mkdir()
        result = self.codex(worktree, "--review", "--separate", code=2)
        self.assertIn("is not a linked worktree", result.stderr)
        self.assertEqual(self.calls(), [])
        self.codex(worktree, "--continue", "x", "--separate", code=2)
        separate.rmdir()
        self.start(worktree, "--separate", brief="encargo del aparte")
        result = self.codex(worktree, "--review", "--separate")
        self.assertEqual(self.call()["cwd"], str(separate))
        self.assertIn("against the brief:\n\nencargo del aparte", read(self.call_file("stdin")))
        self.assertTrue((self.state(separate) / "revision-1.md").exists())
        self.assertFalse((self.state(worktree) / "revision-1.md").exists())
        self.assert_fields(self.event("revision"), repo=str(self.repo), tarea=str(worktree), worktree=str(separate))
        self.assert_summary(result, f"Worktree: {separate}\n")

    def test_review_rejections_leave_calls_and_metrics_untouched(self):
        result = self.codex(self.repo, "--review", code=2)
        self.assertIn("linked worktree", result.stderr)
        self.assertEqual(self.calls(), [])

        worktree = self.worktree("review-locked")
        state = self.state(worktree)
        self.files(state, {"codex.pid": f"{os.getpid()}\n"})
        result = self.codex(worktree, "--review", code=2)
        self.assertIn("a Codex run is already in progress", result.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.events("revision"), [])
        self.assertEqual(read(state / "codex.pid"), f"{os.getpid()}\n")
        (state / "codex.pid").unlink()

        for args in (
            ("--brief", "-", "--setup", "true"),
            ("--continue", "x"),
            ("--adopt",),
            ("--class", "normal"),
            ("--setup", "true"),
            ("--max-minutes", "cero"),
            ("--account", "nadie"),
        ):
            with self.subTest(args=args):
                self.codex(worktree, "--review", *args, brief="x", code=2)
        self.assertEqual(self.calls(), [])

    def test_run_counts_only_new_child_tokens_on_resume(self):
        worktree = self.worktree("run-children")
        state = self.state(worktree)
        with_child = dict(TOKENS, entrada=3100, salida=360)
        self.start(worktree, FALSO_HIJO_DE_CORRIDA=1)
        self.assertEqual(self.event()["tokens"], with_child)
        self.assertEqual(self.saved(state)["acumulado"], with_child)
        self.codex(worktree, "--continue", "ajusta", FALSO_HIJO_DE_CORRIDA=1)
        self.assertEqual(self.event()["tokens"], with_child)
        self.assertEqual(self.saved(state)["acumulado"], {key: value * 2 for key, value in with_child.items()})
        self.codex(worktree, "--continue", "ajusta otra vez")
        self.assertEqual(self.event()["tokens"], TOKENS)

    def test_unknown_token_formats_in_run_and_review(self):
        for fault, missing in (
            ("FALSO_SIN_INPUT_TOKENS", "info.total_token_usage.input_tokens"),
            ("FALSO_SIN_INFO", "info"),
            ("FALSO_SIN_PAYLOAD", "payload"),
        ):
            with self.subTest(fault=fault):
                self.reset_accounts()
                worktree = self.worktree(f"run-{fault.lower()}")
                result = self.start(worktree, **{fault: 1})
                event = self.event()
                self.assert_unknown(result, event, missing)
                self.assertNotIn(" input (", result.stdout)
                self.assertEqual(result.stderr, "")
                self.assert_fields(event, salida="ok", cuenta="codex-2")
                self.assertIsNone(self.saved(self.state(worktree))["acumulado"])
                if fault != "FALSO_SIN_PAYLOAD":
                    self.reset_accounts()
                    result = self.codex(self.worktree(f"review-{fault.lower()}"), "--review", **{fault: 1})
                    self.assert_unknown(result, self.event("revision"), missing)

    def test_review_without_child_marks_format_and_without_log_uses_stream(self):
        worktree = self.worktree("review-no-child")
        result = self.codex(worktree, "--review", FALSO_REVISION_HIJOS=0)
        self.assert_unknown(result, self.event("revision"), "session_meta.parent_thread_id")
        self.reset_accounts()
        result = self.codex(self.worktree("review-no-log"), "--review", FALSO_REVISION_SIN_REGISTRO=1)
        self.assert_summary(result, TOKEN_SUMMARY)
        event = self.event("revision")
        self.assertEqual(event["tokens"], TOKENS)
        self.assertNotIn("formato", event)

    def test_null_info_uses_stream_and_missing_payload_on_resume_marks_format(self):
        worktree = self.worktree("null-info")
        self.start(worktree, FALSO_INFO_NULO=1)
        event = self.event()
        self.assertEqual(event["tokens"], TOKENS)
        self.assertNotIn("formato", event)

        worktree = self.worktree("resume-payload")
        state = self.state(worktree)
        self.start(worktree)
        self.assertEqual(self.saved(state)["acumulado"], TOKENS)
        result = self.codex(worktree, "--continue", "ajusta", FALSO_SIN_PAYLOAD=1)
        event = self.event()
        self.assert_unknown(result, event, "payload")
        self.assertNotIn(" input (", result.stdout)
        self.assertEqual(event["ronda"], 2)
        self.assertIsNone(self.saved(state)["acumulado"])

    def test_unknown_quota_format_account_selection(self):
        self.clear_account_log(self.second)
        self.write_account(self.second, 5, unknown=True)
        self.start(self.worktree("skip-unknown-account"))
        self.assertEqual(self.call_home(), str(self.first))
        self.start(self.worktree("request-unknown-account"), "--account", "codex-2")
        self.assertEqual(self.call_home(), str(self.second))
        for account in self.homes[:2]:
            self.clear_account_log(account)
            self.write_account(account, 5, unknown=True)
        result = self.start(self.worktree("all-unknown-accounts"), code=2)
        self.assertIn("check with orquesta formats", result.stderr)
        self.assertEqual(len(self.calls()), 2)

        self.reset_accounts()
        self.clear_account_log(self.second)
        self.write_account(self.second, 5, unknown=True)
        result = self.start(
            self.worktree("unknown-failover"), "--account", "codex", code=3, FALSO_SIN_CUOTA_EN=self.first,
        )
        self.assertEqual(len(self.calls()), 3)
        self.assert_summary(result, OUT_OF_QUOTA)

    def test_recommendation_skips_comparison_when_claude_is_at_limit(self):
        self.git("config", "--global", "orquesta.mode", "mixed")
        self.git("config", "--global", "orquesta.codexReserve", "60")
        self.git("config", "--global", "orquesta.compare", "3")
        claude = self.root / "claude account"
        self.env["CLAUDE_CONFIG_DIR"] = str(claude)
        now = time.time()
        for hours, days, action, reason in (
            (90, 50, "codex", "claude at limit"),
            (50, 85, "codex", "claude at limit"),
            (50, 50, "compare", None),
        ):
            with self.subTest(five_hour=hours, seven_day=days):
                quota = {
                    "five_hour": {"used_percentage": hours, "resets_at": self.reset},
                    "seven_day": {"used_percentage": days, "resets_at": self.reset},
                }
                self.files(claude, {"orquesta-cuota.json": json.dumps(quota)})
                with self.patched_environ():
                    recommendation = codex_lib.recomendar("normal", self.repo, now)
                    self.assertEqual(codex_lib.comparaciones_pendientes(self.repo), 3)
                self.assert_fields(recommendation, accion=action, motivo=reason, cuenta="codex-2", libre=70.0)

    def test_codex_config_and_environment_account_aliases(self):
        self.git("config", "--global", "orquesta.modo", "mixto")
        self.git("config", "--global", "orquesta.comparar", "4")
        self.git("config", "--global", "orquesta.codexReserva", "25")
        self.git("config", "--global", "orquesta.codexCuentas", str(self.first))
        self.env["ORQUESTA_CODEX_CUENTAS"] = str(self.second)
        with self.patched_environ():
            self.assertTrue(codex_lib.modo_mixto(self.repo))
            self.assertEqual(codex_lib.comparaciones_pendientes(self.repo), 4)
            self.assertEqual(codex_lib.reserva_de(self.repo), 25)
            self.assertEqual(codex_lib.cuentas_codex(self.repo), list(map(str, self.homes[:2])))
        self.env.pop("ORQUESTA_CODEX_ACCOUNTS")
        with self.patched_environ():
            self.assertEqual(codex_lib.cuentas_codex(self.repo), [str(self.second)])
        self.env.pop("ORQUESTA_CODEX_CUENTAS")
        with self.patched_environ():
            self.assertEqual(codex_lib.cuentas_codex(self.repo), [str(self.first)])
        self.git("config", "--global", "orquesta.codexAccounts", str(self.second))
        with self.patched_environ():
            self.assertEqual(codex_lib.cuentas_codex(self.repo), [str(self.second)])
        for key in ("orquesta.codexAccounts", "orquesta.codexCuentas"):
            self.git("config", "--global", "--unset", key)
        default_home = Path(self.home) / ".codex"
        self.files(default_home, {"auth.json": "{}\n"})
        self.start(self.worktree("default-account"))
        self.assertEqual(self.call_home(), str(default_home))

    @unittest.skipUnless(IS_WINDOWS, "requires a Windows .cmd Codex executable and native paths")
    def test_windows_codex_cmd_preserves_config_and_paths(self):
        worktree = self.worktree("native-paths")
        spaced = worktree / "brief with spaces.md"
        brief = 'cambios con "comillas" y & texto'
        self.files(worktree, {spaced.name: brief})
        self.assertTrue((Path(self.bin) / "codex.cmd").is_file())
        self.assertIn("\\", str(self.second))
        self.codex(worktree, "--brief", str(spaced))
        self.assertEqual(self.call_home(), str(self.second))
        self.assertEqual(self.call()["argv"], codex_argv(
            self.state(worktree) / "codex-1.md", worktree=worktree, model="gpt-de-config",
        ))
        self.assertIn(brief, read(self.call_file("stdin")))

    def test_timeout_terminates_codex_and_descendants(self):
        worktree = self.worktree("process-tree")
        self.start(worktree, "--max-minutes", "0.08", code=124, FALSO_DORMIR=30, FAKE_CODEX_TREE=1)
        pids = [int(read(self.call_file("pid"))), *map(int, read(self.call_file("tree")).split())]
        self.assertEqual(len(pids), 3)
        for pid in pids:
            with self.subTest(pid=pid):
                self.assertTrue(wait_until(lambda: not pid_alive(pid), timeout=5))
        self.assertFalse((self.state(worktree) / "codex.pid").exists())

    @unittest.skipUnless(IS_WINDOWS, "Git for Windows adoption with core.autocrlf enabled")
    def test_windows_adopt_with_autocrlf(self):
        self.git("config", "--global", "core.autocrlf", "true")
        worktree = self.worktree("crlf-comparison")
        self.assertIn(b"\r\n", (worktree / "existente.txt").read_bytes())
        self.start(worktree, "--separate")
        separate = Path(f"{worktree}--codex")
        expected = read(separate / "existente.txt")
        self.files(worktree, {"nuevo-sonnet.txt": "backup\n"})
        result = self.codex(worktree, "--adopt")
        self.assertIn("applied the Codex changes", result.stdout)
        self.assertEqual(read(worktree / "existente.txt"), expected)
        self.assertEqual((worktree / "codex.bin").read_bytes(), (separate / "codex.bin").read_bytes())
        self.assertEqual(self.status(worktree), CHANGED_STATUS)
        self.assertFalse((worktree / "nuevo-sonnet.txt").exists())
        self.assertIn("nuevo-sonnet.txt", read(Path(self.event("adopcion")["respaldo"])))

    @unittest.skipUnless(IS_WINDOWS, "requires Git for Windows Bash")
    def test_windows_setup_uses_git_bash(self):
        worktree = self.worktree("git-bash-setup")
        command = "printf '%s' bash > setup-shell.txt"
        self.start(worktree, "--setup", command, via="bash")
        self.assertEqual(read(worktree / "setup-shell.txt"), "bash")
        self.assert_fields(self.event("preparacion"), comando=command, codigo=0)

    @unittest.skipUnless(IS_WINDOWS, "requires the Windows cmd shell")
    def test_windows_setup_falls_back_to_cmd(self):
        worktree = self.worktree("cmd-setup")
        self.files(worktree, {"brief.md": "encargo\n"})
        command = "if 1==1 echo cmd>setup-shell.txt"
        script = (
            "import sys; from unittest import mock; import cmd_codex; "
            "mock.patch.object(cmd_codex, 'git_bash', return_value=None).start(); "
            "sys.exit(cmd_codex.main(sys.argv[1:]))"
        )
        result = subprocess.run(
            [sys.executable, "-c", script, "--setup", command, "--brief", "brief.md"],
            cwd=worktree, env=dict(self.env, PYTHONPATH=str(Path(self.plugin_root) / "lib")),
            capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(read(worktree / "setup-shell.txt").strip(), "cmd")
        self.assert_fields(self.event("preparacion"), comando=command, codigo=0)
