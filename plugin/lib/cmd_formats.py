import glob
import json
import os
import subprocess
import sys

import orquesta_cuenta as cuenta_lib
import orquesta_registro as registro_lib
import orquesta_transcripciones as transcripciones_lib
from orquesta_platform import which
from orquesta_usage import json_object, lines_from_end, tail_lines

USO = "usage: orquesta formats"
SALIDA_USO = 64
SALIDA_DESCONOCIDO = 1
SEGUNDOS_DE_ESPERA_DE_VERSION = 10
TRANSCRIPCIONES_A_REVISAR = 5
SIN_VERSION = "could not read version"


def datos():
    return {"estado": registro_lib.DATOS, "falta": []}


def sin_datos():
    return {"estado": registro_lib.SIN_DATOS, "falta": []}


def segun_faltas(falta):
    return registro_lib.formato_desconocido(falta) if falta else datos()


def texto_de(resultado):
    if resultado["estado"] == registro_lib.DATOS:
        return "ok"
    if resultado["estado"] == registro_lib.SIN_DATOS:
        return "no data"
    return registro_lib.texto_de_formato_desconocido(resultado["falta"], include_hint=False)


def version_de(programa):
    executable = which(programa)
    if not executable:
        return "not installed"
    try:
        proceso = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=SEGUNDOS_DE_ESPERA_DE_VERSION,
        )
    except (OSError, subprocess.TimeoutExpired):
        return SIN_VERSION
    lineas = (proceso.stdout or proceso.stderr).strip().splitlines()
    return lineas[0] if proceso.returncode == 0 and lineas else SIN_VERSION


def mas_recientes(patrones, cantidad):
    con_fecha = []
    for patron in patrones:
        for ruta in glob.glob(patron):
            try:
                con_fecha.append((os.path.getmtime(ruta), ruta))
            except OSError:
                continue
    return [ruta for _, ruta in sorted(con_fecha, reverse=True)[:cantidad]]


def ultima_respuesta(ruta):
    try:
        for linea in lines_from_end(ruta):
            if b'"assistant"' not in linea:
                continue
            try:
                evento = json.loads(linea)
            except ValueError:
                continue
            if not isinstance(evento, dict) or evento.get("type") != "assistant":
                continue
            mensaje = evento.get("message")
            if isinstance(mensaje, dict) and mensaje.get("model") == transcripciones_lib.MODELO_SINTETICO:
                continue
            return evento
    except OSError:
        return None
    return None


def revisar_respuesta(cuenta):
    proyectos = glob.escape(os.path.join(cuenta, "projects"))
    rutas = mas_recientes(
        [os.path.join(proyectos, "*", "*.jsonl"), os.path.join(proyectos, "*", "*", "subagents", "agent-*.jsonl")],
        TRANSCRIPCIONES_A_REVISAR,
    )
    for ruta in rutas:
        evento = ultima_respuesta(ruta)
        if evento is not None:
            return segun_faltas(transcripciones_lib.faltas_de_evento(evento))
    return sin_datos()


def last_cost_state(ruta):
    try:
        lineas = tail_lines(ruta)
    except OSError:
        return None
    for linea in reversed(lineas):
        evento = json_object(linea) if b'"cost-state"' in linea else {}
        if evento.get("type") == "cost-state":
            return evento
    return None


def check_cost_state(cuenta):
    proyectos = glob.escape(os.path.join(cuenta, "projects"))
    rutas = mas_recientes([os.path.join(proyectos, "*", "*.jsonl")], TRANSCRIPCIONES_A_REVISAR)
    for ruta in rutas:
        evento = last_cost_state(ruta)
        if evento is not None:
            return segun_faltas(transcripciones_lib.missing_cost_fields(evento))
    return sin_datos()


def revisar_meta(cuenta):
    proyectos = glob.escape(os.path.join(cuenta, "projects"))
    rutas = mas_recientes([os.path.join(proyectos, "*", "*", "subagents", "agent-*.meta.json")], 1)
    if not rutas:
        return sin_datos()
    try:
        with open(rutas[0], encoding="utf-8") as archivo:
            contenido = json.load(archivo)
    except (OSError, ValueError):
        contenido = None
    return segun_faltas(transcripciones_lib.faltas_de_meta(contenido))


def revisar_cuenta_de_claude(cuenta):
    return [
        ("latest response", revisar_respuesta(cuenta)),
        ("session cost (cost-state)", check_cost_state(cuenta)),
        ("subagent (agent-*.meta.json)", revisar_meta(cuenta)),
        ("orquesta-cuota.json", cuenta_lib.formato_de_cuota(cuenta_lib.leer_cuota(cuenta))),
    ]


def imprimir(grupos):
    desconocidos = 0
    for titulo, chequeos in grupos:
        print(titulo)
        for nombre, resultado in chequeos:
            print(f"  {nombre}: {texto_de(resultado)}")
            desconocidos += resultado["estado"] == registro_lib.DESCONOCIDO
    return desconocidos


def main(argumentos):
    if argumentos in (["--help"], ["-h"]):
        print(USO)
        return 0
    if argumentos:
        print(f"orquesta formats: invalid arguments\n{USO}", file=sys.stderr)
        return SALIDA_USO
    print(f"claude: {version_de('claude')}")
    grupos = [
        (f"Claude · {cuenta_lib.etiqueta_de(cuenta)}", revisar_cuenta_de_claude(cuenta))
        for cuenta in transcripciones_lib.cuentas_claude()
    ]
    desconocidos = imprimir(grupos)
    if desconocidos:
        print(f"{desconocidos} {'check' if desconocidos == 1 else 'checks'} with unknown format")
        return SALIDA_DESCONOCIDO
    return 0
