import json
import os
import subprocess
import sys
import time
from datetime import datetime

import orquesta_cuenta
import orquesta_registro
from orquesta_platform import native_path, which

ROJO = "\033[31m"
AMARILLO = "\033[33m"
REINICIO = "\033[0m"
SEPARADOR = " │ "
ETIQUETAS_DE_VENTANA = {"five_hour": "5h", "seven_day": "7d"}
VENTANAS = tuple(ETIQUETAS_DE_VENTANA)
ARCHIVO_DE_CUOTA = "orquesta-cuota.json"
ARCHIVO_DE_CUOTA_DE_CODEX = "orquesta-codex-cuota.json"
SEGUNDOS_DE_VIGENCIA_DE_CODEX = 60
SEGUNDOS_ENTRE_INSTANTANEAS = 600
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
USO = "usage: orquesta statusline"


def obtener(datos, *claves):
    actual = datos
    for clave in claves:
        if not isinstance(actual, dict):
            return None
        actual = actual.get(clave)
    return actual


def numero(valor):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return valor


def parte_modelo(datos):
    elementos = [obtener(datos, "model", "display_name"), obtener(datos, "effort", "level")]
    return " · ".join(str(elemento) for elemento in elementos if elemento)


def directorio_actual(datos):
    ruta = obtener(datos, "workspace", "current_dir") or datos.get("cwd")
    return native_path(ruta) if ruta else None


def rama_de_git(directorio):
    git = which("git")
    if not directorio or not git:
        return None
    try:
        resultado = subprocess.run(
            [git, "-C", directorio, "branch", "--show-current"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=1,
        )
    except Exception:
        return None
    return resultado.stdout.strip() or None


def parte_lugar(datos):
    directorio = directorio_actual(datos)
    nombre = (
        obtener(datos, "worktree", "name")
        or obtener(datos, "workspace", "git_worktree")
        or (os.path.basename(os.path.normpath(directorio)) if directorio else None)
    )
    if not nombre:
        return ""
    rama = obtener(datos, "worktree", "branch") or rama_de_git(directorio)
    return f"{nombre} ({rama})" if rama else nombre


def parte_contexto(datos):
    porcentaje = numero(obtener(datos, "context_window", "used_percentage"))
    return "" if porcentaje is None else f"ctx {int(round(porcentaje))}%"


def porcentaje_coloreado(porcentaje):
    texto = f"{int(round(porcentaje))}%"
    if porcentaje >= 85:
        return f"{ROJO}{texto}{REINICIO}"
    if porcentaje >= 70:
        return f"{AMARILLO}{texto}{REINICIO}"
    return texto


def leer_ventanas(limites):
    return orquesta_cuenta.ventanas_de_claude(limites, "rate_limits")


def parte_cuota(datos):
    limites = datos.get("rate_limits")
    if limites is None:
        return ""
    lectura = leer_ventanas(limites)
    partes = []
    for nombre, etiqueta in ETIQUETAS_DE_VENTANA.items():
        ventana = lectura["ventanas"].get(nombre)
        if ventana is None:
            if nombre in lectura["desconocidas"]:
                partes.append(f"{etiqueta} ?")
            continue
        texto = f"{etiqueta} {porcentaje_coloreado(ventana['used_percentage'])}"
        reinicio = numero(ventana.get("resets_at"))
        if reinicio is not None:
            momento = datetime.fromtimestamp(reinicio)
            day = f"{WEEKDAYS[momento.weekday()]} " if nombre == "seven_day" else ""
            texto += f" ↻{day}{momento:%H:%M}"
        partes.append(texto)
    if not partes and lectura["falta"]:
        partes.append("quota ?")
    return " · ".join(partes)


def modo_de_orquesta(directorio):
    ubicacion = directorio if directorio and os.path.isdir(directorio) else None
    return (orquesta_registro.config_value("orquesta.mode", directory=ubicacion) or "").lower()


def leer_json(ruta):
    try:
        with open(ruta, encoding="utf-8") as archivo:
            return json.load(archivo)
    except (OSError, ValueError):
        return None


def uso_de_codex_guardado(ruta, ahora):
    guardado = leer_json(ruta)
    actualizado = numero(obtener(guardado, "actualizado"))
    usado = numero(obtener(guardado, "usado"))
    if actualizado is None or usado is None:
        return None
    return usado if 0 <= ahora - actualizado < SEGUNDOS_DE_VIGENCIA_DE_CODEX else None


def calcular_uso_de_codex(directorio, ahora):
    import orquesta_codex

    cuentas = orquesta_codex.cuentas_con_cuota(directorio, ahora)
    if not cuentas:
        return None, False
    elegibles = orquesta_codex.con_formato_conocido(cuentas)
    con_datos = [cuenta for cuenta in cuentas if cuenta["cuota"]["estado"] == orquesta_registro.DATOS]
    if len(elegibles) < len(cuentas) and not con_datos:
        return None, True
    return 100 - orquesta_codex.elegir_cuenta(elegibles)["libre"], False


def parte_codex(datos):
    directorio = directorio_actual(datos)
    if modo_de_orquesta(directorio) != "mixed":
        return ""
    ruta = os.path.join(directorio_de_configuracion(), ARCHIVO_DE_CUOTA_DE_CODEX)
    ahora = time.time()
    usado = uso_de_codex_guardado(ruta, ahora)
    if usado is None:
        usado, desconocido = calcular_uso_de_codex(directorio, ahora)
        if desconocido:
            return "codex ?"
        if usado is None:
            return ""
        escribir_json_atomico(ruta, {"actualizado": ahora, "usado": usado})
    return f"codex {porcentaje_coloreado(usado)}"


def parte_pr(datos):
    numero_pr = obtener(datos, "pr", "number")
    return f"PR #{numero_pr}" if numero_pr is not None else ""


def construir_linea(datos):
    partes = []
    for construir in (parte_modelo, parte_lugar, parte_contexto, parte_cuota, parte_codex, parte_pr):
        try:
            partes.append(construir(datos))
        except Exception:
            partes.append("")
    visibles = [parte for parte in partes if parte]
    if visibles:
        visibles.insert(0, orquesta_cuenta.etiqueta_de(directorio_de_configuracion()))
    return SEPARADOR.join(visibles)


def directorio_de_configuracion():
    return orquesta_cuenta.cuenta_actual()


def ventana_para_guardar(ventana):
    return {
        clave: ventana[clave]
        for clave in ("used_percentage", "resets_at")
        if clave in ventana
    }


def escribir_json_atomico(ruta, contenido):
    if os.path.isdir(os.path.dirname(ruta)):
        orquesta_cuenta.escribir_atomico(ruta, json.dumps(contenido), modo=0o600)


def historial_guardado(directorio):
    historial = obtener(leer_json(os.path.join(directorio, ARCHIVO_DE_CUOTA)), "historial")
    guardado_en = numero(obtener(historial, "en"))
    ventanas = obtener(historial, "ventanas")
    if guardado_en is None or not isinstance(ventanas, dict):
        return None
    return {"en": guardado_en, "ventanas": ventanas}


def instantanea_vigente(directorio, ventanas):
    anterior = historial_guardado(directorio)
    actuales = {nombre: ventanas[nombre] for nombre in VENTANAS if nombre in ventanas}
    ahora = ventanas["actualizado"]
    if anterior and (
        anterior["ventanas"] == actuales or ahora - anterior["en"] < SEGUNDOS_ENTRE_INSTANTANEAS
    ):
        return anterior
    etiqueta = orquesta_cuenta.etiqueta_de(directorio)
    if os.path.normcase(os.path.basename(os.path.normpath(directorio))) == ".claude":
        # The 1.x plugin reads the same quota history with cuenta1 as its default label.
        etiqueta = "cuenta1"
    linea = {
        "v": 1,
        "ts": orquesta_registro.ahora_iso(),
        "plataforma": "claude",
        "cuenta": etiqueta,
        "ventanas": actuales,
    }
    if orquesta_registro.agregar_linea(orquesta_registro.CUOTA, linea):
        return {"en": ahora, "ventanas": actuales}
    return anterior


def actualizar_historial(directorio, ventanas):
    try:
        return instantanea_vigente(directorio, ventanas)
    except Exception:
        return None


def guardar_cuota(datos):
    limites = datos.get("rate_limits")
    if limites is None:
        return
    lectura = leer_ventanas(limites)
    ventanas = {nombre: ventana_para_guardar(ventana) for nombre, ventana in lectura["ventanas"].items()}
    if not ventanas and not lectura["falta"]:
        return
    ventanas["actualizado"] = int(time.time())
    directorio = directorio_de_configuracion()
    if lectura["ventanas"]:
        historial = actualizar_historial(directorio, ventanas)
        if historial:
            ventanas["historial"] = historial
    ventanas.update(lectura["marca"])
    escribir_json_atomico(os.path.join(directorio, ARCHIVO_DE_CUOTA), ventanas)


def main(argv):
    if argv in (["--help"], ["-h"]):
        print(USO)
        return 0
    if argv:
        print(f"orquesta statusline: unexpected argument {argv[0]}\n{USO}", file=sys.stderr)
        return 64
    try:
        datos = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(datos, dict):
        return 0
    linea = construir_linea(datos)
    try:
        guardar_cuota(datos)
    except Exception:
        pass
    if linea:
        print(linea)
    return 0
