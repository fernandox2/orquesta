import glob
import json
import os
import subprocess
import sys

import orquesta_codex as codex_lib
import orquesta_cuenta as cuenta_lib
import orquesta_registro as registro_lib
import orquesta_transcripciones as transcripciones_lib
from orquesta_platform import which

USO = "usage: orquesta formats"
SALIDA_USO = 64
SALIDA_DESCONOCIDO = 1
SEGUNDOS_DE_ESPERA_DE_VERSION = 10
TRANSCRIPCIONES_A_REVISAR = 5
REGISTROS_PARA_REVISION = 500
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
    return unknown_format(resultado["falta"])


def unknown_format(fields):
    detail = f" (missing {', '.join(fields)})" if fields else ""
    return f"unknown format{detail}"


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
        for linea in codex_lib.lineas_desde_el_final(ruta):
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
        ("subagent (agent-*.meta.json)", revisar_meta(cuenta)),
        ("orquesta-cuota.json", cuenta_lib.formato_de_cuota(cuenta_lib.leer_cuota(cuenta))),
    ]


def leer_ultimos(ruta):
    contexto = None
    info = None
    limites = None
    vio_conteo = False
    for objeto in codex_lib.objetos_desde_el_final(ruta):
        if contexto is None and objeto.get("type") == codex_lib.EVENTO_DE_CONTEXTO:
            contexto = objeto["payload"]
        if codex_lib.es_conteo(objeto):
            vio_conteo = True
            if info is None:
                info = codex_lib.uso_total_de_objeto(objeto)
            if limites is None:
                lectura = codex_lib.cuota_de_objeto(objeto)
                limites = lectura if lectura["estado"] != registro_lib.SIN_DATOS else None
        if contexto is not None and info is not None and limites is not None:
            break
    return contexto, [lectura for lectura in (info, limites) if lectura is not None], vio_conteo


def resultado_de_conteo(contexto, lecturas, vio_conteo):
    falta = registro_lib.unir_faltas(
        *(lectura["falta"] for lectura in lecturas if lectura["estado"] == registro_lib.DESCONOCIDO)
    )
    if falta:
        return registro_lib.formato_desconocido(falta)
    if lecturas:
        return datos()
    if contexto is not None and not vio_conteo:
        return registro_lib.formato_desconocido([codex_lib.FALTA_DE_CONTEO])
    return sin_datos()


def revisar_registro(ruta, apertura, con_padre):
    sesion = segun_faltas(codex_lib.faltas_de_apertura(apertura, con_padre))
    contexto, lecturas, vio_conteo = leer_ultimos(ruta)
    resultado_de_contexto = sin_datos() if contexto is None else segun_faltas(codex_lib.faltas_de_contexto(contexto))
    return sesion, resultado_de_contexto, resultado_de_conteo(contexto, lecturas, vio_conteo)


def elegir_registros(rutas, aperturas):
    if not rutas:
        return None, None
    claves = {ruta: codex_lib.claves_de_apertura(aperturas[ruta]) for ruta in rutas}
    hijas = [ruta for ruta in rutas if claves[ruta][1]]
    padres = {claves[ruta][1] for ruta in hijas}
    sueltas = [ruta for ruta in rutas if not claves[ruta][1] and claves[ruta][0] not in padres]
    return (sueltas or rutas)[0], (hijas[0] if hijas else None)


def revisar_cuenta_de_codex(home):
    rutas = codex_lib.registros_recientes(home, REGISTROS_PARA_REVISION)
    aperturas = {ruta: codex_lib.apertura_de(ruta) for ruta in rutas}
    principal, hija = elegir_registros(rutas, aperturas)
    del_principal = revisar_registro(principal, aperturas[principal], False) if principal else (sin_datos(),) * 3
    de_la_hija = revisar_registro(hija, aperturas[hija], True) if hija else (sin_datos(),) * 3
    return [
        ("session_meta", del_principal[0]),
        ("turn_context", del_principal[1]),
        ("token_count", del_principal[2]),
        ("review child session · session_meta", de_la_hija[0]),
        ("review child session · token_count", de_la_hija[2]),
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
    print(f"codex: {version_de('codex')}")
    grupos = [
        (f"Claude · {cuenta_lib.etiqueta_de(cuenta)}", revisar_cuenta_de_claude(cuenta))
        for cuenta in transcripciones_lib.cuentas_claude()
    ]
    cuentas_de_codex = codex_lib.cuentas_codex(os.getcwd())
    grupos += [(f"Codex · {codex_lib.etiqueta(home)}", revisar_cuenta_de_codex(home)) for home in cuentas_de_codex]
    if not cuentas_de_codex:
        grupos.append(("Codex · no signed-in accounts", []))
    desconocidos = imprimir(grupos)
    if desconocidos:
        print(f"{desconocidos} {'check' if desconocidos == 1 else 'checks'} with unknown format")
        return SALIDA_DESCONOCIDO
    return 0
