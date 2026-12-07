import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

import orquesta_codex as codex_lib
import orquesta_platform as platform
import orquesta_registro as registro_lib

RAIZ_PLUGIN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
USO = (
    "usage: orquesta codex [--separate] [--class mechanical|normal|hard] [--account <label>] "
    '[--setup "<command>"] [--max-minutes <minutes>] --brief <file|->\n'
    '       orquesta codex [--separate] [--max-minutes <minutes>] --continue "<fixes>"\n'
    "       orquesta codex --adopt\n"
    "       orquesta codex --review [--separate] [--account <label>] [--max-minutes <minutes>] [--brief <file|->]\n"
    "--setup runs with /bin/sh -c on POSIX, or Git Bash -c on Windows when available, otherwise cmd /c\n"
    "exit codes: 0 ok, 1 failure, 2 rejected or invalid usage, 3 out of quota, 124 timeout, 130 interrupted"
)
SALIDA_FALLO = 1
SALIDA_USO = 2
SALIDA_SIN_CUOTA = 3
SALIDA_TIEMPO = 124
SALIDA_INTERRUMPIDO = 130
SIN_ENCARGO = "orquesta codex: cannot continue on another account: the original brief (encargo.md) is missing"
MAXIMO_DE_RELEVOS = 3
TITULO_DE_CORRIDA = "Codex"
TITULO_DE_REVISION = "Codex review"
MINUTOS_PREDETERMINADOS = 40
ESFUERZO_DE_REVISION = "high"
SIGUIENTE_PASO_SIN_CUOTA_EN_REVISION = "Continue with: orquesta:implementer model=sonnet effort=high"
CRITERIOS_DE_REVISION = (
    "Criteria:\n"
    "- Scope: meet every requirement in the brief and stay within its scope.\n"
    "- Correctness: cover edge cases, errors, existing data and concurrency where applicable.\n"
    "- Tests: cover the requested behavior and fail without the fix.\n"
    "- Simplicity: reuse existing code and keep abstractions to a minimum.\n"
    "- Project rules: follow AGENTS.md or CLAUDE.md."
)
CIERRE_DE_REVISION = (
    "Do not edit files. Report each finding in English with its path:line, severity (blocking or minor), and reason. "
    "If there are no findings, say so."
)
INTRODUCCION_DE_REVISION = (
    "Review the uncommitted changes in this worktree "
    "(git status, git diff HEAD for staged and unstaged changes, and new untracked files)"
)
LIMITE_DE_DIFF_EN_REVISION = 150_000
CONSIGNA_DE_REVISION_CON_DIFF = (
    "Read only the diff, those files and the project guide (AGENTS.md or CLAUDE.md). "
    "Open another file only to confirm a specific finding. Do not scan the repository. "
    "Batch file reads, use sed -n for line ranges, trim long output, and run the required checks together once."
)
PATRON_DE_REVISION = re.compile(r"revision-(\d+)\.(?:md|jsonl|err)$")
SEGUNDOS_DE_GRACIA = 10
SEGUNDOS_DE_ESPERA_DEL_LECTOR = 5
PREAMBULO = (
    "You are the Orquesta implementer working in Codex, in an isolated environment that can write only to this worktree. "
    "Follow the rules below and the project guides, including the root CLAUDE.md, any CLAUDE.md in folders you edit, "
    "and AGENTS.md. Do not commit, push or open a PR. The director handles that after reviewing your work. "
    "Write your final report in English."
)
AVISO_DE_RELEVO = (
    "The previous account ran out of quota. Pick up where you left off with the same brief and report format.\n"
)
AVISO_DE_INTENTO_A_MEDIAS = (
    "A previous attempt stopped partway through this worktree. Check `git status` and `git diff` and finish the work "
    "while preserving changes that already meet the brief."
)
PATRON_SIN_CUOTA = re.compile(r"usage limit|rate limit|quota|limit reached", re.IGNORECASE)
FLAG_OPTIONS = {"--separate": "aparte", "--adopt": "adoptar", "--review": "revisar"}
OPCIONES_CON_VALOR = {
    "--class": "clase",
    "--account": "cuenta",
    "--setup": "preparar",
    "--max-minutes": "tiempo_max",
    "--brief": "encargo",
    "--continue": "continuar",
}
OPCIONES_DE_CORRIDA_NUEVA = {
    "--separate", "--class", "--account", "--setup", "--max-minutes", "--brief",
}
OPCIONES_DE_CONTINUACION = {"--separate", "--max-minutes", "--continue"}
OPCIONES_DE_ADOPCION = {"--adopt"}
OPCIONES_DE_REVISION = {"--review", "--separate", "--account", "--max-minutes", "--brief"}
DIFERENCIA_CON_HEAD = [
    "diff", "--cached", "--binary", "--no-color", "--no-ext-diff",
    "--src-prefix=a/", "--dst-prefix=b/", "HEAD",
]


class Rechazo(Exception):
    pass


class Fallo(Exception):
    pass


def leer_argumentos(argumentos):
    opciones = {
        "aparte": False,
        "adoptar": False,
        "revisar": False,
        "clase": "normal",
        "cuenta": None,
        "preparar": None,
        "tiempo_max": str(MINUTOS_PREDETERMINADOS),
        "encargo": None,
        "continuar": None,
    }
    dadas = set()
    pendientes = list(argumentos)
    while pendientes:
        actual = pendientes.pop(0)
        if actual in FLAG_OPTIONS:
            opciones[FLAG_OPTIONS[actual]] = True
        elif actual in OPCIONES_CON_VALOR and pendientes:
            opciones[OPCIONES_CON_VALOR[actual]] = pendientes.pop(0)
        else:
            return None
        dadas.add(actual)
    return validar_opciones(opciones, dadas)


def validar_opciones(opciones, dadas):
    if opciones["adoptar"]:
        permitidas = OPCIONES_DE_ADOPCION
    elif opciones["revisar"]:
        permitidas = OPCIONES_DE_REVISION
    elif opciones["continuar"] is not None:
        permitidas = OPCIONES_DE_CONTINUACION
    elif opciones["encargo"] is not None:
        permitidas = OPCIONES_DE_CORRIDA_NUEVA
    else:
        return None
    clase = codex_lib.normalizar_clase(opciones["clase"])
    try:
        minutos = float(opciones["tiempo_max"])
    except ValueError:
        return None
    sin_correcciones = opciones["continuar"] is not None and not opciones["continuar"].strip()
    if not dadas <= permitidas or clase is None or not 0 < minutos < float("inf") or sin_correcciones:
        return None
    return {**opciones, "clase": clase, "tiempo_max": minutos}


def git_command(argumentos):
    executable = platform.which("git")
    if executable is None:
        raise Fallo("git is not on PATH")
    return [os.path.abspath(executable), *argumentos]


def correr_git(argumentos, directorio, salida=None):
    resultado = subprocess.run(
        git_command(argumentos),
        cwd=directorio,
        stdin=subprocess.DEVNULL,
        stdout=salida or subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if resultado.returncode != 0:
        detalle = resultado.stderr.decode("utf-8", "replace").strip() or f"exit code {resultado.returncode}"
        raise Fallo(f"git {' '.join(argumentos)} failed: {detalle}")
    return resultado


def separar_rutas(salida):
    return [os.fsdecode(ruta) for ruta in salida.split(b"\0") if ruta]


def legible(ruta):
    return ruta.encode("utf-8", "replace").decode("utf-8")


def segundos_desde(inicio):
    return int(round(time.monotonic() - inicio))


def quitar_si_existe(ruta):
    with contextlib.suppress(FileNotFoundError):
        os.unlink(ruta)


def escribir_en_stdout(texto):
    sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
    sys.stdout.flush()


def identidad_de_la_tarea():
    identidad = registro_lib.identidad()
    if identidad is None or not registro_lib.es_worktree_enlazado(os.getcwd()):
        raise Rechazo(
            "run from the task's linked worktree: "
            "this is the main checkout or is outside a git repository"
        )
    return identidad


def exigir_codex_instalado():
    executable = platform.which("codex")
    if executable is None:
        raise Rechazo("codex is not on PATH")
    return os.path.abspath(executable)


def leer_encargo(origen):
    try:
        if origen == "-":
            texto = sys.stdin.buffer.read().decode("utf-8", "replace")
        else:
            with open(platform.native_path(origen), encoding="utf-8", errors="replace") as archivo:
                texto = archivo.read()
    except OSError as error:
        raise Rechazo(f"could not read the brief ({error})")
    if not texto.strip():
        raise Rechazo("the brief is empty")
    return texto.strip()


def cuenta_para_la_corrida(etiqueta_pedida, directorio):
    cuentas = codex_lib.cuentas_con_cuota(directorio, time.time())
    if etiqueta_pedida:
        cuentas = [cuenta for cuenta in cuentas if cuenta["etiqueta"] == etiqueta_pedida]
        if not cuentas:
            raise Rechazo(f"no Codex account with label {etiqueta_pedida}")
    elif not cuentas:
        raise Rechazo("no signed-in Codex accounts: set CODEX_HOME and run codex login")
    elegibles = codex_lib.con_formato_conocido(cuentas)
    if not elegibles and etiqueta_pedida:
        return cuentas[0]
    if not elegibles:
        raise Rechazo(
            f"no Codex account has a known quota format: {registro_lib.REVISAR_FORMATOS}"
        )
    return codex_lib.elegir_cuenta(elegibles)


def cuerpo_del_implementador():
    with open(os.path.join(RAIZ_PLUGIN, "agents", "implementador.md"), encoding="utf-8") as archivo:
        texto = archivo.read()
    cierre = texto.find("\n---\n", 3) if texto.startswith("---\n") else -1
    return (texto[cierre + 5:] if cierre != -1 else texto).strip()


def instrucciones_nuevas(encargo):
    return f"{PREAMBULO}\n\n{cuerpo_del_implementador()}\n\n## Brief\n\n{encargo}\n"


def instrucciones_de_correccion(correcciones):
    return (
        f"Fixes from the director:\n\n{correcciones.strip()}\n\n"
        "Report in English using the same format.\n"
    )


def leer_diff_acotado(argumentos, destino, restante, exigir_salida):
    proceso = subprocess.Popen(
        git_command(argumentos),
        cwd=destino,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        salida = proceso.stdout.read(restante + 1)
        if len(salida) > restante:
            proceso.kill()
            return None
    finally:
        proceso.stdout.close()
        proceso.wait()
    if proceso.returncode != (1 if exigir_salida else 0) or (exigir_salida and not salida):
        return None
    return salida


def diff_de_revision(destino):
    try:
        modificados = separar_rutas(correr_git(["diff", "HEAD", "--name-only", "-z"], destino).stdout)
        nuevos = separar_rutas(
            correr_git(["ls-files", "--others", "--exclude-standard", "-z"], destino).stdout
        )
    except (Fallo, OSError):
        return None
    if any(ruta.endswith("/") for ruta in nuevos):
        return None
    partes = []
    restante = LIMITE_DE_DIFF_EN_REVISION
    comandos = [(["diff", "HEAD", "--no-color", "--no-ext-diff", "--no-textconv"], False)]
    for ruta in nuevos:
        ruta_segura = "./-" if ruta == "-" else ruta
        comandos.append(
            (
                ["diff", "--no-index", "--no-color", "--no-ext-diff", "--no-textconv", "--", "/dev/null", ruta_segura],
                True,
            )
        )
    try:
        for argumentos, exigir_salida in comandos:
            salida = leer_diff_acotado(argumentos, destino, restante, exigir_salida)
            if salida is None:
                return None
            partes.append(salida)
            restante -= len(salida)
    except OSError:
        return None
    return modificados + nuevos, b"".join(partes).decode("utf-8", "replace")


def cerco_de_diff(diff):
    rachas = re.findall(r"`+", diff)
    return "`" * max([3] + [len(racha) + 1 for racha in rachas])


def instrucciones_de_revision(encargo, destino):
    contenido = diff_de_revision(destino)
    if contenido is None:
        if encargo:
            objetivo = f"{INTRODUCCION_DE_REVISION} against this brief:\n\n{encargo}"
        else:
            objetivo = f"{INTRODUCCION_DE_REVISION} against the goal implied by the diff."
        return f"{objetivo}\n\n{CRITERIOS_DE_REVISION}\n\n{CIERRE_DE_REVISION}\n"
    archivos, diff = contenido
    if encargo:
        objetivo = f"Review this uncommitted change against the brief:\n\n{encargo}"
    else:
        objetivo = "Review this uncommitted change against the goal implied by the diff."
    lista = "\n".join(f"- {legible(ruta)}" for ruta in archivos)
    diff = diff.rstrip("\n")
    cerco = cerco_de_diff(diff)
    return (
        f"{objetivo}\n\nChanged files:\n{lista}\n\n"
        f"Full diff (git diff HEAD and new files):\n{cerco}diff\n{diff}\n{cerco}\n\n"
        f"{CONSIGNA_DE_REVISION_CON_DIFF}\n\n{CRITERIOS_DE_REVISION}\n\n{CIERRE_DE_REVISION}\n"
    )


def instrucciones_de_reemplazo(contexto):
    partes = [contexto["encargo"]]
    if contexto["correcciones"]:
        partes.append(f"Fixes from the director:\n\n{contexto['correcciones'].strip()}")
    partes.append(AVISO_DE_INTENTO_A_MEDIAS)
    return instrucciones_nuevas("\n\n".join(partes))


def copiar_archivos_incluidos(tarea, destino):
    if not os.path.isfile(os.path.join(tarea, ".worktreeinclude")):
        return
    listado = correr_git(
        ["ls-files", "--others", "--ignored", "--exclude-from=.worktreeinclude", "-z"], tarea
    )
    for relativa in separar_rutas(listado.stdout):
        origen = os.path.join(tarea, relativa)
        if not (os.path.islink(origen) or os.path.isfile(origen)):
            continue
        copia = os.path.join(destino, relativa)
        try:
            os.makedirs(os.path.dirname(copia), exist_ok=True)
            shutil.copy2(origen, copia, follow_symlinks=False)
        except OSError as error:
            raise Fallo(f"could not copy {relativa} to the separate worktree ({error})")


def crear_worktree_aparte(tarea, ruta):
    correr_git(["worktree", "add", "--detach", ruta, "HEAD"], tarea)
    correr_git(["worktree", "lock", "--reason", registro_lib.RAZON_DE_BLOQUEO, ruta], tarea)
    copiar_archivos_incluidos(tarea, ruta)


def destino_de_corrida_nueva(aparte, identidad):
    if not aparte:
        return identidad["worktree"]
    ruta = registro_lib.ruta_aparte(identidad["tarea"])
    if os.path.exists(ruta):
        raise Rechazo(f"{ruta} already exists: use --continue or close it")
    crear_worktree_aparte(identidad["tarea"], ruta)
    return os.path.realpath(ruta)


def destino_de_continuacion(aparte, identidad):
    if not aparte:
        return identidad["worktree"]
    ruta = registro_lib.ruta_aparte(identidad["tarea"])
    if not os.path.isdir(ruta):
        raise Rechazo(f"{ruta} does not exist: start a new run with --separate to create it")
    destino = os.path.realpath(ruta)
    del_aparte = registro_lib.identidad(destino) if registro_lib.es_worktree_enlazado(destino) else None
    if (
        del_aparte is None
        or not platform.same_path(del_aparte["worktree"], destino)
        or not platform.same_path(del_aparte["repo"], identidad["repo"])
    ):
        raise Rechazo(f"{ruta} is not a linked worktree of {identidad['repo']}: start a new run with --separate to create it")
    return destino


def ruta_de_estado(destino):
    git_dir = correr_git(["rev-parse", "--absolute-git-dir"], destino).stdout
    return os.path.normpath(os.path.join(os.fsdecode(git_dir).strip(), "orquesta"))


def leer_pid(ruta):
    try:
        with open(ruta, encoding="utf-8") as archivo:
            pid = int(archivo.read().strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def pid_vivo(pid):
    return pid is not None and platform.pid_alive(pid)


def tomar_pid(ruta):
    for _ in range(2):
        try:
            descriptor = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pid = leer_pid(ruta)
            if pid_vivo(pid):
                raise Rechazo(f"a Codex run is already in progress (pid {pid})")
            quitar_si_existe(ruta)
            continue
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as archivo:
            archivo.write(f"{os.getpid()}\n")
        return
    raise Rechazo(f"could not acquire {ruta}")


@contextlib.contextmanager
def candado(ruta):
    tomar_pid(ruta)
    try:
        yield
    finally:
        quitar_si_existe(ruta)


def leer_json_de_estado(estado):
    try:
        with open(os.path.join(estado, "codex.json"), encoding="utf-8") as archivo:
            guardado = json.load(archivo)
    except (OSError, ValueError):
        return None
    return guardado if isinstance(guardado, dict) else None


def leer_estado_guardado(estado, destino):
    guardado = leer_json_de_estado(estado)
    if guardado is None:
        raise Rechazo(f"no previous run in {destino}: use --brief")
    if not guardado.get("sesion"):
        raise Rechazo("the previous run did not open a Codex session: use --brief")
    return guardado


def acumulado_guardado(estado):
    guardado = leer_json_de_estado(estado)
    acumulado = guardado.get("acumulado") if guardado else None
    if not isinstance(acumulado, dict):
        return None
    completo = all(codex_lib.es_numero(acumulado.get(campo)) for campo in codex_lib.CAMPOS_DE_USO)
    return acumulado if completo else None


def guardar_encargo(estado, encargo):
    with open(os.path.join(estado, "encargo.md"), "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write(f"{encargo}\n")


def leer_encargo_guardado(estado):
    try:
        with open(os.path.join(estado, "encargo.md"), encoding="utf-8", errors="replace") as archivo:
            return archivo.read().strip() or None
    except OSError:
        return None


def guardar_estado(estado, datos):
    descriptor, temporal = tempfile.mkstemp(dir=estado, prefix=".codex-")
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as archivo:
        json.dump(datos, archivo, ensure_ascii=False, indent=2)
        archivo.write("\n")
    os.replace(temporal, os.path.join(estado, "codex.json"))


def git_bash():
    git = platform.which("git")
    roots = [
        os.path.join(base, "Git")
        for name in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")
        if (base := os.environ.get(name))
    ]
    if git:
        git_dir = os.path.dirname(git)
        roots[:0] = [os.path.dirname(git_dir), os.path.dirname(os.path.dirname(git_dir))]
    for root in roots:
        bash = platform.which(os.path.join(root, "bin", "bash.exe"))
        if bash:
            return bash
    return None


def setup_command(command):
    if not platform.IS_WINDOWS:
        return ["/bin/sh", "-c", command]
    bash = git_bash()
    if bash:
        return [bash, "-c", command]
    cmd = platform.which(os.environ.get("COMSPEC") or "cmd")
    if cmd is None:
        raise Fallo("cmd is not available")
    # cmd /s removes the outer quotes and passes the command's own quotes through.
    return f'{subprocess.list2cmdline([cmd])} /d /s /c "{command}"'


def preparar(comando, destino, identidad):
    inicio = time.monotonic()
    codigo = subprocess.run(
        setup_command(comando), cwd=destino, stdin=subprocess.DEVNULL
    ).returncode
    registro_lib.registrar(
        "preparacion",
        {"comando": comando, "codigo": codigo, "segundos": segundos_desde(inicio)},
        identidad,
    )
    if codigo != 0:
        raise Fallo(f"setup exited with code {codigo} before Codex started")


def rutas_de_la_ronda(estado, ronda):
    return {
        "informe": os.path.join(estado, f"codex-{ronda}.md"),
        "jsonl": os.path.join(estado, f"codex-{ronda}.jsonl"),
        "err": os.path.join(estado, f"codex-{ronda}.err"),
    }


def opciones_de_ejecucion(corrida):
    esfuerzo = ["-c", f'model_reasoning_effort={corrida["esfuerzo"]}']
    modelo = ["-m", corrida["modelo"]] if corrida["modelo"] else []
    # cmd.exe can corrupt embedded quotes when Codex is launched through a .cmd wrapper.
    return ["-c", "approval_policy=never", "-c", "sandbox_workspace_write.network_access=true"] + esfuerzo + modelo


def construir_comando(corrida, informe):
    if corrida["sesion"]:
        base = [corrida["executable"], "exec", "resume", "--ignore-user-config", "--json", "-c", "sandbox_mode=workspace-write"]
        return base + opciones_de_ejecucion(corrida) + ["-o", informe, corrida["sesion"], "-"]
    base = [corrida["executable"], "exec", "--ignore-user-config", "--json", "-C", corrida["destino"], "-s", "workspace-write"]
    return base + opciones_de_ejecucion(corrida) + ["-o", informe, "-"]


def construir_comando_de_revision(corrida, informe):
    modelo = ["-m", corrida["modelo"]] if corrida["modelo"] else []
    return [
        corrida["executable"], "exec", "review", "--ignore-user-config", "--json",
        "-c", "sandbox_mode=read-only",
        "-c", "approval_policy=never",
        "-c", f"model_reasoning_effort={ESFUERZO_DE_REVISION}",
        *modelo, "-o", informe, "-",
    ]


def mensaje_de_error(evento):
    mensaje = evento.get("message")
    if not isinstance(mensaje, str):
        error = evento.get("error")
        mensaje = error.get("message") if isinstance(error, dict) else error
    return mensaje if isinstance(mensaje, str) and mensaje else None


class LectorDeEventos(threading.Thread):
    def __init__(self, flujo, ruta):
        super().__init__(daemon=True)
        self.flujo = flujo
        self.ruta = ruta
        self.sesion = None
        self.tokens = codex_lib.uso_en_cero()
        self.errores = []
        self.fallo_pendiente = False

    def run(self):
        with self.flujo, open(self.ruta, "wb") as copia:
            for linea in self.flujo:
                copia.write(linea)
                copia.flush()
                self.procesar(linea)

    def procesar(self, linea):
        try:
            evento = json.loads(linea)
        except ValueError:
            return
        if not isinstance(evento, dict):
            return
        tipo = evento.get("type")
        if tipo == "thread.started" and isinstance(evento.get("thread_id"), str):
            self.sesion = evento["thread_id"]
        elif tipo == "turn.completed":
            self.sumar_uso(evento.get("usage"))
            self.fallo_pendiente = False
        elif tipo in ("turn.failed", "error"):
            self.fallo_pendiente = True
            mensaje = mensaje_de_error(evento)
            if mensaje:
                self.errores.append(mensaje)

    def sumar_uso(self, uso):
        if not isinstance(uso, dict):
            return
        for campo, clave in codex_lib.CAMPOS_DE_USO.items():
            if codex_lib.es_numero(uso.get(clave)):
                self.tokens[campo] += int(uso[clave])


def enviar_instrucciones(proceso, instrucciones):
    try:
        proceso.stdin.write(instrucciones.encode("utf-8"))
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            proceso.stdin.close()


def terminar_grupo(proceso):
    platform.terminate_tree(proceso, SEGUNDOS_DE_GRACIA)


def convertir_en_interrupcion(numero, marco):
    raise KeyboardInterrupt


def lanzar_codex(comando, corrida, rutas):
    for senal in (signal.SIGTERM, platform.hangup_signal()):
        if senal is not None:
            signal.signal(senal, convertir_en_interrupcion)
    entorno = dict(os.environ, CODEX_HOME=corrida["cuenta"]["home"])
    tiempo_agotado = False
    interrumpido = False
    inicio = time.monotonic()
    with open(rutas["err"], "wb") as errores:
        try:
            proceso = platform.popen_group(
                comando,
                cwd=corrida["destino"],
                env=entorno,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=errores,
            )
        except OSError as error:
            raise Fallo(f"could not launch codex ({error})")
        lector = LectorDeEventos(proceso.stdout, rutas["jsonl"])
        lector.start()
        threading.Thread(
            target=enviar_instrucciones, args=(proceso, corrida["instrucciones"]), daemon=True
        ).start()
        try:
            proceso.wait(timeout=corrida["tiempo_max"] * 60)
        except subprocess.TimeoutExpired:
            tiempo_agotado = True
            terminar_grupo(proceso)
        except KeyboardInterrupt:
            interrumpido = True
            terminar_grupo(proceso)
    lector.join(SEGUNDOS_DE_ESPERA_DEL_LECTOR)
    codigo = proceso.returncode
    if tiempo_agotado or interrumpido or (codigo is not None and codigo < 0):
        codigo = None
    return {
        "codigo": codigo,
        "tiempo_agotado": tiempo_agotado,
        "interrumpido": interrumpido,
        "segundos": segundos_desde(inicio),
        "sesion": lector.sesion,
        "tokens": lector.tokens,
        "errores": lector.errores,
        "fallo_pendiente": lector.fallo_pendiente,
    }


def clasificar(resultado):
    if resultado["tiempo_agotado"]:
        return "tiempo"
    if resultado["codigo"] == 0 and not resultado["fallo_pendiente"]:
        return "ok"
    if any(PATRON_SIN_CUOTA.search(mensaje) for mensaje in resultado["errores"]):
        return "sin_cuota"
    return "fallo"


def estado_del_registro(corrida):
    ruta = codex_lib.registro_de_sesion(corrida["cuenta"]["home"], corrida["sesion"])
    if ruta is None:
        return {"tamano": 0, "uso": {"estado": registro_lib.SIN_DATOS}}
    return {"tamano": os.path.getsize(ruta), "uso": codex_lib.uso_con_hijos(ruta, corrida["sesion"])}


def con_datos(uso):
    return {"estado": registro_lib.DATOS, "uso": uso}


def tokens_del_intento(ruta, sesion, registro_antes, suma_de_eventos, acumulado_previo):
    despues = codex_lib.uso_con_hijos(ruta, sesion)
    antes = registro_antes["uso"]
    if despues["estado"] == registro_lib.DESCONOCIDO:
        return despues, None
    if despues["estado"] == registro_lib.DATOS:
        if antes["estado"] == registro_lib.DESCONOCIDO:
            return antes, despues["uso"]
        base = antes["uso"] if antes["estado"] == registro_lib.DATOS else codex_lib.uso_en_cero()
        return con_datos(codex_lib.restar_uso(despues["uso"], base)), despues["uso"]
    if acumulado_previo is not None:
        return con_datos(codex_lib.restar_uso(suma_de_eventos, acumulado_previo)), suma_de_eventos
    return con_datos(suma_de_eventos), suma_de_eventos


def tokens_de_la_revision(ruta, sesion, suma_de_eventos):
    lectura = codex_lib.uso_con_hijos(ruta, sesion, exigir_hijos=True)
    return con_datos(suma_de_eventos) if lectura["estado"] == registro_lib.SIN_DATOS else lectura


def datos_de_tokens(tokens):
    if tokens["estado"] == registro_lib.DESCONOCIDO:
        return {"tokens": None, "formato": registro_lib.formato_desconocido(tokens["falta"])}
    return {"tokens": tokens["uso"]}


def leer_efectivos(corrida, ruta, tamano_antes):
    escribio_este_intento = ruta is not None and os.path.getsize(ruta) > tamano_antes
    lectura = codex_lib.leer_registro(ruta) if escribio_este_intento else None
    return {
        "modelo": (lectura and lectura["modelo"]) or corrida["modelo"],
        "esfuerzo": (lectura and lectura["esfuerzo"]) or corrida["esfuerzo"],
        "cuota_despues": (lectura and lectura["ventanas"]) or None,
    }


def archivos_con_cambios(destino):
    resultado = subprocess.run(
        git_command(["status", "--porcelain", "-z", "-uall"]),
        cwd=destino,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    if resultado.returncode != 0:
        return []
    archivos = []
    campos = iter(resultado.stdout.split(b"\0"))
    for campo in campos:
        if len(campo) < 4:
            continue
        if set(campo[:2]) & {ord("R"), ord("C")}:
            next(campos, None)
        ruta = legible(os.fsdecode(campo[3:]))
        if ruta not in archivos:
            archivos.append(ruta)
    return archivos


def con_miles(cantidad):
    return f"{cantidad:,}"


def duracion_legible(segundos):
    minutos, resto = divmod(segundos, 60)
    return f"{minutos} min {resto} s" if minutos else f"{resto} s"


def texto_de_archivos(cantidad):
    if cantidad == 0:
        return "0 changed files"
    return f"{cantidad} changed file" if cantidad == 1 else f"{cantidad} changed files"


def describir_cuota(antes, despues, ahora):
    previas = {ventana["minutos"]: ventana for ventana in antes or []}
    partes = []
    for ventana in despues or []:
        nombre = codex_lib.nombre_de_ventana(ventana["minutos"])
        final = f"{int(round(ventana['usado']))}%"
        previa = previas.get(ventana["minutos"])
        if previa is None:
            partes.append(f"{nombre} → {final}")
        else:
            inicial = int(round(codex_lib.usado_vigente(previa, ahora)))
            partes.append(f"{nombre} {inicial}% → {final}")
    return " · ".join(partes)


def leer_informe(ruta):
    try:
        with open(ruta, encoding="utf-8", errors="replace") as archivo:
            return archivo.read().strip() or "(Codex report is empty)"
    except OSError:
        return "(Codex did not leave a report)"


def linea_de_resultado(datos, titulo):
    modelo = datos["modelo"] or "default"
    status = {"ok": "ok", "fallo": "failed", "sin_cuota": "out of quota", "tiempo": "timeout"}[datos["salida"]]
    return (
        f"{titulo}: {status} · account {datos['cuenta']} · {modelo} ({datos['esfuerzo']}) "
        f"· {duracion_legible(datos['segundos'])}"
    )


def imprimir_nota_de_intento(intento, nota):
    lineas = [linea_de_resultado(intento["datos"], intento["titulo"])]
    if intento["mensaje"]:
        lineas.append(f"orquesta codex: {intento['mensaje']}")
    escribir_en_stdout("\n".join(lineas + [nota]))


def linea_de_worktree(datos, destino):
    if "archivos" not in datos:
        return f"Worktree: {destino}"
    return f"Worktree: {destino} · {texto_de_archivos(len(datos['archivos']))}"


def linea_de_tokens(datos):
    tokens = datos["tokens"]
    if tokens is None:
        missing = ", ".join(datos["formato"]["falta"])
        detail = f" (missing {missing})" if missing else ""
        return f"Tokens: unknown format{detail} · {registro_lib.REVISAR_FORMATOS}"
    return (
        f"Tokens: {con_miles(tokens['entrada'])} input ({con_miles(tokens['cache'])} cached) "
        f"· {con_miles(tokens['salida'])} output"
    )


def imprimir_resumen(intento, destino, parada=None):
    datos = intento["datos"]
    lineas = [
        linea_de_resultado(datos, intento["titulo"]),
        linea_de_tokens(datos),
    ]
    cuota = describir_cuota(datos["cuota_antes"], datos["cuota_despues"], intento["ahora_antes"])
    if cuota:
        lineas.append(f"Quota: {cuota}")
    lineas.append(linea_de_worktree(datos, destino))
    lineas.append(f"Report: {datos['informe']}")
    if intento["mensaje"] and datos["salida"] != "ok":
        lineas.append(f"orquesta codex: {intento['mensaje']}")
    if parada:
        lineas.append(parada["aviso"])
    lineas += ["---", leer_informe(datos["informe"])]
    if parada:
        lineas.append(parada["siguiente_paso"])
    escribir_en_stdout("\n".join(lineas))


def guardar_estado_de_la_corrida(estado, corrida, sesion, acumulado):
    guardar_estado(
        estado,
        {
            "sesion": sesion,
            "home": corrida["cuenta"]["home"],
            "cuenta": corrida["cuenta"]["etiqueta"],
            "modelo": corrida["modelo"],
            "esfuerzo": corrida["esfuerzo"],
            "clase": corrida["clase"],
            "ronda": corrida["ronda"],
            "acumulado": acumulado,
        },
    )


def ejecutar_intento(corrida, estado, identidad):
    rutas = rutas_de_la_ronda(estado, corrida["ronda"])
    quitar_si_existe(rutas["informe"])
    ahora_antes = time.time()
    cuota_antes = corrida.get("cuota_antes")
    if cuota_antes is None:
        cuota_antes = codex_lib.cuota_de(corrida["cuenta"]["home"], ahora_antes)["ventanas"]
    registro_antes = estado_del_registro(corrida)
    acumulado_previo = acumulado_guardado(estado) if corrida["sesion"] else None
    resultado = lanzar_codex(construir_comando(corrida, rutas["informe"]), corrida, rutas)
    sesion = resultado["sesion"] or corrida["sesion"]
    ruta_del_registro = codex_lib.registro_de_sesion(corrida["cuenta"]["home"], sesion)
    efectivos = leer_efectivos(corrida, ruta_del_registro, registro_antes["tamano"])
    tokens, acumulado = tokens_del_intento(
        ruta_del_registro, sesion, registro_antes, resultado["tokens"], acumulado_previo
    )
    datos = {
        "clase": corrida["clase"],
        "cuenta": corrida["cuenta"]["etiqueta"],
        "modelo": efectivos["modelo"],
        "esfuerzo": efectivos["esfuerzo"],
        "sesion": sesion,
        "ronda": corrida["ronda"],
        "segundos": resultado["segundos"],
        "salida": clasificar(resultado),
        "codigo": resultado["codigo"],
        **datos_de_tokens(tokens),
        "cuota_antes": cuota_antes or None,
        "cuota_despues": efectivos["cuota_despues"],
        "archivos": archivos_con_cambios(corrida["destino"]),
        "informe": rutas["informe"],
    }
    registro_lib.registrar("codex", datos, identidad)
    guardar_estado_de_la_corrida(estado, corrida, sesion, acumulado)
    return {
        "titulo": TITULO_DE_CORRIDA,
        "datos": datos,
        "mensaje": resultado["errores"][-1] if resultado["errores"] else None,
        "ahora_antes": ahora_antes,
        "interrumpido": resultado["interrumpido"],
    }


def codigo_de_salida(salida):
    return {"ok": 0, "tiempo": SALIDA_TIEMPO}.get(salida, SALIDA_FALLO)


def terminar(intento, corrida):
    imprimir_resumen(intento, corrida["destino"])
    return codigo_de_salida(intento["datos"]["salida"])


def parar_sin_cuota(intento, destino, aviso, siguiente_paso):
    imprimir_resumen(intento, destino, {"aviso": aviso, "siguiente_paso": siguiente_paso})
    return SALIDA_SIN_CUOTA


def terminar_sin_cuota(intento, corrida, aviso):
    esfuerzo = codex_lib.ESFUERZO_DE_SONNET_POR_CLASE[corrida["clase"]]
    siguiente_paso = f"Continue with: orquesta:implementer model=sonnet effort={esfuerzo}"
    return parar_sin_cuota(intento, corrida["destino"], aviso, siguiente_paso)


def trasladar_registro(home_origen, home_destino, sesion):
    try:
        return codex_lib.copiar_registro_de_sesion(home_origen, home_destino, sesion) is not None
    except OSError as error:
        print(f"orquesta codex: could not copy the session log ({error})", file=sys.stderr)
        return False


def corrida_de_reemplazo(corrida, contexto):
    if contexto["encargo"] is None:
        return None
    return {
        **corrida,
        "ronda": corrida["ronda"] + 1,
        "sesion": None,
        "es_relevo": False,
        "instrucciones": instrucciones_de_reemplazo(contexto),
    }


def corrida_de_relevo(corrida, sesion, cuenta, contexto):
    con_la_cuenta = {
        **corrida,
        "cuenta": {"home": cuenta["home"], "etiqueta": cuenta["etiqueta"]},
        "cuota_antes": cuenta["cuota"]["ventanas"],
    }
    if sesion and trasladar_registro(corrida["cuenta"]["home"], cuenta["home"], sesion):
        return {
            **con_la_cuenta,
            "ronda": corrida["ronda"] + 1,
            "sesion": sesion,
            "es_relevo": True,
            "instrucciones": AVISO_DE_RELEVO,
        }
    return corrida_de_reemplazo(con_la_cuenta, contexto)


def reemplazo_tras_reanudar_sin_exito(intento, corrida, contexto):
    reemplazo = corrida_de_reemplazo(corrida, contexto)
    if reemplazo is None:
        print(SIN_ENCARGO, file=sys.stderr)
        return None
    imprimir_nota_de_intento(
        intento,
        f"Could not resume the session in {corrida['cuenta']['etiqueta']}: "
        "starting a new run with the original brief",
    )
    return reemplazo


def elegir_cuenta_de_relevo(corrida, agotadas, relevos):
    agotadas.add(os.path.realpath(corrida["cuenta"]["home"]))
    cuenta = codex_lib.cuenta_de_relevo(corrida["destino"], time.time(), agotadas)
    if cuenta is None:
        return None, "All Codex accounts are out of quota"
    if relevos == MAXIMO_DE_RELEVOS:
        return None, f"Codex ran out of quota after {MAXIMO_DE_RELEVOS} account switches"
    return cuenta, None


def nota_de_cambio_de_cuenta(corrida, cuenta, relevos):
    return (
        f"Account switch: {corrida['cuenta']['etiqueta']} → {cuenta['etiqueta']} "
        f"({relevos + 1} of {MAXIMO_DE_RELEVOS})"
    )


def relevar(intento, corrida, contexto, agotadas, relevos):
    cuenta, aviso = elegir_cuenta_de_relevo(corrida, agotadas, relevos)
    if cuenta is None:
        return None, terminar_sin_cuota(intento, corrida, aviso)
    siguiente = corrida_de_relevo(corrida, intento["datos"]["sesion"], cuenta, contexto)
    if siguiente is None:
        print(SIN_ENCARGO, file=sys.stderr)
        return None, terminar(intento, corrida)
    imprimir_nota_de_intento(intento, nota_de_cambio_de_cuenta(corrida, cuenta, relevos))
    return siguiente, None


def ejecutar_corrida(corrida, estado, identidad, contexto):
    agotadas = set()
    relevos = 0
    while True:
        intento = ejecutar_intento(corrida, estado, identidad)
        salida = intento["datos"]["salida"]
        if intento["interrumpido"]:
            return terminar(intento, corrida)
        if salida == "fallo" and corrida["es_relevo"]:
            reemplazo = reemplazo_tras_reanudar_sin_exito(intento, corrida, contexto)
            if reemplazo is None:
                return terminar(intento, corrida)
            corrida = reemplazo
            continue
        if salida != "sin_cuota":
            return terminar(intento, corrida)
        siguiente, codigo = relevar(intento, corrida, contexto, agotadas, relevos)
        if siguiente is None:
            return codigo
        relevos += 1
        corrida = siguiente


def siguiente_numero_de_revision(estado):
    existentes = [PATRON_DE_REVISION.search(nombre) for nombre in os.listdir(estado)]
    return 1 + max((int(coincidencia.group(1)) for coincidencia in existentes if coincidencia), default=0)


def ejecutar_intento_de_revision(corrida, estado, identidad):
    numero = siguiente_numero_de_revision(estado)
    rutas = {
        "informe": os.path.join(estado, f"revision-{numero}.md"),
        "jsonl": os.path.join(estado, f"revision-{numero}.jsonl"),
        "err": os.path.join(estado, f"revision-{numero}.err"),
    }
    ahora_antes = time.time()
    cuota_antes = corrida.get("cuota_antes")
    if cuota_antes is None:
        cuota_antes = codex_lib.cuota_de(corrida["cuenta"]["home"], ahora_antes)["ventanas"]
    resultado = lanzar_codex(construir_comando_de_revision(corrida, rutas["informe"]), corrida, rutas)
    sesion = resultado["sesion"]
    ruta_del_registro = codex_lib.registro_de_sesion(corrida["cuenta"]["home"], sesion)
    lectura = codex_lib.leer_registro_con_hijos(ruta_del_registro, sesion) if ruta_del_registro else None
    tokens = tokens_de_la_revision(ruta_del_registro, sesion, resultado["tokens"])
    datos = {
        "cuenta": corrida["cuenta"]["etiqueta"],
        "modelo": (lectura and lectura["modelo"]) or corrida["modelo"],
        "esfuerzo": (lectura and lectura["esfuerzo"]) or ESFUERZO_DE_REVISION,
        "sesion": sesion,
        "segundos": resultado["segundos"],
        "salida": clasificar(resultado),
        "codigo": resultado["codigo"],
        **datos_de_tokens(tokens),
        "cuota_antes": cuota_antes or None,
        "cuota_despues": (lectura and lectura["ventanas"]) or None,
        "informe": rutas["informe"],
    }
    registro_lib.registrar("revision", datos, identidad)
    return {
        "titulo": TITULO_DE_REVISION,
        "datos": datos,
        "mensaje": resultado["errores"][-1] if resultado["errores"] else None,
        "ahora_antes": ahora_antes,
        "interrumpido": resultado["interrumpido"],
    }


def ejecutar_revision(corrida, estado, identidad):
    agotadas = set()
    relevos = 0
    while True:
        intento = ejecutar_intento_de_revision(corrida, estado, identidad)
        if intento["interrumpido"] or intento["datos"]["salida"] != "sin_cuota":
            return terminar(intento, corrida)
        cuenta, aviso = elegir_cuenta_de_relevo(corrida, agotadas, relevos)
        if cuenta is None:
            return parar_sin_cuota(intento, corrida["destino"], aviso, SIGUIENTE_PASO_SIN_CUOTA_EN_REVISION)
        imprimir_nota_de_intento(intento, nota_de_cambio_de_cuenta(corrida, cuenta, relevos))
        corrida = {
            **corrida,
            "cuenta": {"home": cuenta["home"], "etiqueta": cuenta["etiqueta"]},
            "modelo": codex_lib.modelo_de(cuenta["home"], corrida["destino"]),
            "cuota_antes": cuenta["cuota"]["ventanas"],
        }
        relevos += 1


def correr_con_candado(corrida, contexto, comando_de_preparacion=None):
    estado = ruta_de_estado(corrida["destino"])
    os.makedirs(estado, exist_ok=True)
    identidad = registro_lib.identidad(corrida["destino"])
    with candado(os.path.join(estado, "codex.pid")):
        if comando_de_preparacion:
            preparar(comando_de_preparacion, corrida["destino"], identidad)
        if contexto["guardar_encargo"]:
            guardar_encargo(estado, contexto["encargo"])
        return ejecutar_corrida(corrida, estado, identidad, contexto)


def iniciar(opciones, identidad):
    encargo = leer_encargo(opciones["encargo"])
    cuenta = cuenta_para_la_corrida(opciones["cuenta"], identidad["worktree"])
    destino = destino_de_corrida_nueva(opciones["aparte"], identidad)
    corrida = {
        "executable": opciones["executable"],
        "destino": destino,
        "cuenta": cuenta,
        "modelo": codex_lib.modelo_de(cuenta["home"], destino),
        "esfuerzo": codex_lib.ESFUERZO_POR_CLASE[opciones["clase"]],
        "clase": opciones["clase"],
        "ronda": 1,
        "sesion": None,
        "es_relevo": False,
        "instrucciones": instrucciones_nuevas(encargo),
        "tiempo_max": opciones["tiempo_max"],
    }
    contexto = {"encargo": encargo, "correcciones": None, "guardar_encargo": True}
    return correr_con_candado(corrida, contexto, opciones["preparar"])


def continuar(opciones, identidad):
    destino = destino_de_continuacion(opciones["aparte"], identidad)
    estado = ruta_de_estado(destino)
    previo = leer_estado_guardado(estado, destino)
    corrida = {
        "executable": opciones["executable"],
        "destino": destino,
        "cuenta": {"home": previo["home"], "etiqueta": previo["cuenta"]},
        "modelo": previo["modelo"],
        "esfuerzo": previo["esfuerzo"],
        "clase": previo["clase"],
        "ronda": previo["ronda"] + 1,
        "sesion": previo["sesion"],
        "es_relevo": False,
        "instrucciones": instrucciones_de_correccion(opciones["continuar"]),
        "tiempo_max": opciones["tiempo_max"],
    }
    contexto = {
        "encargo": leer_encargo_guardado(estado),
        "correcciones": opciones["continuar"],
        "guardar_encargo": False,
    }
    return correr_con_candado(corrida, contexto)


def revisar(opciones, identidad):
    destino = destino_de_continuacion(opciones["aparte"], identidad)
    cuenta = cuenta_para_la_corrida(opciones["cuenta"], destino)
    estado = ruta_de_estado(destino)
    os.makedirs(estado, exist_ok=True)
    if opciones["encargo"] is not None:
        encargo = leer_encargo(opciones["encargo"])
    else:
        encargo = leer_encargo_guardado(estado)
    corrida = {
        "executable": opciones["executable"],
        "destino": destino,
        "cuenta": cuenta,
        "modelo": codex_lib.modelo_de(cuenta["home"], destino),
        "instrucciones": instrucciones_de_revision(encargo, destino),
        "tiempo_max": opciones["tiempo_max"],
    }
    with candado(os.path.join(estado, "codex.pid")):
        return ejecutar_revision(corrida, estado, registro_lib.identidad(destino))


def verificar_adopcion(tarea, aparte):
    if not os.path.isdir(tarea) or not registro_lib.es_worktree_enlazado(tarea):
        raise Rechazo(f"{tarea} is not a linked worktree")
    if not os.path.isdir(aparte) or not registro_lib.es_worktree_enlazado(aparte):
        raise Rechazo(f"no separate worktree at {aparte}: create one with --separate")
    cabeza_de_tarea = correr_git(["rev-parse", "HEAD"], tarea).stdout
    cabeza_de_aparte = correr_git(["rev-parse", "HEAD"], aparte).stdout
    if cabeza_de_tarea != cabeza_de_aparte:
        raise Rechazo("HEAD differs between the task and the separate worktree")
    pid = leer_pid(os.path.join(ruta_de_estado(aparte), "codex.pid"))
    if pid_vivo(pid):
        raise Rechazo(f"Codex is still running in {aparte} (pid {pid})")


def reiniciar_indice(directorio):
    subprocess.run(
        git_command(["reset", "-q"]), cwd=directorio, stdin=subprocess.DEVNULL, capture_output=True
    )


def abrir_parche(ruta):
    try:
        return open(ruta, "xb")
    except FileExistsError:
        raise Fallo(f"{ruta} already exists: wait a second and retry")


def guardar_parche(directorio, ruta):
    correr_git(["add", "-A"], directorio)
    try:
        with abrir_parche(ruta) as salida:
            correr_git(DIFERENCIA_CON_HEAD, directorio, salida)
        nombres = correr_git(["diff", "--cached", "--name-only", "-z", "HEAD"], directorio).stdout
    finally:
        reiniciar_indice(directorio)
    return [legible(nombre) for nombre in separar_rutas(nombres)]


def reemplazar_cambios(tarea, parche_de_codex):
    correr_git(["checkout", "--", "."], tarea)
    correr_git(["clean", "-fd"], tarea)
    if os.path.getsize(parche_de_codex) > 0:
        correr_git(["apply", "--binary", "--whitespace=nowarn", parche_de_codex], tarea)


def adoptar():
    identidad = identidad_de_la_tarea()
    tarea = identidad["tarea"]
    aparte = registro_lib.ruta_aparte(tarea)
    verificar_adopcion(tarea, aparte)
    carpeta = os.path.join(registro_lib.directorio_de_datos(), "comparar")
    os.makedirs(carpeta, mode=0o700, exist_ok=True)
    marca = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    base = os.path.join(carpeta, f"{os.path.basename(tarea)}-{marca}")
    parche_de_codex = f"{base}-codex.patch"
    respaldo = f"{base}-sonnet.patch"
    archivos = guardar_parche(aparte, parche_de_codex)
    guardar_parche(tarea, respaldo)
    try:
        reemplazar_cambios(tarea, parche_de_codex)
    except Fallo as error:
        raise Fallo(f'{error}. To restore the task changes, run git -C "{tarea}" apply "{respaldo}"')
    registro_lib.registrar(
        "adopcion",
        {"respaldo": respaldo, "parche_codex": parche_de_codex, "archivos": archivos},
        registro_lib.identidad(tarea),
    )
    resultado = (
        f"applied the Codex changes to the task ({texto_de_archivos(len(archivos))})"
        if archivos
        else "the Codex patch was empty and the task changes were cleared"
    )
    escribir_en_stdout(
        f"Adoption: {resultado}\n"
        f"Task backup: {respaldo}\n"
        f"Codex patch: {parche_de_codex}"
    )
    return 0


def correr(opciones):
    if opciones["adoptar"]:
        return adoptar()
    identidad = identidad_de_la_tarea()
    opciones["executable"] = exigir_codex_instalado()
    if opciones["revisar"]:
        return revisar(opciones, identidad)
    if opciones["continuar"] is not None:
        return continuar(opciones, identidad)
    return iniciar(opciones, identidad)


def main(argv) -> int:
    if argv in (["--help"], ["-h"]):
        print(USO)
        return 0
    opciones = leer_argumentos(argv)
    if opciones is None:
        print(USO, file=sys.stderr)
        return SALIDA_USO
    try:
        return correr(opciones)
    except Rechazo as error:
        print(f"orquesta codex: {error}", file=sys.stderr)
        return SALIDA_USO
    except Fallo as error:
        print(f"orquesta codex: {error}", file=sys.stderr)
        return SALIDA_FALLO
    except KeyboardInterrupt:
        print("orquesta codex: interrupted", file=sys.stderr)
        return SALIDA_INTERRUMPIDO
