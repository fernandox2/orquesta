import glob
import json
import os
import re
from datetime import datetime

from orquesta_platform import native_path, split_path_list
from orquesta_policy import number
from orquesta_registro import env_value

USO_DE_CAMPOS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)
TIPO_SIN_NOMBRE = "subagente"
MODELO_SINTETICO = "<synthetic>"
CLAVES_DE_TIPO = ("agentType", "subagent_type")


def cuentas_claude():
    definidas = env_value("ORQUESTA_ACCOUNTS")
    if definidas:
        return [native_path(os.path.expanduser(ruta)) for ruta in split_path_list(definidas)]
    home = os.path.expanduser("~")
    principal = os.path.join(home, ".claude")
    adicionales = sorted(
        ruta for ruta in glob.glob(os.path.join(home, ".claude-*")) if os.path.isdir(ruta)
    )
    return [principal] + adicionales


def project_slug(directory):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(native_path(directory)))


def project_directory(account, directory, preferred=None):
    root = os.path.join(account, "projects")
    slug = project_slug(directory)
    exact = os.path.join(root, slug)
    if len(slug) <= 200 or os.path.isdir(exact):
        return exact
    if preferred and os.path.isdir(os.path.join(root, preferred)):
        return os.path.join(root, preferred)
    prefix = slug[:200] + "-"
    try:
        with os.scandir(root) as entries:
            matches = [entry.path for entry in entries if entry.name.startswith(prefix) and entry.is_dir()]
    except (FileNotFoundError, NotADirectoryError):
        matches = []
    if len(matches) > 1:
        raise OSError(f"multiple Claude project directories match {prefix} in {root}")
    return matches[0] if matches else os.path.join(root, preferred or slug)


def marca_de_tiempo(texto):
    if not isinstance(texto, str):
        return None
    try:
        return datetime.fromisoformat(texto.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def tipo_de_meta(contenido):
    for clave in CLAVES_DE_TIPO:
        valor = contenido.get(clave) if isinstance(contenido, dict) else None
        if isinstance(valor, str) and valor:
            return valor
    return None


def faltas_de_meta(contenido):
    return [] if tipo_de_meta(contenido) else [CLAVES_DE_TIPO[0]]


def tipo_de_subagente(ruta):
    meta = ruta[: -len(".jsonl")] + ".meta.json"
    try:
        with open(meta, encoding="utf-8") as archivo:
            contenido = json.load(archivo)
    except Exception:
        return TIPO_SIN_NOMBRE
    return tipo_de_meta(contenido) or TIPO_SIN_NOMBRE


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


def es_entero(valor):
    return isinstance(valor, int) and not isinstance(valor, bool)


def faltas_de_uso(evento):
    mensaje = evento.get("message")
    uso = mensaje.get("usage") if isinstance(mensaje, dict) else None
    if not isinstance(uso, dict):
        return ["message.usage"]
    return [f"message.usage.{campo}" for campo in USO_DE_CAMPOS if not es_entero(uso.get(campo))]


def faltas_de_evento(evento):
    mensaje = evento.get("message")
    faltas = []
    if marca_de_tiempo(evento.get("timestamp")) is None:
        faltas.append("timestamp")
    if not (evento.get("requestId") or (isinstance(mensaje, dict) and mensaje.get("id"))):
        faltas.append("requestId|message.id")
    modelo = mensaje.get("model") if isinstance(mensaje, dict) else None
    if not (isinstance(modelo, str) and modelo):
        faltas.append("message.model")
    return faltas + faltas_de_uso(evento)


def anotar_desconocida(diagnostico, clave, rol, falta, cwd, momento):
    anotada = diagnostico.setdefault(clave, {"rol": rol, "falta": [], "cwd": cwd, "momento": momento})
    anotada["falta"] += [campo for campo in falta if campo not in anotada["falta"]]


def desconocidas_de(diagnostico, rol=None):
    elegidas = [anotada for anotada in diagnostico.values() if rol is None or anotada["rol"] == rol]
    falta = []
    for anotada in elegidas:
        falta += [campo for campo in anotada["falta"] if campo not in falta]
    return {"respuestas": len(elegidas), "falta": falta}


def missing_cost_fields(event):
    missing = []
    cost = event.get("totalCostUSD")
    if not (number(cost) and cost >= 0):
        missing.append("totalCostUSD")
    for field in ("totalLinesAdded", "totalLinesRemoved"):
        value = event.get(field)
        if not (es_entero(value) and value >= 0):
            missing.append(field)
    if not isinstance(event.get("hasUnknownModelCost"), bool):
        missing.append("hasUnknownModelCost")
    return missing


def leer_respuestas(ruta, rol, desde, registros, diagnostico, sesion=None):
    marcas = ('"assistant"', '"cost-state"', '"compact_boundary"') if sesion is not None else ('"assistant"',)
    try:
        archivo = open(ruta, encoding="utf-8", errors="replace")
    except OSError:
        return
    with archivo:
        for linea in archivo:
            if not any(marca in linea for marca in marcas):
                continue
            try:
                evento = json.loads(linea)
            except ValueError:
                continue
            if not isinstance(evento, dict):
                continue
            if sesion is not None:
                if evento.get("type") == "cost-state":
                    sesion["cost"] = evento
                elif evento.get("type") == "system" and evento.get("subtype") == "compact_boundary":
                    sesion["compactions"] += 1
            if evento.get("type") != "assistant":
                continue
            mensaje = evento.get("message")
            momento = marca_de_tiempo(evento.get("timestamp"))
            modelo = mensaje.get("model") if isinstance(mensaje, dict) else None
            if momento is None or momento < desde or not isinstance(modelo, str) or modelo == MODELO_SINTETICO:
                continue
            identificador = evento.get("requestId") or mensaje.get("id")
            cwd = evento.get("cwd") if isinstance(evento.get("cwd"), str) else None
            falta = faltas_de_uso(evento)
            if falta:
                anotar_desconocida(diagnostico, identificador or (ruta, len(diagnostico)), rol, falta, cwd, momento)
                continue
            clave = identificador if identificador else (ruta, len(registros))
            uso = mensaje["usage"]
            valores = [uso[campo] for campo in USO_DE_CAMPOS]
            previo = registros.get(clave)
            if previo:
                previo["valores"] = [max(a, b) for a, b in zip(previo["valores"], valores)]
            else:
                registros[clave] = {
                    "rol": rol,
                    "modelo": modelo,
                    "valores": valores,
                    "cwd": cwd,
                    "momento": momento,
                }
