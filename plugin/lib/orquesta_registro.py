import codecs
import datetime
import json
import os
import subprocess
import sys

import orquesta_platform

SUFIJO_APARTE = "--codex"
RAZON_DE_BLOQUEO = "orquesta-comparacion"
METRICAS = "metricas.jsonl"
CUOTA = "cuota.jsonl"
DATOS = "datos"
SIN_DATOS = "sin_datos"
DESCONOCIDO = "desconocido"
REVISAR_FORMATOS = "check with orquesta formats"

CONFIG_ALIASES = {
    "orquesta.mode": "orquesta.modo",
    "orquesta.cleanup": "orquesta.limpieza",
    "orquesta.direct": "orquesta.directo",
    "orquesta.compare": "orquesta.comparar",
    "orquesta.codexAccounts": "orquesta.codexCuentas",
    "orquesta.codexReserve": "orquesta.codexReserva",
    "orquesta.codexModel": "orquesta.codexModelo",
}
ENV_ALIASES = {
    "ORQUESTA_ACCOUNTS": "ORQUESTA_CUENTAS",
    "ORQUESTA_CODEX_ACCOUNTS": "ORQUESTA_CODEX_CUENTAS",
    "ORQUESTA_DATA": "ORQUESTA_DATOS",
    "ORQUESTA_SHELL_RC": "ORQUESTA_ZSHRC",
    "ORQUESTA_MODEL": "ORQUESTA_MODELO",
    "ORQUESTA_PERMISSION_MODE": "ORQUESTA_PERMISOS",
    "ORQUESTA_PR_LIMIT": "ORQUESTA_LIMITE_PR",
}
VALUE_ALIASES = {"orquesta.mode": {"mixto": "mixed"}}


def unir_faltas(*listas):
    unidas = []
    for lista in listas:
        for falta in lista:
            if falta not in unidas:
                unidas.append(falta)
    return unidas


def formato_desconocido(falta):
    return {"estado": DESCONOCIDO, "falta": unir_faltas(falta)}


def texto_de_formato_desconocido(falta, *, include_hint=True):
    detail = f" (missing {', '.join(falta)})" if falta else ""
    hint = f" · {REVISAR_FORMATOS}" if include_hint else ""
    return f"unknown format{detail}{hint}"


def env_value(name, default=None):
    for candidate in (name, ENV_ALIASES.get(name)):
        value = os.environ.get(candidate) if candidate else None
        if value:
            return value
    return default


def resolve_data_dir():
    return env_value("ORQUESTA_DATA") or orquesta_platform.default_data_dir()


def directorio_de_datos():
    ruta = resolve_data_dir()
    os.makedirs(ruta, mode=0o700, exist_ok=True)
    return ruta


def ahora_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git(argumentos, directorio=None):
    try:
        resultado = subprocess.run(
            ["git", *argumentos], cwd=directorio, capture_output=True, text=True
        )
    except OSError:
        return None
    return resultado.stdout.strip() if resultado.returncode == 0 else None


def list_worktrees(executable, directory=None):
    try:
        for nul in (True, False):
            command = [executable, "worktree", "list", "--porcelain"]
            if nul:
                command.append("-z")
            result = subprocess.run(
                command, cwd=directory, capture_output=True, stdin=subprocess.DEVNULL,
                encoding="utf-8", errors="surrogateescape",
            )
            if result.returncode == 0:
                return _worktree_entries(result.stdout, nul)
    except OSError:
        pass
    return None


def _worktree_entries(output, nul):
    separator = "\0" if nul else "\n"
    worktrees = []
    for block in output.split(separator * 2):
        fields = {}
        for line in block.split(separator):
            key, _, value = line.partition(" ")
            if not key:
                continue
            if not nul and len(value) >= 2 and value.startswith('"') and value.endswith('"'):
                quoted = value[1:-1].encode("utf-8", errors="surrogateescape")
                value = codecs.escape_decode(quoted)[0].decode("utf-8", errors="surrogateescape")
            fields[key] = value
        if "worktree" in fields:
            fields["worktree"] = orquesta_platform.native_path(fields["worktree"])
            worktrees.append(fields)
    return worktrees


def leer_config(clave, directorio=None, defecto=None):
    valor = git(["config", "--get", clave], directorio)
    return valor if valor else defecto


def _config_entry(key, directory, args):
    value = git(["config", *args, "--get", key], directory)
    if value == "false" and "--type=bool" in args:
        raw_args = [arg for arg in args if arg != "--type=bool"]
        if not git(["config", *raw_args, "--get", key], directory):
            return None
    return value


def config_value(key, directory=None, default=None, args=()):
    for candidate in (key, CONFIG_ALIASES.get(key)):
        value = _config_entry(candidate, directory, args) if candidate else None
        if value:
            return VALUE_ALIASES.get(key, {}).get(value.lower(), value)
    return default


def config_key_in_use(key, directory=None, args=()):
    old = CONFIG_ALIASES.get(key)
    if not old or _config_entry(key, directory, args):
        return key
    return old if _config_entry(old, directory, args) else key


def es_worktree_enlazado(directorio):
    propio = git(["rev-parse", "--path-format=absolute", "--git-dir"], directorio)
    comun = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], directorio)
    return bool(propio and comun and os.path.realpath(propio) != os.path.realpath(comun))


def ruta_aparte(tarea):
    return tarea + SUFIJO_APARTE


def tarea_de(worktree):
    return worktree[: -len(SUFIJO_APARTE)] if worktree.endswith(SUFIJO_APARTE) else worktree


def identidad(directorio=None):
    raiz = git(["rev-parse", "--show-toplevel"], directorio)
    comun = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], directorio)
    if not raiz or not comun:
        return None
    worktree = os.path.realpath(raiz)
    tarea = tarea_de(worktree)
    rama = git(["branch", "--show-current"], tarea) if os.path.isdir(tarea) else None
    return {
        "repo": os.path.dirname(os.path.realpath(comun)),
        "tarea": tarea,
        "worktree": worktree,
        "rama": rama or "",
    }


def agregar_linea(archivo, objeto):
    try:
        ruta = os.path.join(directorio_de_datos(), archivo)
        descriptor = os.open(ruta, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(descriptor, (json.dumps(objeto, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(descriptor)
    except OSError as error:
        sys.stderr.write(f"orquesta: no se pudo guardar la métrica ({error})\n")
        return False
    return True


def registrar(evento, datos, identidad_de_tarea):
    linea = {"v": 1, "ts": ahora_iso(), "evento": evento, **(identidad_de_tarea or {}), **datos}
    return agregar_linea(METRICAS, linea)


def leer_lineas(archivo):
    ruta = os.path.join(resolve_data_dir(), archivo)
    try:
        manejador = open(ruta, encoding="utf-8", errors="replace")
    except OSError:
        return
    with manejador:
        for linea in manejador:
            try:
                objeto = json.loads(linea)
            except ValueError:
                continue
            if isinstance(objeto, dict):
                yield objeto
