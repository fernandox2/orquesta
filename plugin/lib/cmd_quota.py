import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import orquesta_codex as codex_lib
import orquesta_platform as platform
import orquesta_registro as registro_lib
from orquesta_cuenta import (
    CINCO_HORAS,
    SIETE_DIAS,
    cuenta_actual,
    etiqueta_de,
    formato_de_cuota,
    leer_cuota,
    uso_efectivo,
)
from orquesta_transcripciones import cuentas_claude

UMBRAL_SEMANAL = 90
DIAS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
ANCHO_ETIQUETA = 10
SEGUNDOS_DE_ESPERA_DE_SESION = 10
MINUTOS_DEL_DIA = 1440
SALIDA_USO_DE_RECOMENDAR = 64
MENSAJE_SIN_SESION = (
    "no accounts are signed in (run claude auth login for the account you want to use)"
)
USO = (
    "usage: orquesta quota [--pick [--exclude <path>] | --path <label> | "
    "--recommend <mechanical|normal|hard>]"
)


def listar_cuentas():
    return cuentas_claude()


def entorno_de_cuenta(ruta):
    entorno = dict(os.environ)
    if platform.same_path(ruta, os.path.expanduser("~/.claude")):
        entorno.pop("CLAUDE_CONFIG_DIR", None)
    else:
        entorno["CLAUDE_CONFIG_DIR"] = os.path.abspath(ruta)
    return entorno


def sesion_iniciada(ruta):
    claude = platform.which("claude")
    if claude is None:
        return None
    try:
        resultado = subprocess.run(
            [claude, "auth", "status", "--json"],
            env=entorno_de_cuenta(ruta),
            capture_output=True,
            encoding="utf-8",
            timeout=SEGUNDOS_DE_ESPERA_DE_SESION,
        )
        iniciada = json.loads(resultado.stdout).get("loggedIn")
    except (AttributeError, OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return iniciada if isinstance(iniciada, bool) else None


def construir_cuenta(ruta, ahora):
    cuota = leer_cuota(ruta)
    cinco_horas = cuota.get(CINCO_HORAS) if cuota else None
    siete_dias = cuota.get(SIETE_DIAS) if cuota else None
    return {
        "ruta": ruta,
        "etiqueta": etiqueta_de(ruta),
        "cuota": cuota,
        "formato": formato_de_cuota(cuota),
        "cinco_horas": uso_efectivo(cinco_horas, ahora),
        "siete_dias": uso_efectivo(siete_dias, ahora),
        "ventana_cinco_horas": cinco_horas,
        "ventana_siete_dias": siete_dias,
    }


def formato_desconocido(cuenta):
    return cuenta["formato"]["estado"] == registro_lib.DESCONOCIDO


def clave_de_eleccion(posicion, cuenta):
    sin_datos = cuenta["cuota"] is None
    return (cuenta["cinco_horas"] or 0, cuenta["siete_dias"] or 0, sin_datos, posicion)


def clave_con_semana_agotada(posicion, cuenta):
    sin_datos = cuenta["cuota"] is None
    return (cuenta["siete_dias"] or 0, cuenta["cinco_horas"] or 0, sin_datos, posicion)


def elegir(cuentas):
    if not cuentas:
        return None
    candidatas = [cuenta for cuenta in cuentas if not formato_desconocido(cuenta)] or cuentas
    disponibles = [
        (posicion, cuenta)
        for posicion, cuenta in enumerate(candidatas)
        if cuenta["siete_dias"] is None or cuenta["siete_dias"] < UMBRAL_SEMANAL
    ]
    if disponibles:
        return min(disponibles, key=lambda par: clave_de_eleccion(*par))[1]
    return min(enumerate(candidatas), key=lambda par: clave_con_semana_agotada(*par))[1]


def formatear_reinicio(ventana, con_dia, ahora):
    reinicio = ventana.get("resets_at") if isinstance(ventana, dict) else None
    if not isinstance(reinicio, (int, float)) or reinicio <= ahora:
        return ""
    momento = datetime.fromtimestamp(reinicio)
    hora = momento.strftime("%H:%M")
    return f" (↻ {DIAS[momento.weekday()]} {hora})" if con_dia else f" (↻ {hora})"


def describir_ventana(nombre, ventana, uso, con_dia, ahora):
    if not isinstance(ventana, dict):
        return f"{nombre} —"
    return f"{nombre} {int(round(uso))}%{formatear_reinicio(ventana, con_dia, ahora)}"


def describir_cuenta(cuenta, ahora, actual):
    marca = "* " if platform.same_path(cuenta["ruta"], actual) else "  "
    etiqueta = marca + cuenta["etiqueta"].ljust(ANCHO_ETIQUETA)
    if cuenta["sesion"] is False:
        return f"{etiqueta}not signed in"
    if cuenta["cuota"] is None:
        return f"{etiqueta}no data"
    if formato_desconocido(cuenta):
        return etiqueta + registro_lib.texto_de_formato_desconocido(cuenta["formato"]["falta"])
    cinco_horas = describir_ventana(
        "5h", cuenta["ventana_cinco_horas"], cuenta["cinco_horas"], False, ahora
    )
    siete_dias = describir_ventana(
        "7d", cuenta["ventana_siete_dias"], cuenta["siete_dias"], True, ahora
    )
    return f"{etiqueta}{cinco_horas} · {siete_dias}"


def describir_ventana_de_codex(ventana, ahora):
    minutos = ventana["minutos"]
    return describir_ventana(
        codex_lib.nombre_de_ventana(minutos),
        {"resets_at": ventana["reinicia"]},
        codex_lib.usado_vigente(ventana, ahora),
        codex_lib.es_numero(minutos) and minutos >= MINUTOS_DEL_DIA,
        ahora,
    )


def describir_cuenta_de_codex(cuenta, ahora):
    etiqueta = "  " + cuenta["etiqueta"].ljust(ANCHO_ETIQUETA)
    cuota = cuenta["cuota"]
    if cuota["estado"] == registro_lib.DESCONOCIDO:
        return etiqueta + registro_lib.texto_de_formato_desconocido(cuota["falta"])
    ventanas = cuota["ventanas"]
    if not ventanas:
        return f"{etiqueta}no data"
    return etiqueta + " · ".join(describir_ventana_de_codex(ventana, ahora) for ventana in ventanas)


def describir_modo_mixto():
    return (
        f"mixed mode · reserve {codex_lib.reserva_de()}% · "
        f"pending comparisons {codex_lib.comparaciones_pendientes()}"
    )


def formatear_recomendacion(recomendacion):
    motivo = recomendacion["motivo"]
    reason = f" reason={json.dumps(motivo, ensure_ascii=False)}" if motivo else ""
    if recomendacion["accion"] == "claude":
        return "claude" + reason
    modelo = recomendacion["modelo"] or "default"
    return (
        f"{recomendacion['accion']} account={recomendacion['cuenta']} model={modelo} "
        f"effort={recomendacion['esfuerzo']} free={int(round(recomendacion['libre']))}%{reason}"
    )


def recomendar_en_consola(argumentos):
    clase = codex_lib.normalizar_clase(argumentos[0]) if len(argumentos) == 1 else None
    if clase is None:
        print(f"orquesta quota: {USO}", file=sys.stderr)
        return SALIDA_USO_DE_RECOMENDAR
    print(formatear_recomendacion(codex_lib.recomendar(clase, os.getcwd(), time.time())))
    return 0


def account_path(etiqueta):
    for ruta in listar_cuentas():
        label = etiqueta_de(ruta)
        if label == etiqueta or (label == "default" and etiqueta == "cuenta1"):
            return ruta
    return None


def rutas_excluidas_de(argumentos):
    if argumentos == ["--pick"]:
        return []
    if len(argumentos) == 3 and argumentos[:2] == ["--pick", "--exclude"]:
        return [platform.native_path(argumentos[2])]
    return None


def accounts_with_status(ahora, excluidas=()):
    rutas = [
        ruta for ruta in listar_cuentas()
        if not any(platform.same_path(ruta, exclude) for exclude in excluidas)
    ]
    cuentas = [construir_cuenta(ruta, ahora) for ruta in rutas]
    with ThreadPoolExecutor(max_workers=max(1, len(cuentas))) as grupo:
        for cuenta, sesion in zip(cuentas, grupo.map(sesion_iniciada, [c["ruta"] for c in cuentas])):
            cuenta["sesion"] = sesion
    return cuentas


class NoAccount(Exception):
    pass


def pick_account(excluidas=()):
    cuentas = accounts_with_status(time.time(), excluidas)
    if not cuentas:
        raise NoAccount("no accounts")
    mejor = elegir([cuenta for cuenta in cuentas if cuenta["sesion"] is not False])
    if mejor is None:
        raise NoAccount(MENSAJE_SIN_SESION)
    return mejor["ruta"]


def main(argv) -> int:
    argumentos = list(argv)
    if argumentos in (["-h"], ["--help"]):
        print(USO)
        return 0
    if argumentos[:1] == ["--recommend"]:
        return recomendar_en_consola(argumentos[1:])
    if len(argumentos) == 2 and argumentos[0] == "--path" and not argumentos[1].startswith("-"):
        ruta = account_path(argumentos[1])
        if ruta is None:
            print(f"orquesta quota: no account with label {argumentos[1]}", file=sys.stderr)
            return 1
        print(ruta)
        return 0
    excluidas = rutas_excluidas_de(argumentos)
    if excluidas is not None:
        try:
            print(pick_account(excluidas))
        except NoAccount as error:
            print(f"orquesta quota: {error}", file=sys.stderr)
            return 1
        return 0
    if argumentos:
        print(f"orquesta quota: {USO}", file=sys.stderr)
        return 2
    ahora = time.time()
    actual = cuenta_actual()
    for cuenta in accounts_with_status(ahora):
        print(describir_cuenta(cuenta, ahora, actual))
    for cuenta in codex_lib.cuentas_con_cuota(os.getcwd(), ahora):
        print(describir_cuenta_de_codex(cuenta, ahora))
    if codex_lib.modo_mixto():
        print(describir_modo_mixto())
    return 0
