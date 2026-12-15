import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

import orquesta_platform as platform
import orquesta_policy as policy
import orquesta_registro as registro

LEVELS_MARKER = "orquesta-levels"
ACCOUNT_LEVELS = ("default", "legacy")
ISOLATION_LEVELS = ("auto", "block", "ask", "off")
STABLE_LAUNCHERS = ("orquesta", "orquesta.cmd", "orquesta-barra")
EXPLORE_RELATIVO = "extras/Explore.md"
CLAVE_SHA_EXPLORE = "explore_sha256"
LIMITE_CINCO_HORAS = 85
LIMITE_SIETE_DIAS = 80
CINCO_HORAS = "five_hour"
SIETE_DIAS = "seven_day"
VENTANAS_DE_CLAUDE = (CINCO_HORAS, SIETE_DIAS)
CLAVE_DE_USO = "used_percentage"
CLAVE_DE_REINICIO = "resets_at"


def cuenta_actual():
    definida = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    return os.path.abspath(platform.native_path(os.path.expanduser(definida)))


def etiqueta_de(ruta):
    nombre = os.path.basename(os.path.normpath(platform.native_path(ruta)))
    normalizado = os.path.normcase(nombre)
    if normalizado == ".claude":
        return "default"
    prefijo = ".claude-"
    return nombre[len(prefijo):] if normalizado.startswith(prefijo) else nombre


def leer_cuota(ruta):
    try:
        with open(os.path.join(ruta, "orquesta-cuota.json"), encoding="utf-8") as archivo:
            contenido = json.load(archivo)
    except Exception:
        return None
    return contenido if isinstance(contenido, dict) else None


def es_numero(valor):
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def ruta_de(raiz, *partes):
    return ".".join(parte for parte in (raiz, *partes) if parte)


def ventanas_de_claude(limites, raiz=""):
    if limites is None:
        return {"estado": registro.SIN_DATOS, "ventanas": {}, "desconocidas": [], "falta": [], "marca": {}}
    ventanas = {}
    desconocidas = []
    falta = []
    if not isinstance(limites, dict):
        falta.append(ruta_de(raiz))
    else:
        presentes = [nombre for nombre in VENTANAS_DE_CLAUDE if nombre in limites]
        for nombre in presentes:
            ventana = limites[nombre]
            if ventana is None:
                continue
            if isinstance(ventana, dict) and es_numero(ventana.get(CLAVE_DE_USO)):
                ventanas[nombre] = ventana
            else:
                desconocidas.append(nombre)
                falta.append(ruta_de(raiz, nombre, CLAVE_DE_USO))
        if not presentes:
            falta = [ruta_de(raiz, nombre) for nombre in VENTANAS_DE_CLAUDE]
    if falta:
        estado = registro.DESCONOCIDO
    else:
        estado = registro.DATOS if ventanas else registro.SIN_DATOS
    return {
        "estado": estado,
        "ventanas": ventanas,
        "desconocidas": desconocidas,
        "falta": falta,
        "marca": {"formato": registro.DESCONOCIDO, "falta": falta} if falta else {},
    }


def formato_de_cuota(cuota):
    if cuota is None:
        return {"estado": registro.SIN_DATOS, "falta": []}
    lectura = ventanas_de_claude(cuota)
    if cuota.get("formato") == registro.DESCONOCIDO:
        marcada = cuota.get("falta")
        marcada = [falta for falta in marcada if isinstance(falta, str)] if isinstance(marcada, list) else []
        return registro.formato_desconocido(marcada or lectura["falta"])
    if lectura["falta"]:
        return registro.formato_desconocido(lectura["falta"])
    return {"estado": lectura["estado"], "falta": []}


def uso_efectivo(ventana, ahora):
    if not isinstance(ventana, dict):
        return 0
    reinicio = ventana.get(CLAVE_DE_REINICIO)
    if es_numero(reinicio) and reinicio <= ahora:
        return 0
    porcentaje = ventana.get(CLAVE_DE_USO)
    return porcentaje if es_numero(porcentaje) else None


def al_limite(uso, limite):
    return uso is not None and uso >= limite


def claude_al_limite(ahora):
    cuota = leer_cuota(cuenta_actual())
    if cuota is None:
        return False
    return al_limite(uso_efectivo(cuota.get(CINCO_HORAS), ahora), LIMITE_CINCO_HORAS) or al_limite(
        uso_efectivo(cuota.get(SIETE_DIAS), ahora), LIMITE_SIETE_DIAS
    )


def ruta_estable(cuenta):
    return os.path.join(cuenta, "orquesta")


def comando_de_barra(cuenta):
    launcher = os.path.join(ruta_estable(cuenta), "bin", "orquesta")
    if platform.IS_WINDOWS:
        launcher = launcher.replace("\\", "/")
    return f'"{launcher}" statusline'


def legacy_statusline(command, cuenta):
    launcher = os.path.join(ruta_estable(cuenta), "bin", "orquesta-barra")
    paths = (launcher, launcher.replace("\\", "/")) if platform.IS_WINDOWS else (launcher,)
    return any(command in (path, f'"{path}"') for path in paths)


def migrate_statusline(ajustes, cuenta):
    statusline = ajustes.get("statusLine")
    if not isinstance(statusline, dict) or not legacy_statusline(statusline.get("command"), cuenta):
        return False
    statusline["command"] = comando_de_barra(cuenta)
    return True


def ruta_explore(cuenta):
    return os.path.join(cuenta, "agents", "Explore.md")


def leer_bytes(ruta):
    with open(ruta, "rb") as archivo:
        return archivo.read()


def sha256_de(ruta):
    return hashlib.sha256(leer_bytes(ruta)).hexdigest()


def escribir_atomico(ruta, contenido, modo=None, staging=None):
    if isinstance(contenido, str):
        contenido = contenido.encode("utf-8")
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(dir=staging or os.path.dirname(ruta), prefix=".orquesta-")
    try:
        with os.fdopen(descriptor, "wb") as archivo:
            archivo.write(contenido)
        if modo is not None:
            os.chmod(temporal, modo)
        elif os.path.exists(ruta):
            shutil.copymode(ruta, temporal)
        else:
            os.chmod(temporal, 0o644)
        os.replace(temporal, ruta)
    except Exception:
        if os.path.exists(temporal):
            os.unlink(temporal)
        raise


def leer_ajustes(ruta):
    with open(ruta, encoding="utf-8-sig") as archivo:
        return json.load(archivo)


def guardar_ajustes(ruta, ajustes):
    respaldo = ruta + ".orquesta.bak"
    if os.path.exists(ruta) and not os.path.lexists(respaldo):
        shutil.copy2(ruta, respaldo)
    escribir_atomico(os.path.realpath(ruta), json.dumps(ajustes, indent=2, ensure_ascii=False) + "\n")


def stable_launcher_installed(cuenta):
    return os.path.isfile(os.path.join(ruta_estable(cuenta), "bin", "orquesta"))


def account_level(cuenta):
    try:
        with open(os.path.join(cuenta, LEVELS_MARKER), encoding="utf-8") as stream:
            level = stream.read().strip()
    except (OSError, ValueError):
        level = ""
    if level in ACCOUNT_LEVELS:
        return level
    return "legacy" if stable_launcher_installed(cuenta) else "default"


def record_account_level(cuenta):
    level = account_level(cuenta)
    try:
        with open(os.path.join(cuenta, LEVELS_MARKER), "x", encoding="utf-8") as stream:
            stream.write(level + "\n")
    except FileExistsError:
        return None
    return level


def trial_arm(session):
    return "on" if hashlib.sha256(session.encode("utf-8")).digest()[0] % 2 == 0 else "off"


def route_enabled(directory, cuenta, session=None):
    configured = registro.config_value("orquesta.route", directory, args=("--type=bool",))
    enabled = configured == "true" if configured else account_level(cuenta) == "legacy"
    if (enabled and isinstance(session, str) and session
            and registro.config_value("orquesta.trial", directory, args=("--type=bool",)) == "true"):
        return trial_arm(session) == "on"
    return enabled


def repository_isolation(root):
    try:
        data, _ = policy.load_policy(Path(root), required=False)
    except Exception:
        return None
    return data.get("isolation")


def isolation_level(root, cuenta):
    if registro.config_value("orquesta.direct", root) == "true":
        return "off"
    configured = registro.config_value("orquesta.isolate", root)
    if configured in ISOLATION_LEVELS:
        return configured
    if repository_isolation(root) == "worktree" or account_level(cuenta) == "legacy":
        return "block"
    return "off"


def isolation_decision(level, root, session, claim=False):
    reason = None
    if level == "auto":
        import orquesta_ledger as ledger
        root = policy.repo_root(root)
        repo = ledger.repository_key(root, policy.git_path(root, "--git-common-dir"))
        reason = ledger.isolation_reason("claude", session, repo, root, claim)
        if reason is None:
            return {"decision": "in-place", "reason": None}
    return {"decision": "worktree", "reason": reason}


def leer_estado(cuenta):
    try:
        with open(os.path.join(ruta_estable(cuenta), "estado.json"), encoding="utf-8") as archivo:
            estado = json.load(archivo)
    except (OSError, ValueError):
        return {}
    return estado if isinstance(estado, dict) else {}


def guardar_estado(cuenta, estado):
    texto = json.dumps(estado, indent=2, ensure_ascii=False) + "\n"
    escribir_atomico(os.path.join(ruta_estable(cuenta), "estado.json"), texto)


def remove_mirror_entry(ruta):
    try:
        if platform.is_dir_link(ruta):
            platform.remove_dir_link(ruta)
        elif os.path.isdir(ruta):
            shutil.rmtree(ruta)
        else:
            os.unlink(ruta)
    except FileNotFoundError:
        pass


def mirror_file(origen, destino, aplicar, staging):
    contenido = leer_bytes(origen)
    modo = os.stat(origen).st_mode & 0o777
    if not platform.is_dir_link(destino) and os.path.isfile(destino):
        same_mode = platform.IS_WINDOWS or os.stat(destino).st_mode & 0o777 == modo
        if same_mode and leer_bytes(destino) == contenido:
            return False
    if aplicar:
        if os.path.isdir(destino):
            remove_mirror_entry(destino)
        escribir_atomico(destino, contenido, modo, staging=staging)
    return True


def mirror_directory(raiz_plugin, estable, relativo, nombres, aplicar, cambiados, staging):
    origen = os.path.join(raiz_plugin, relativo)
    destino = os.path.join(estable, relativo)
    if platform.is_dir_link(destino) or not os.path.isdir(destino):
        cambiados.append(relativo)
        if not aplicar:
            return
        try:
            if platform.is_dir_link(destino):
                platform.remove_dir_link(destino)
            elif os.path.lexists(destino) and not os.path.isdir(destino):
                os.unlink(destino)
        except FileNotFoundError:
            pass
        os.makedirs(destino, exist_ok=True)
    for nombre in sorted(nombres):
        entrada = os.path.join(origen, nombre)
        copia = os.path.join(destino, nombre)
        ruta = os.path.join(relativo, nombre)
        if os.path.isdir(entrada):
            mirror_directory(raiz_plugin, estable, ruta, os.listdir(entrada), aplicar, cambiados, staging)
        elif mirror_file(entrada, copia, aplicar, staging):
            cambiados.append(ruta)
    if os.path.isdir(destino):
        expected = {os.path.normcase(nombre) for nombre in nombres}
        for nombre in sorted(os.listdir(destino)):
            if os.path.normcase(nombre) in expected:
                continue
            cambiados.append(os.path.join(relativo, nombre))
            if aplicar:
                remove_mirror_entry(os.path.join(destino, nombre))


def sincronizar_copia_estable(raiz_plugin, cuenta, aplicar):
    estable = ruta_estable(cuenta)
    metadata = os.path.join(estable, ".claude-plugin")
    manifest = os.path.join(".claude-plugin", "plugin.json")
    assets_dirs = [os.path.join(estable, name) for name in ("agents", "extras")]
    if any(platform.is_dir_link(path) for path in (estable, metadata, *assets_dirs)):
        raise OSError(f"cannot update a linked stable copy at {estable}")
    if platform.same_path(raiz_plugin, estable):
        return []
    cambiados = []
    libraries = [
        nombre for nombre in os.listdir(os.path.join(raiz_plugin, "lib"))
        if nombre.endswith((".py", ".cjs")) and os.path.isfile(os.path.join(raiz_plugin, "lib", nombre))
    ]
    shell = os.listdir(os.path.join(raiz_plugin, "shell"))
    if aplicar:
        os.makedirs(metadata, exist_ok=True)
    assets = ("rules.md", os.path.join("agents", "implementer.md"), EXPLORE_RELATIVO)
    for relative in assets:
        source = os.path.join(raiz_plugin, relative)
        if os.path.isfile(source) and mirror_file(source, os.path.join(estable, relative), aplicar, metadata):
            cambiados.append(relative)
    # Publish the launchers only after their libraries are in place.
    for carpeta, nombres in (("lib", libraries), ("shell", shell), ("bin", STABLE_LAUNCHERS)):
        mirror_directory(raiz_plugin, estable, carpeta, nombres, aplicar, cambiados, metadata)
    retired_rules = os.path.join(estable, "rules-codex.md")
    if os.path.isfile(retired_rules):
        cambiados.append("rules-codex.md")
        if aplicar:
            os.unlink(retired_rules)
    if mirror_file(os.path.join(raiz_plugin, manifest), os.path.join(estable, manifest), aplicar, metadata):
        cambiados.append(manifest)
    return cambiados


def explore_es_copia_sin_tocar(cuenta):
    destino = ruta_explore(cuenta)
    if os.path.islink(destino) or not os.path.isfile(destino):
        return False
    guardado = leer_estado(cuenta).get(CLAVE_SHA_EXPLORE)
    return bool(guardado) and sha256_de(destino) == guardado


def instalar_explore(raiz_plugin, cuenta):
    origen = os.path.join(raiz_plugin, EXPLORE_RELATIVO)
    escribir_atomico(ruta_explore(cuenta), leer_bytes(origen), 0o644)
    estado = leer_estado(cuenta)
    estado[CLAVE_SHA_EXPLORE] = sha256_de(origen)
    guardar_estado(cuenta, estado)


def refrescar_explore_propio(raiz_plugin, cuenta):
    origen = os.path.join(raiz_plugin, EXPLORE_RELATIVO)
    if not explore_es_copia_sin_tocar(cuenta):
        return False
    if sha256_de(origen) == sha256_de(ruta_explore(cuenta)):
        return False
    instalar_explore(raiz_plugin, cuenta)
    return True
