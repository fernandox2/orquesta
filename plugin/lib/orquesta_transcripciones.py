import glob
import json
import os
from datetime import datetime

USO_DE_CAMPOS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)
TIPO_SIN_NOMBRE = "subagente"
MODELO_SINTETICO = "<synthetic>"


def cuentas_claude():
    definidas = os.environ.get("ORQUESTA_CUENTAS")
    if definidas:
        return [ruta for ruta in definidas.split(":") if ruta]
    principal = os.path.expanduser("~/.claude")
    adicionales = sorted(
        ruta for ruta in glob.glob(os.path.expanduser("~/.claude-*")) if os.path.isdir(ruta)
    )
    return [principal] + adicionales


def marca_de_tiempo(texto):
    if not isinstance(texto, str):
        return None
    try:
        return datetime.fromisoformat(texto.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def tipo_de_subagente(ruta):
    meta = ruta[: -len(".jsonl")] + ".meta.json"
    try:
        with open(meta) as archivo:
            contenido = json.load(archivo)
    except Exception:
        return TIPO_SIN_NOMBRE
    for clave in ("agentType", "subagent_type"):
        valor = contenido.get(clave) if isinstance(contenido, dict) else None
        if isinstance(valor, str) and valor:
            return valor
    return TIPO_SIN_NOMBRE


def listar_conversaciones(cuenta, filtro_proyecto, desde):
    raiz = os.path.join(cuenta, "projects")
    try:
        slugs = sorted(os.listdir(raiz))
    except OSError:
        return
    for slug in slugs:
        if filtro_proyecto and filtro_proyecto not in slug:
            continue
        base = os.path.join(raiz, slug)
        for carpeta, subcarpetas, archivos in os.walk(base):
            subcarpetas.sort()
            relativo = os.path.relpath(carpeta, base)
            partes = [] if relativo == "." else relativo.split(os.sep)
            for nombre in sorted(archivos):
                if not nombre.endswith(".jsonl"):
                    continue
                ruta = os.path.join(carpeta, nombre)
                try:
                    if os.path.getmtime(ruta) < desde:
                        continue
                except OSError:
                    continue
                if not partes:
                    yield ruta, "director"
                elif len(partes) == 2 and partes[1] == "subagents" and nombre.startswith("agent-"):
                    yield ruta, tipo_de_subagente(ruta)


def numero(valor):
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else 0


def leer_respuestas(ruta, rol, desde, registros):
    try:
        archivo = open(ruta, encoding="utf-8", errors="replace")
    except OSError:
        return
    with archivo:
        for linea in archivo:
            if '"assistant"' not in linea:
                continue
            try:
                evento = json.loads(linea)
            except ValueError:
                continue
            if not isinstance(evento, dict) or evento.get("type") != "assistant":
                continue
            mensaje = evento.get("message")
            uso = mensaje.get("usage") if isinstance(mensaje, dict) else None
            momento = marca_de_tiempo(evento.get("timestamp"))
            if not isinstance(uso, dict) or momento is None or momento < desde:
                continue
            modelo = mensaje.get("model")
            if not isinstance(modelo, str) or modelo == MODELO_SINTETICO:
                continue
            identificador = evento.get("requestId") or mensaje.get("id")
            clave = identificador if identificador else (ruta, len(registros))
            valores = [numero(uso.get(campo)) for campo in USO_DE_CAMPOS]
            previo = registros.get(clave)
            if previo:
                previo["valores"] = [max(a, b) for a, b in zip(previo["valores"], valores)]
            else:
                registros[clave] = {
                    "rol": rol,
                    "modelo": modelo,
                    "valores": valores,
                    "cwd": evento.get("cwd") if isinstance(evento.get("cwd"), str) else None,
                    "momento": momento,
                }
