import hashlib
import json
import os
import shutil
import tempfile

ARCHIVOS_ESTABLES = (
    # lib antes que bin: un comando que se copia nunca queda sin las bibliotecas que importa
    "lib/orquesta_codex.py",
    "lib/orquesta_cuenta.py",
    "lib/orquesta_registro.py",
    "lib/orquesta_transcripciones.py",
    "bin/orquesta-barra",
    "bin/orquesta-cuota",
    "bin/orquesta-espera-ci",
    "bin/orquesta-gasto",
    "bin/orquesta-limpiar",
    "bin/orquesta-memoria",
    "bin/orquesta-metricas",
    "bin/orquesta-tareas",
    "bin/orquesta-traspasar",
    "shell/orquesta.zsh",
)
EXPLORE_RELATIVO = "extras/Explore.md"
CLAVE_SHA_EXPLORE = "explore_sha256"
LIMITE_CINCO_HORAS = 85
LIMITE_SIETE_DIAS = 80


def cuenta_actual():
    definida = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    return os.path.abspath(os.path.expanduser(definida))


def etiqueta_de(ruta):
    nombre = os.path.basename(ruta.rstrip("/"))
    if nombre == ".claude":
        return "cuenta1"
    prefijo = ".claude-"
    return nombre[len(prefijo):] if nombre.startswith(prefijo) else nombre


def leer_cuota(ruta):
    try:
        with open(os.path.join(ruta, "orquesta-cuota.json")) as archivo:
            contenido = json.load(archivo)
    except Exception:
        return None
    return contenido if isinstance(contenido, dict) else None


def uso_efectivo(ventana, ahora):
    if not isinstance(ventana, dict):
        return 0
    reinicio = ventana.get("resets_at")
    if isinstance(reinicio, (int, float)) and reinicio <= ahora:
        return 0
    porcentaje = ventana.get("used_percentage")
    return porcentaje if isinstance(porcentaje, (int, float)) else 0


def claude_al_limite(ahora):
    cuota = leer_cuota(cuenta_actual())
    if cuota is None:
        return False
    return (
        uso_efectivo(cuota.get("five_hour"), ahora) >= LIMITE_CINCO_HORAS
        or uso_efectivo(cuota.get("seven_day"), ahora) >= LIMITE_SIETE_DIAS
    )


def ruta_estable(cuenta):
    return os.path.join(cuenta, "orquesta")


def ruta_explore(cuenta):
    return os.path.join(cuenta, "agents", "Explore.md")


def leer_bytes(ruta):
    with open(ruta, "rb") as archivo:
        return archivo.read()


def sha256_de(ruta):
    return hashlib.sha256(leer_bytes(ruta)).hexdigest()


def escribir_atomico(ruta, contenido, modo=None):
    if isinstance(contenido, str):
        contenido = contenido.encode("utf-8")
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=".orquesta-")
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


def sincronizar_copia_estable(raiz_plugin, cuenta, aplicar):
    cambiados = []
    for relativo in ARCHIVOS_ESTABLES:
        origen = os.path.join(raiz_plugin, relativo)
        destino = os.path.join(ruta_estable(cuenta), relativo)
        if not os.path.isfile(origen):
            continue
        contenido = leer_bytes(origen)
        if os.path.isfile(destino) and leer_bytes(destino) == contenido:
            continue
        cambiados.append(relativo)
        if aplicar:
            escribir_atomico(destino, contenido, os.stat(origen).st_mode & 0o777)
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
