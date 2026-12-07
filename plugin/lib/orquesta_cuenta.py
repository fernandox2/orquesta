import hashlib
import json
import os
import shutil
import tempfile

import orquesta_registro as registro

ARCHIVOS_ESTABLES = (
    # lib antes que bin: un comando que se copia nunca queda sin las bibliotecas que importa
    "lib/orquesta_platform.py",
    "lib/orquesta_registro.py",
    "lib/orquesta_cuenta.py",
    "lib/orquesta_codex.py",
    "lib/orquesta_transcripciones.py",
    "bin/orquesta-barra",
    "bin/orquesta-cuota",
    "bin/orquesta-espera-ci",
    "bin/orquesta-formatos",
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
CINCO_HORAS = "five_hour"
SIETE_DIAS = "seven_day"
VENTANAS_DE_CLAUDE = (CINCO_HORAS, SIETE_DIAS)
CLAVE_DE_USO = "used_percentage"
CLAVE_DE_REINICIO = "resets_at"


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
