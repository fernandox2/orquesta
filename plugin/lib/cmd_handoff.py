import glob
import os
import shutil
import sys
import tempfile

import cmd_quota as cuota
import orquesta_platform as platform
from cmd_task import INVALID_NAME, NOMBRE_VALIDO, main_checkout, model_args
from orquesta_transcripciones import project_slug

USO = "usage: orquesta handoff <name> [--to <label>] [--dry-run]"


class Fallo(Exception):
    pass


def avisar(texto):
    print(texto, file=sys.stderr)


def leer_argumentos(argumentos):
    opciones = {"nombre": None, "etiqueta": None, "simulacro": False}
    pendientes = list(argumentos)
    while pendientes:
        actual = pendientes.pop(0)
        if actual == "--dry-run":
            opciones["simulacro"] = True
        elif actual == "--to":
            if not pendientes or not pendientes[0] or pendientes[0].startswith("-"):
                raise Fallo(USO)
            opciones["etiqueta"] = pendientes.pop(0)
        elif actual.startswith("-") or opciones["nombre"] is not None:
            raise Fallo(USO)
        else:
            opciones["nombre"] = actual
    if opciones["nombre"] is None:
        raise Fallo(USO)
    return opciones


def ruta_del_worktree(nombre):
    if not NOMBRE_VALIDO.fullmatch(nombre):
        raise Fallo(INVALID_NAME)
    principal = main_checkout()
    if principal is None:
        raise Fallo("run this command inside a Git repository")
    ruta = os.path.join(principal, ".claude", "worktrees", nombre)
    if not os.path.isdir(ruta):
        raise Fallo(f"worktree does not exist: {ruta}")
    return os.path.realpath(ruta)


def carpeta_de_proyecto(cuenta, ruta_del_worktree):
    return os.path.join(cuenta, "projects", project_slug(ruta_del_worktree))


def conversacion_mas_reciente(carpeta):
    candidatas = [
        (os.path.getmtime(archivo), archivo)
        for archivo in glob.glob(os.path.join(glob.escape(carpeta), "*.jsonl"))
        if os.path.isfile(archivo)
    ]
    return max(candidatas) if candidatas else None


def buscar_origen(cuentas, ruta):
    origen = None
    for cuenta in cuentas:
        reciente = conversacion_mas_reciente(carpeta_de_proyecto(cuenta, ruta))
        if reciente and (origen is None or reciente[0] > origen[0]):
            origen = (reciente[0], cuenta, reciente[1])
    if origen is None:
        raise Fallo(f"no account has conversations for {ruta}")
    return origen[1], origen[2]


def elegir_destino(origen):
    try:
        return cuota.pick_account([origen])
    except cuota.NoAccount as error:
        raise Fallo("no other signed-in account for handoff") from error


def archivos_de_la_sesion(carpeta_origen, sesion):
    archivos = [(os.path.join(carpeta_origen, sesion + ".jsonl"), sesion + ".jsonl")]
    carpeta_de_sesion = os.path.join(carpeta_origen, sesion)
    if platform.is_dir_link(carpeta_de_sesion):
        return archivos
    for raiz, carpetas, nombres in os.walk(carpeta_de_sesion):
        carpetas[:] = [
            nombre for nombre in carpetas if not platform.is_dir_link(os.path.join(raiz, nombre))
        ]
        for nombre in nombres:
            absoluta = os.path.join(raiz, nombre)
            if os.path.isfile(absoluta) and not os.path.islink(absoluta):
                archivos.append((absoluta, os.path.relpath(absoluta, carpeta_origen)))
    return archivos


def necesita_copia(origen, destino):
    return not os.path.exists(destino) or os.path.getmtime(destino) < os.path.getmtime(origen)


def copiar_atomico(origen, destino):
    carpeta = os.path.dirname(destino)
    os.makedirs(carpeta, exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(dir=carpeta, prefix=".orquesta-")
    os.close(descriptor)
    try:
        shutil.copyfile(origen, temporal)
        os.chmod(temporal, 0o600)
        os.replace(temporal, destino)
    except Exception:
        if os.path.exists(temporal):
            os.unlink(temporal)
        raise


def copiar_sesion(carpeta_origen, carpeta_destino, sesion, simulacro):
    copiados = 0
    for absoluta, relativa in archivos_de_la_sesion(carpeta_origen, sesion):
        destino = os.path.join(carpeta_destino, relativa)
        if not necesita_copia(absoluta, destino):
            continue
        copiados += 1
        if not simulacro:
            copiar_atomico(absoluta, destino)
    return copiados


def traspasar(opciones):
    ruta = ruta_del_worktree(opciones["nombre"])
    cuentas = cuota.listar_cuentas()
    origen, jsonl = buscar_origen(cuentas, ruta)
    if opciones["etiqueta"]:
        destino = cuota.account_path(opciones["etiqueta"])
        if destino is None:
            raise Fallo(f"no account with label {opciones['etiqueta']}")
    else:
        destino = elegir_destino(origen)
    if platform.same_path(destino, origen):
        raise Fallo(
            f"the most recent conversation is already in {cuota.etiqueta_de(origen)}"
        )
    dry_run = opciones["simulacro"]
    claude = platform.which("claude") if not dry_run else None
    if not dry_run and claude is None:
        raise Fallo("claude not found")
    sesion = os.path.basename(jsonl)[: -len(".jsonl")]
    copiados = copiar_sesion(
        os.path.dirname(jsonl), carpeta_de_proyecto(destino, ruta), sesion, opciones["simulacro"]
    )
    verbo = "would copy" if dry_run else "copied"
    action = "dry run" if dry_run else "handoff"
    avisar(
        f"{action}: {cuota.etiqueta_de(origen)} → {cuota.etiqueta_de(destino)}, "
        f"session {sesion} ({verbo} {copiados} files)"
    )
    busy = platform.processes_using(ruta) if dry_run else platform.in_use(ruta)
    if busy:
        avisar(
            "warning: the worktree is in use. Close the previous session before working in both"
        )
    if dry_run:
        print(f"Would resume session {sesion} in {ruta} with account {cuota.etiqueta_de(destino)}")
        return 0
    print(f"task {opciones['nombre']} in {cuota.etiqueta_de(destino)}")
    return platform.exec_child(
        [claude, "--resume", sesion, *model_args()], cwd=ruta, env=cuota.entorno_de_cuenta(destino)
    )


def main(argv) -> int:
    argumentos = list(argv)
    if argumentos in (["-h"], ["--help"]):
        print(USO)
        return 0
    try:
        return traspasar(leer_argumentos(argumentos))
    except (Fallo, OSError) as fallo:
        avisar(f"orquesta handoff: {fallo}")
        return 2 if str(fallo) == USO else 1
