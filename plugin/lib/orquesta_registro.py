import datetime
import json
import os
import subprocess
import sys

SUFIJO_APARTE = "--codex"
RAZON_DE_BLOQUEO = "orquesta-comparacion"
METRICAS = "metricas.jsonl"
CUOTA = "cuota.jsonl"
DATOS = "datos"
SIN_DATOS = "sin_datos"
DESCONOCIDO = "desconocido"
REVISAR_FORMATOS = "revisa con orquesta-formatos"


def unir_faltas(*listas):
    unidas = []
    for lista in listas:
        for falta in lista:
            if falta not in unidas:
                unidas.append(falta)
    return unidas


def formato_desconocido(falta):
    return {"estado": DESCONOCIDO, "falta": unir_faltas(falta)}


def texto_de_formato_desconocido(falta):
    detalle = f" (falta {', '.join(falta)})" if falta else ""
    return f"formato desconocido{detalle} · {REVISAR_FORMATOS}"


def directorio_de_datos():
    ruta = os.environ.get("ORQUESTA_DATOS") or os.path.expanduser("~/.local/share/orquesta")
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


def leer_config(clave, directorio=None, defecto=None):
    valor = git(["config", "--get", clave], directorio)
    return valor if valor else defecto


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
    ruta = os.path.join(os.environ.get("ORQUESTA_DATOS") or os.path.expanduser("~/.local/share/orquesta"), archivo)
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
