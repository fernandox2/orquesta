import copy
import os
import re
import shutil
import subprocess
import sys

import orquesta_cuenta as cuenta_lib
from orquesta_platform import IS_WINDOWS, is_dir_link, native_path, same_path, user_path_add, user_path_remove, which
from orquesta_registro import config_key_in_use, config_value, env_value

RAIZ_PLUGIN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CHANGES = (
    ("--statusline", "install the stable copy and set the Orquesta status line, replacing a custom one"),
    ("--explore", "install the stable copy and the Orquesta Explore agent, keeping a custom one"),
    ("--subagent-model", "set CLAUDE_CODE_SUBAGENT_MODEL=sonnet unless it is already defined"),
    ("--terminal", "install the stable copy and add orquesta to the terminal "
                   "(shell startup file; user PATH on Windows)"),
    ("--all", "apply the four changes above, keeping a custom status line or Explore"),
    ("--auto-cleanup", "set global git config orquesta.cleanup true"),
)
SELECTIONS = tuple(option for option, _ in CHANGES)
OPCIONES = SELECTIONS + ("--dry-run", "--no-explore", "--remove")
USO = (
    "usage: orquesta configure [--statusline] [--explore] [--subagent-model] [--terminal] [--all]\n"
    "                          [--auto-cleanup] [--compact-window N|off] [--no-explore] [--dry-run] [--remove]"
)
COMPACT_WINDOW_OPTION = "--compact-window"
COMPACT_WINDOW_EFFECT = "set autoCompactWindow to N tokens (at least 100000), or remove it with off"
COMPACT_WINDOW_MINIMUM = 100000
COMPACT_WINDOW_SETTING = "autoCompactWindow"
COMPACT_WINDOW_STATE = "compact_window"
NO_EXPLORE_NOTICE = "--no-explore is deprecated; Explore is only installed with --explore or --all"
SUBAGENT_MODEL = "CLAUDE_CODE_SUBAGENT_MODEL"
SUBAGENT_MODEL_VALUE = "sonnet"
SUBAGENT_MODEL_STATE = "subagent_model"
PATRON_CARGA_DEL_SHELL = re.compile(
    r"""(?:^|&&\s*)(?:source|\.)\s+(?:"([^"]+)"|'([^']+)'|([^\s;]+))(?:\s+#.*)?\s*$"""
)


class Contexto:
    def __init__(self, cuenta, shell_rc, opciones, compact_window):
        self.compact_window = compact_window
        self.cuenta = cuenta
        self.shell_rc = shell_rc
        self.aplicar = "--dry-run" not in opciones
        self.opciones = opciones
        self.acciones = []
        self.avisos = []

    def selected(self, option):
        return option in self.opciones or "--all" in self.opciones

    def registrar(self, texto):
        self.acciones.append(texto)

    def avisar(self, texto):
        self.avisos.append(texto)


def linea_de_shell_rc(cuenta):
    ruta = shell_script(cuenta, "orquesta.sh")
    return f'[ -f "{ruta}" ] && . "{ruta}"'


def shell_script(cuenta, nombre):
    return os.path.join(cuenta_lib.ruta_estable(cuenta), "shell", nombre)


def leer_texto(ruta):
    with open(ruta, encoding="utf-8") as archivo:
        return archivo.read()


def agregar_linea(ruta, linea):
    if not os.path.exists(ruta):
        cuenta_lib.escribir_atomico(ruta, linea + "\n")
        return
    texto = leer_texto(ruta)
    separador = "" if texto.endswith("\n") or not texto else "\n"
    cuenta_lib.escribir_atomico(ruta, f"{texto}{separador}\n{linea}\n")


def quitar_lineas(ruta, predicado):
    if not os.path.exists(ruta):
        return False
    renglones = leer_texto(ruta).split("\n")
    posiciones = [i for i, renglon in enumerate(renglones) if predicado(renglon)]
    if not posiciones:
        return False
    for posicion in reversed(posiciones):
        del renglones[posicion]
        if posicion > 0 and renglones[posicion - 1] == "" and posicion == len(renglones) - 1:
            del renglones[posicion - 1]
    cuenta_lib.escribir_atomico(ruta, "\n".join(renglones))
    return True


def ruta_cargada_por(renglon):
    if renglon.lstrip().startswith("#"):
        return None
    coincidencia = PATRON_CARGA_DEL_SHELL.search(renglon.strip())
    if not coincidencia:
        return None
    ruta = next(grupo for grupo in coincidencia.groups() if grupo is not None)
    if os.path.basename(ruta) not in ("orquesta.sh", "orquesta.zsh"):
        return None
    return os.path.expanduser(os.path.expandvars(ruta))


def loads_this_account(renglon, cuenta):
    ruta = ruta_cargada_por(renglon)
    return ruta is not None and same_path(ruta, shell_script(cuenta, os.path.basename(ruta)))


def es_carga_obsoleta(renglon):
    ruta = ruta_cargada_por(renglon)
    return (
        ruta is not None
        and ruta.endswith("/orquesta/shell/orquesta.zsh")
        and not os.path.exists(ruta)
    )


def configure_user_path(ctx, remove=False):
    carpeta = os.path.join(cuenta_lib.ruta_estable(ctx.cuenta), "bin")
    change = user_path_remove if remove else user_path_add
    if change(carpeta, dry_run=not ctx.aplicar):
        if remove:
            ctx.registrar(f"User PATH: remove {carpeta}")
        else:
            ctx.registrar(f"User PATH: add {carpeta}")
            if ctx.aplicar:
                ctx.avisar("New terminals can run orquesta")


def configurar_shell_rc(ctx):
    if IS_WINDOWS:
        configure_user_path(ctx)
        return
    nuestra = linea_de_shell_rc(ctx.cuenta)
    renglones = leer_texto(ctx.shell_rc).split("\n") if os.path.exists(ctx.shell_rc) else []
    if any(loads_this_account(renglon, ctx.cuenta) for renglon in renglones):
        return
    obsoletas = [i for i, renglon in enumerate(renglones) if es_carga_obsoleta(renglon)]
    if obsoletas:
        ctx.registrar(f"{ctx.shell_rc}: replace line sourcing a missing orquesta.zsh")
        if ctx.aplicar:
            renglones[obsoletas[0]] = nuestra
            for posicion in reversed(obsoletas[1:]):
                del renglones[posicion]
            cuenta_lib.escribir_atomico(ctx.shell_rc, "\n".join(renglones))
        return
    if any(ruta_cargada_por(renglon) is not None for renglon in renglones):
        return
    ctx.registrar(f"{ctx.shell_rc}: add line sourcing orquesta.sh")
    if ctx.aplicar:
        agregar_linea(ctx.shell_rc, nuestra)


def configurar_copia_estable(ctx):
    existia = os.path.isdir(cuenta_lib.ruta_estable(ctx.cuenta))
    cambiados = cuenta_lib.sincronizar_copia_estable(RAIZ_PLUGIN, ctx.cuenta, ctx.aplicar)
    if not cambiados:
        return
    verbo = "updated" if existia else "created"
    ctx.registrar(f"Stable copy {verbo} at {cuenta_lib.ruta_estable(ctx.cuenta)}")
    if ctx.aplicar and not os.path.exists(os.path.join(cuenta_lib.ruta_estable(ctx.cuenta), "estado.json")):
        cuenta_lib.guardar_estado(ctx.cuenta, {})


def apunta_a_orquesta(enlace):
    return "orquesta" in os.path.normcase(os.path.realpath(enlace)).split(os.sep)


def explore_es_nuestro(cuenta):
    destino = cuenta_lib.ruta_explore(cuenta)
    if os.path.islink(destino):
        return apunta_a_orquesta(destino)
    if cuenta_lib.explore_es_copia_sin_tocar(cuenta):
        return True
    origen = os.path.join(RAIZ_PLUGIN, cuenta_lib.EXPLORE_RELATIVO)
    return os.path.isfile(destino) and cuenta_lib.sha256_de(destino) == cuenta_lib.sha256_de(origen)


def configurar_explore(ctx):
    destino = cuenta_lib.ruta_explore(ctx.cuenta)
    origen = os.path.join(RAIZ_PLUGIN, cuenta_lib.EXPLORE_RELATIVO)
    if not os.path.lexists(destino):
        ctx.registrar(f"Explore copied to {destino}")
    elif not explore_es_nuestro(ctx.cuenta):
        ctx.avisar(f"{destino} already has a custom Explore, which was kept")
        return
    elif os.path.islink(destino):
        ctx.registrar(f"Explore: replaced legacy link with a copy at {destino}")
        if ctx.aplicar:
            os.unlink(destino)
    elif cuenta_lib.sha256_de(destino) == cuenta_lib.sha256_de(origen):
        estado = cuenta_lib.leer_estado(ctx.cuenta)
        if estado.get(cuenta_lib.CLAVE_SHA_EXPLORE) != cuenta_lib.sha256_de(origen) and ctx.aplicar:
            estado[cuenta_lib.CLAVE_SHA_EXPLORE] = cuenta_lib.sha256_de(origen)
            cuenta_lib.guardar_estado(ctx.cuenta, estado)
        return
    else:
        ctx.registrar(f"Explore updated at {destino}")
    if ctx.aplicar:
        cuenta_lib.instalar_explore(RAIZ_PLUGIN, ctx.cuenta)


def cargar_ajustes(ruta, ctx):
    if not os.path.exists(ruta):
        return {}
    try:
        ajustes = cuenta_lib.leer_ajustes(ruta)
    except ValueError:
        ctx.avisar(f"{ruta} contains invalid JSON")
        return None
    if not isinstance(ajustes, dict):
        ctx.avisar(f"{ruta} does not contain a JSON object")
        return None
    return ajustes


def comando_de(existente):
    return str(existente.get("command", "")) if isinstance(existente, dict) else ""


def mezclar_barra(ajustes, ctx, hechos):
    if ctx.aplicar and not cuenta_lib.stable_launcher_installed(ctx.cuenta):
        return False
    if cuenta_lib.migrate_statusline(ajustes, ctx.cuenta):
        hechos.append("settings.json: migrated Orquesta status line")
        return True
    existente = ajustes.get("statusLine")
    comando = comando_de(existente)
    actual = cuenta_lib.comando_de_barra(ctx.cuenta)
    if comando == actual:
        return False
    ours = existente is None or legacy_statusline_before_1x(comando)
    if ours or "--statusline" in ctx.opciones:
        ajustes["statusLine"] = {"type": "command", "command": actual}
        replaced = "" if ours else ", replacing the custom one"
        hechos.append(f"settings.json: Orquesta status line{replaced}")
    elif "orquesta-barra" not in comando:
        ctx.avisar("settings.json already has a custom status line (use --statusline to replace it)")
    return False


def legacy_statusline_before_1x(comando):
    return comando.strip('"').endswith("/orquesta/bin/barra-estado")


def quitar_barra(ajustes, ctx, hechos):
    existente = ajustes.get("statusLine")
    comando = comando_de(existente)
    if (
        comando == cuenta_lib.comando_de_barra(ctx.cuenta)
        or cuenta_lib.legacy_statusline(comando, ctx.cuenta)
        or legacy_statusline_before_1x(comando)
    ):
        del ajustes["statusLine"]
        hechos.append("settings.json: Orquesta status line removed")
    elif comando:
        stable = os.path.normcase(cuenta_lib.ruta_estable(ctx.cuenta)).replace("\\", "/")
        normalized = os.path.normcase(comando).replace("\\", "/")
        if "orquesta-barra" in normalized or stable + "/" in normalized:
            ctx.avisar("The custom status line command will stop working after the stable copy is removed")


def merge_subagent_model(ajustes, ctx, hechos):
    env = ajustes.get("env", {})
    if not isinstance(env, dict):
        raise TypeError("env is not an object")
    if SUBAGENT_MODEL in env or SUBAGENT_MODEL in os.environ:
        return
    ajustes["env"] = {**env, SUBAGENT_MODEL: SUBAGENT_MODEL_VALUE}
    hechos.append(f"settings.json: subagents without a model use Sonnet ({SUBAGENT_MODEL})")
    if ctx.aplicar:
        estado = cuenta_lib.leer_estado(ctx.cuenta)
        estado[SUBAGENT_MODEL_STATE] = SUBAGENT_MODEL_VALUE
        cuenta_lib.guardar_estado(ctx.cuenta, estado)


def remove_subagent_model(ajustes, ctx, hechos):
    env = ajustes.get("env")
    owned = cuenta_lib.leer_estado(ctx.cuenta).get(SUBAGENT_MODEL_STATE)
    if not isinstance(env, dict) or owned is None or env.get(SUBAGENT_MODEL) != owned:
        return
    del env[SUBAGENT_MODEL]
    if not env:
        del ajustes["env"]
    hechos.append(f"settings.json: {SUBAGENT_MODEL} removed")


def apply_compact_window(ajustes, ctx, hechos):
    window = ctx.compact_window
    models = ajustes.get("modelSettings")
    own = sorted(f"{model} ({entry[COMPACT_WINDOW_SETTING]})" for model, entry in models.items()
                 if isinstance(entry, dict) and entry.get(COMPACT_WINDOW_SETTING) not in (None, window)
                 ) if isinstance(models, dict) and window != "off" else []
    if own:
        ctx.avisar(f"These models keep their own {COMPACT_WINDOW_SETTING} in modelSettings, which takes precedence: "
                   f"{', '.join(own)}. Run /autocompact {window} with each model to apply {window} to it")
    if window == "off":
        if COMPACT_WINDOW_SETTING not in ajustes:
            return
        del ajustes[COMPACT_WINDOW_SETTING]
        hechos.append(f"settings.json: {COMPACT_WINDOW_SETTING} removed")
    elif ajustes.get(COMPACT_WINDOW_SETTING) == window:
        return
    else:
        ajustes[COMPACT_WINDOW_SETTING] = window
        hechos.append(f"settings.json: {COMPACT_WINDOW_SETTING} set to {window}")
    if ctx.aplicar:
        estado = cuenta_lib.leer_estado(ctx.cuenta)
        if window == "off":
            estado.pop(COMPACT_WINDOW_STATE, None)
        else:
            estado[COMPACT_WINDOW_STATE] = window
        cuenta_lib.guardar_estado(ctx.cuenta, estado)


def remove_compact_window(ajustes, ctx, hechos):
    owned = cuenta_lib.leer_estado(ctx.cuenta).get(COMPACT_WINDOW_STATE)
    if owned is None or ajustes.get(COMPACT_WINDOW_SETTING) != owned:
        return
    del ajustes[COMPACT_WINDOW_SETTING]
    hechos.append(f"settings.json: {COMPACT_WINDOW_SETTING} removed")


def procesar_ajustes(ctx, *transformaciones):
    ruta = os.path.join(ctx.cuenta, "settings.json")
    ajustes = cargar_ajustes(ruta, ctx)
    if ajustes is None:
        return
    original = copy.deepcopy(ajustes)
    hechos = []
    try:
        for transformar in transformaciones:
            transformar(ajustes, ctx, hechos)
    except (TypeError, AttributeError):
        ctx.avisar(f"{ruta} has an unexpected structure")
        return
    if ajustes == original:
        return
    for hecho in hechos:
        ctx.registrar(hecho)
    if ctx.aplicar:
        cuenta_lib.guardar_ajustes(ruta, ajustes)


def configurar_ajustes(ctx):
    changes = (("--statusline", mezclar_barra), ("--subagent-model", merge_subagent_model))
    transforms = [transform for option, transform in changes if ctx.selected(option)]
    if ctx.compact_window is not None:
        transforms.append(apply_compact_window)
    if transforms:
        procesar_ajustes(ctx, *transforms)


def limpieza_global_activada():
    return config_value("orquesta.cleanup", args=("--global", "--type=bool")) == "true"


def configurar_limpieza_automatica(ctx):
    if "--auto-cleanup" not in ctx.opciones or limpieza_global_activada():
        return
    ctx.registrar("git: set global orquesta.cleanup true")
    if ctx.aplicar:
        git = which("git")
        if not git:
            raise OSError("git not found")
        subprocess.run([git, "config", "--global", "orquesta.cleanup", "true"], check=True)


def quitar_explore(ctx):
    destino = cuenta_lib.ruta_explore(ctx.cuenta)
    if not os.path.lexists(destino) or not explore_es_nuestro(ctx.cuenta):
        return
    ctx.registrar(f"Explore removed from {destino}")
    if ctx.aplicar:
        os.unlink(destino)


def quitar_linea_de_shell_rc(ctx):
    if IS_WINDOWS:
        configure_user_path(ctx, remove=True)
        return
    if not os.path.isfile(ctx.shell_rc):
        return

    def nuestra(renglon):
        return loads_this_account(renglon, ctx.cuenta)

    if not any(nuestra(renglon) for renglon in leer_texto(ctx.shell_rc).split("\n")):
        return
    ctx.registrar(f"{ctx.shell_rc}: remove Orquesta source lines")
    if ctx.aplicar:
        quitar_lineas(ctx.shell_rc, nuestra)


def quitar_copia_estable(ctx):
    carpeta = cuenta_lib.ruta_estable(ctx.cuenta)
    if not os.path.isdir(carpeta) or is_dir_link(carpeta):
        return
    ctx.registrar(f"Stable copy removed from {carpeta}")
    if ctx.aplicar:
        shutil.rmtree(carpeta)


def quitar_todo(ctx):
    quitar_explore(ctx)
    procesar_ajustes(ctx, quitar_barra, remove_subagent_model, remove_compact_window)
    quitar_linea_de_shell_rc(ctx)
    quitar_copia_estable(ctx)
    cleanup_key = config_key_in_use("orquesta.cleanup", args=("--global",))
    ctx.avisar(f"Disable automatic cleanup with git config --global --unset {cleanup_key}")


def keep_account_level(ctx):
    # Without this marker, the stable copy installed here would make a new account look like a legacy one.
    if ctx.aplicar and not os.path.isdir(cuenta_lib.ruta_estable(ctx.cuenta)):
        os.makedirs(ctx.cuenta, exist_ok=True)
        cuenta_lib.record_account_level(ctx.cuenta)


def configurar_todo(ctx):
    explore = "--explore" in ctx.opciones or ("--all" in ctx.opciones and "--no-explore" not in ctx.opciones)
    stable = explore or ctx.selected("--statusline") or ctx.selected("--terminal")
    if stable or ctx.selected("--subagent-model") or ctx.compact_window is not None:
        keep_account_level(ctx)
    if stable:
        configurar_copia_estable(ctx)
    configurar_ajustes(ctx)
    if explore:
        configurar_explore(ctx)
    if ctx.selected("--terminal"):
        configurar_shell_rc(ctx)
    configurar_limpieza_automatica(ctx)


def print_changes():
    print("No changes selected")
    for option, effect in CHANGES:
        print(f"{option}: {effect}")
    print(f"{COMPACT_WINDOW_OPTION} N|off: {COMPACT_WINDOW_EFFECT}")


def split_compact_window(argumentos):
    if COMPACT_WINDOW_OPTION not in argumentos:
        return argumentos, None
    position = argumentos.index(COMPACT_WINDOW_OPTION)
    value = "".join(argumentos[position + 1:position + 2])
    rest = argumentos[:position] + argumentos[position + 2:]
    if value == "off":
        return rest, value
    if re.fullmatch("[0-9]+", value) and int(value) >= COMPACT_WINDOW_MINIMUM:
        return rest, int(value)
    raise ValueError(f"{COMPACT_WINDOW_OPTION} needs off or an integer of at least {COMPACT_WINDOW_MINIMUM}")


def shell_rc():
    if IS_WINDOWS:
        return None
    override = env_value("ORQUESTA_SHELL_RC")
    if override:
        return native_path(os.path.expanduser(override))
    shell = os.path.basename(os.environ.get("SHELL", "zsh"))
    if shell == "bash":
        return os.path.expanduser("~/.bash_profile" if sys.platform == "darwin" else "~/.bashrc")
    return os.path.expanduser("~/.zshrc")


def print_language(cuenta):
    ruta = os.path.join(cuenta, "settings.json")
    try:
        ajustes = cuenta_lib.leer_ajustes(ruta)
    except (OSError, ValueError):
        ajustes = {}
    language = ajustes.get("language") if isinstance(ajustes, dict) else None
    print(f"Claude Code language: {language or 'not set'}")
    if not language:
        print('Set it with /config or add "language": "spanish" to settings.json')


def main(argumentos):
    if argumentos in (["--help"], ["-h"]):
        print(USO)
        return 0
    try:
        argumentos, compact_window = split_compact_window(argumentos)
    except ValueError as error:
        print(f"orquesta configure: {error}\n{USO}", file=sys.stderr)
        return 2
    if any(opcion not in OPCIONES for opcion in argumentos):
        print(f"orquesta configure: unknown option\n{USO}", file=sys.stderr)
        return 2
    if "--remove" in argumentos and (compact_window is not None or set(argumentos) - {"--remove", "--dry-run"}):
        print(f"orquesta configure: --remove only accepts --dry-run\n{USO}", file=sys.stderr)
        return 2
    ctx = Contexto(cuenta_lib.cuenta_actual(), shell_rc(), tuple(argumentos), compact_window)
    if not ctx.aplicar:
        print("Dry run")
    if "--no-explore" in argumentos:
        ctx.avisar(NO_EXPLORE_NOTICE)
    selected = set(argumentos) & set(SELECTIONS + ("--remove",))
    if compact_window is not None:
        selected.add(COMPACT_WINDOW_OPTION)
    try:
        if not selected:
            print_changes()
        elif "--remove" in argumentos:
            quitar_todo(ctx)
        else:
            configurar_todo(ctx)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"orquesta configure: {error}", file=sys.stderr)
        return 1
    prefijo = "Would apply: " if not ctx.aplicar else ""
    for accion in ctx.acciones:
        print(f"{prefijo}{accion}")
    if selected and not ctx.acciones:
        print("No changes")
    for aviso in ctx.avisos:
        print(f"Notice: {aviso}")
    print_language(ctx.cuenta)
    return 0
