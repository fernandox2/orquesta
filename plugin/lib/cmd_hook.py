import json
import os
import subprocess
import sys

import orquesta_cuenta as cuenta_lib
from orquesta_platform import IS_WINDOWS, native_path, popen_detached, same_path, which
from orquesta_registro import config_value

RAIZ_PLUGIN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
ORIGENES_CON_REGLAS = ("startup", "clear", "compact")
BASE_RULES = "rules.md"
MIGRATION_NOTICE = "Orquesta updated this account to 2.0: status line and terminal commands now use 'orquesta <command>'"
PROVIDER_NOTICE = "Orquesta 3 uses Claude models in this plugin. Install Orquesta for Codex for Codex work."
LEVEL_NOTICES = {
    "legacy": (
        "Orquesta 3.1 makes routing and the worktree guard optional. This account was set up earlier, "
        "so it keeps both. To change that, run git config --global orquesta.route false, or "
        "git config --global orquesta.isolate auto (recommended), ask or off."
    ),
    "default": (
        "Orquesta is measuring usage only. To route work between models, run "
        "git config --global orquesta.route true. To use a worktree only when a task needs one, run "
        "git config --global orquesta.isolate auto (or block to always require one, or ask). "
        "/orquesta:configure sets up the status line and terminal commands."
    ),
}
USO = "usage: orquesta hook {session-start,guard}"


def leer_entrada():
    try:
        entrada = json.load(sys.stdin)
    except Exception:
        return {}
    return entrada if isinstance(entrada, dict) else {}


def leer_reglas(nombre):
    try:
        with open(os.path.join(RAIZ_PLUGIN, nombre), encoding="utf-8") as archivo:
            return archivo.read()
    except OSError:
        return ""


def announce_provider_migration(cuenta, directory):
    marker = os.path.join(cuenta, "orquesta-provider-migration")
    if os.path.exists(marker):
        return False
    values = (config_value(key, directory, "").lower() for key in ("orquesta.mode", "orquesta.modo"))
    if not any(value in ("mixto", "mixed") for value in values):
        return False
    try:
        with open(marker, "x", encoding="utf-8") as stream:
            stream.write("3\n")
    except FileExistsError:
        return False
    return True


def imprimir_reglas(route, migrated, provider_migration, level_notice):
    parts = [leer_reglas(BASE_RULES).rstrip("\n")] if route else []
    if migrated:
        parts.append(MIGRATION_NOTICE)
    if provider_migration:
        parts.append(PROVIDER_NOTICE)
    reglas = "\n".join(part for part in parts if part)
    salida = {}
    if level_notice:
        salida["systemMessage"] = level_notice
    if reglas:
        salida["hookSpecificOutput"] = {"hookEventName": "SessionStart", "additionalContext": reglas}
    if salida:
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
    if not cuenta_lib.stable_launcher_installed(cuenta):
        return False
    ruta = os.path.join(cuenta, "settings.json")
    try:
        ajustes = cuenta_lib.leer_ajustes(ruta)
    except (OSError, ValueError):
        return False
    if not isinstance(ajustes, dict) or not cuenta_lib.migrate_statusline(ajustes, cuenta):
        return False
    cuenta_lib.guardar_ajustes(ruta, ajustes)
    return True


def refrescar_copia_estable(cuenta):
    estable = cuenta_lib.ruta_estable(cuenta)
    if not any(os.path.isdir(os.path.join(estable, carpeta)) for carpeta in ("bin", "lib")):
        return False
    cuenta_lib.sincronizar_copia_estable(RAIZ_PLUGIN, cuenta, True)
    return True


def intentar(accion, *argumentos):
    try:
        return accion(*argumentos)
    except Exception:
        return None


def session_start():
    if os.environ.get("ORQUESTA_MANAGED") == "1":
        return 0
    entrada = leer_entrada()
    origen = entrada.get("source")
    if origen not in ORIGENES_CON_REGLAS:
        return 0
    cwd = entrada.get("cwd")
    directorio = native_path(cwd) if isinstance(cwd, str) else None
    directorio = directorio if directorio and os.path.isdir(directorio) else None
    migrated = False
    provider_migration = False
    new_level = None
    cuenta = cuenta_lib.cuenta_actual()
    if origen == "startup":
        intentar(lanzar_limpieza, directorio)
        intentar(lanzar_enlace_de_memoria, directorio)
        provider_migration = intentar(announce_provider_migration, cuenta, directorio)
        refreshed = intentar(refrescar_copia_estable, cuenta)
        if refreshed:
            migrated = intentar(migrate_settings, cuenta)
        if os.path.isdir(cuenta_lib.ruta_estable(cuenta)):
            intentar(cuenta_lib.refrescar_explore_propio, RAIZ_PLUGIN, cuenta)
        # A failed 1.x upgrade has no launcher yet and would be recorded as a new account for good.
        if refreshed is not None or cuenta_lib.stable_launcher_installed(cuenta):
            new_level = intentar(cuenta_lib.record_account_level, cuenta)
    route = intentar(cuenta_lib.route_enabled, directorio, cuenta)
    notice = None if new_level == "default" and route else LEVEL_NOTICES.get(new_level)
    intentar(imprimir_reglas, route, migrated, provider_migration, notice)
    return 0


MENSAJE = (
    "orquesta hook: {ruta} is in the main checkout of {principal}, which other "
    "sessions share.{motivo} Create or enter the task worktree (EnterWorktree) and retry "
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
    if not tiene_origin(raiz) or esta_ignorado(raiz, ruta):
        return None
    level = cuenta_lib.isolation_level(raiz, cuenta_lib.cuenta_actual())
    if level == "off":
        return None
    session = entrada.get("session_id")
    session = session if isinstance(session, str) else None
    decision = cuenta_lib.isolation_decision(level, raiz, session, claim=True)
    if decision["decision"] == "in-place":
        return None
    motivo = f" Reason: {decision['reason']}." if decision["reason"] else ""
    return level, MENSAJE.format(ruta=ruta, principal=raiz, motivo=motivo)


def guard():
    try:
        verdict = debe_bloquear(json.load(sys.stdin))
    except Exception:
        return 0
    if verdict is None:
        return 0
    level, mensaje = verdict
    if level == "ask":
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": mensaje,
        }}))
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
