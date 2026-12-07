import json
import os
import subprocess
import sys

import orquesta_cuenta as cuenta_lib
from orquesta_platform import IS_WINDOWS, native_path, popen_detached, same_path, which
from orquesta_registro import config_value

RAIZ_PLUGIN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
ORIGENES_CON_REGLAS = ("startup", "clear", "compact")
BASE_RULES = ("rules.md", "reglas.md")
CODEX_RULES = ("rules-codex.md", "reglas-codex.md")
MIGRATION_NOTICE = "Orquesta updated this account to 2.0: status line and terminal commands now use 'orquesta <command>'"
USO = "usage: orquesta hook {session-start,guard}"


def leer_entrada():
    try:
        entrada = json.load(sys.stdin)
    except Exception:
        return {}
    return entrada if isinstance(entrada, dict) else {}


def leer_reglas(candidatos):
    for nombre in candidatos:
        try:
            with open(os.path.join(RAIZ_PLUGIN, nombre), encoding="utf-8") as archivo:
                return archivo.read()
        except OSError:
            continue
    return ""


def reglas_de_codex(directorio):
    if config_value("orquesta.mode", directory=directorio) != "mixed":
        return ""
    reglas = leer_reglas(CODEX_RULES)
    return "\n" + reglas if reglas else ""


def imprimir_reglas(directorio, migrated):
    reglas = leer_reglas(BASE_RULES) + reglas_de_codex(directorio)
    if migrated:
        reglas = "\n".join(parte for parte in (reglas.rstrip("\n"), MIGRATION_NOTICE) if parte)
    if reglas:
        salida = {
            "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": reglas}
        }
        print(json.dumps(salida, ensure_ascii=False))


def launch(directorio, *argumentos):
    launcher = "orquesta.cmd" if IS_WINDOWS else "orquesta"
    popen_detached([os.path.join(RAIZ_PLUGIN, "bin", launcher), *argumentos], cwd=directorio)


def lanzar_limpieza(directorio):
    launch(directorio, "clean", "--quiet", "--every", "10")


def lanzar_enlace_de_memoria(directorio):
    cuenta = cuenta_lib.cuenta_actual()
    if os.path.isfile(os.path.join(cuenta_lib.ruta_estable(cuenta), "memoria-central")):
        launch(directorio, "memory", "link", "--quiet")


def migrate_settings(cuenta):
    ruta = os.path.join(cuenta, "settings.json")
    try:
        with open(ruta, encoding="utf-8") as archivo:
            ajustes = json.load(archivo)
    except (OSError, ValueError):
        return False
    if not isinstance(ajustes, dict) or not cuenta_lib.migrate_statusline(ajustes, cuenta):
        return False
    cuenta_lib.escribir_atomico(ruta, json.dumps(ajustes, indent=2, ensure_ascii=False) + "\n")
    return True


def refrescar_copia_estable(cuenta):
    estable = cuenta_lib.ruta_estable(cuenta)
    if not os.path.isdir(estable):
        return False
    legacy = (
        os.path.isfile(os.path.join(estable, "shell", "orquesta.zsh"))
        and not os.path.isfile(os.path.join(estable, "bin", "orquesta"))
    )
    cuenta_lib.sincronizar_copia_estable(RAIZ_PLUGIN, cuenta, True)
    return legacy


def intentar(accion, *argumentos):
    try:
        return accion(*argumentos)
    except Exception:
        return None


def session_start():
    entrada = leer_entrada()
    origen = entrada.get("source")
    if origen not in ORIGENES_CON_REGLAS:
        return 0
    cwd = entrada.get("cwd")
    directorio = native_path(cwd) if isinstance(cwd, str) else None
    directorio = directorio if directorio and os.path.isdir(directorio) else None
    migrated = False
    if origen == "startup":
        intentar(lanzar_limpieza, directorio)
        intentar(lanzar_enlace_de_memoria, directorio)
        cuenta = cuenta_lib.cuenta_actual()
        settings_updated = intentar(migrate_settings, cuenta)
        copy_updated = intentar(refrescar_copia_estable, cuenta)
        if os.path.isdir(cuenta_lib.ruta_estable(cuenta)):
            intentar(cuenta_lib.refrescar_explore_propio, RAIZ_PLUGIN, cuenta)
        migrated = settings_updated or copy_updated
    intentar(imprimir_reglas, directorio, migrated)
    return 0


MENSAJE = (
    "orquesta hook: {ruta} is in the main checkout of {principal}, which other "
    "sessions share. Create or enter the task worktree (EnterWorktree) and retry "
    "the edit there. To work directly in this repo, run git config orquesta.direct true"
)


def git(directorio, *argumentos):
    return subprocess.run(
        [which("git"), "-C", directorio, *argumentos],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )


def ruta_del_archivo(entrada):
    herramienta = entrada.get("tool_input") or {}
    ruta = herramienta.get("file_path") or herramienta.get("notebook_path")
    if not ruta:
        return None
    ruta = native_path(ruta)
    if not os.path.isabs(ruta):
        cwd = entrada.get("cwd")
        ruta = os.path.join(native_path(cwd) if cwd else os.getcwd(), ruta)
    return os.path.realpath(ruta)


def directorio_existente_mas_cercano(ruta):
    actual = ruta
    while not os.path.isdir(actual):
        padre = os.path.dirname(actual)
        if padre == actual:
            return None
        actual = padre
    return actual


def raiz_del_repo(directorio):
    resultado = git(directorio, "rev-parse", "--show-toplevel")
    if resultado.returncode != 0:
        return None
    return os.path.realpath(resultado.stdout.strip())


def es_worktree_enlazado(raiz):
    directorio_git = git(raiz, "rev-parse", "--absolute-git-dir")
    directorio_comun = git(raiz, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return not same_path(native_path(directorio_git.stdout.strip()), native_path(directorio_comun.stdout.strip()))


def trabaja_directo(raiz):
    return config_value("orquesta.direct", directory=raiz) == "true"


def tiene_origin(raiz):
    return git(raiz, "remote", "get-url", "origin").returncode == 0


def esta_ignorado(raiz, ruta):
    relativa = os.path.relpath(ruta, raiz)
    if IS_WINDOWS:
        relativa = relativa.replace("\\", "/")
    return git(raiz, "check-ignore", "-q", "--", relativa).returncode != 1


def debe_bloquear(entrada):
    ruta = ruta_del_archivo(entrada)
    if ruta is None:
        return None
    directorio = directorio_existente_mas_cercano(ruta)
    if directorio is None:
        return None
    raiz = raiz_del_repo(directorio)
    if raiz is None or es_worktree_enlazado(raiz):
        return None
    if trabaja_directo(raiz) or not tiene_origin(raiz) or esta_ignorado(raiz, ruta):
        return None
    return MENSAJE.format(ruta=ruta, principal=raiz)


def guard():
    try:
        mensaje = debe_bloquear(json.load(sys.stdin))
    except Exception:
        return 0
    if mensaje is None:
        return 0
    print(mensaje, file=sys.stderr)
    return 2


def main(argv):
    if argv in (["--help"], ["-h"]):
        print(USO)
        return 0
    if argv in (["session-start", "--help"], ["session-start", "-h"], ["guard", "--help"], ["guard", "-h"]):
        print(f"usage: orquesta hook {argv[0]}")
        return 0
    if argv == ["session-start"]:
        return session_start()
    if argv == ["guard"]:
        return guard()
    print(f"orquesta hook: expected session-start or guard\n{USO}", file=sys.stderr)
    return 64
