import json
import re
import sys
import time
from datetime import datetime

from orquesta_cuenta import cuenta_actual, etiqueta_de
from orquesta_registro import texto_de_formato_desconocido
from orquesta_transcripciones import (
    TIPO_SIN_NOMBRE,
    cuentas_claude,
    desconocidas_de,
    leer_respuestas,
    listar_conversaciones,
)

USO = "usage: orquesta tokens [--since 7d|YYYY-MM-DD] [--project <text>] [--all] [--json]"
SALIDA_USO = 64
DESDE_PREDETERMINADO = "7d"
CAMPOS = ("pedidos", "entrada", "cache_escrita", "cache_leida", "salida")
ENCABEZADOS = ("model", "requests", "input", "cache written", "cache read", "output")


def leer_argumentos(argumentos):
    opciones = {"desde": DESDE_PREDETERMINADO, "proyecto": None, "todas": False, "json": False}
    pendientes = list(argumentos)
    while pendientes:
        actual = pendientes.pop(0)
        if actual == "--all":
            opciones["todas"] = True
        elif actual == "--json":
            opciones["json"] = True
        elif actual in ("--since", "--project") and pendientes and not pendientes[0].startswith("--"):
            opciones["desde" if actual == "--since" else "proyecto"] = pendientes.pop(0)
        else:
            return None
    return opciones


def calcular_desde(texto, ahora):
    relativo = re.fullmatch(r"(\d+)d", texto)
    if relativo:
        return ahora - int(relativo.group(1)) * 86400
    try:
        return datetime.strptime(texto, "%Y-%m-%d").timestamp()
    except ValueError:
        return None


def vacio():
    return dict.fromkeys(CAMPOS, 0)


def sumar(destino, valores):
    destino["pedidos"] += 1
    for campo, valor in zip(CAMPOS[1:], valores):
        destino[campo] += valor


def agrupar(registros):
    director = {"modelos": {}, "total": vacio()}
    subagentes = {}
    total = {"modelos": {}, "total": vacio()}
    for registro in registros.values():
        if registro["rol"] == "director":
            grupos = [director, total]
        else:
            grupo = subagentes.setdefault(registro["rol"], {"modelos": {}, "total": vacio()})
            grupos = [grupo, total]
        for grupo in grupos:
            sumar(grupo["modelos"].setdefault(registro["modelo"], vacio()), registro["valores"])
            sumar(grupo["total"], registro["valores"])
    return director, dict(sorted(subagentes.items())), total


def miles(valor):
    return f"{valor:,}"


def tabla(grupo):
    filas = [ENCABEZADOS]
    for modelo in sorted(grupo["modelos"]):
        uso = grupo["modelos"][modelo]
        filas.append((modelo, *(miles(uso[campo]) for campo in CAMPOS)))
    filas.append(("total", *(miles(grupo["total"][campo]) for campo in CAMPOS)))
    anchos = [max(len(fila[i]) for fila in filas) for i in range(len(ENCABEZADOS))]
    lineas = []
    for fila in filas:
        celdas = [fila[0].ljust(anchos[0])] + [fila[i].rjust(anchos[i]) for i in range(1, len(fila))]
        lineas.append("  " + "  ".join(celdas))
    return lineas


def seccion(titulo, grupo, desconocidas=None):
    if grupo["modelos"]:
        return [titulo, *tabla(grupo), ""]
    if desconocidas:
        return [titulo, f"  {texto_de_formato_desconocido(desconocidas['falta'])}", ""]
    return [titulo, "  no usage", ""]


def desconocidas_del_grupo(resultado, rol=None):
    formato = resultado.get("formato")
    if not formato:
        return None
    return formato["total"] if rol is None else formato["por_rol"].get(rol)


def aviso_de_formato(resultado):
    formato = resultado.get("formato")
    if not formato:
        return []
    respuestas = formato["total"]["respuestas"]
    texto = texto_de_formato_desconocido(formato["total"]["falta"])
    return [f"Warning: {respuestas} {'response' if respuestas == 1 else 'responses'} with {texto}"]


def describir(resultado):
    cabecera = f"Token usage since {resultado['desde']} · {', '.join(resultado['cuentas'])}"
    if resultado["proyecto"]:
        cabecera += f" · project «{resultado['proyecto']}»"
    lineas = [cabecera, ""]
    lineas += seccion("director", resultado["director"], desconocidas_del_grupo(resultado, "director"))
    for tipo, grupo in resultado["subagentes"].items():
        label = "subagent" if tipo == TIPO_SIN_NOMBRE else tipo
        lineas += seccion(f"subagents · {label}", grupo, desconocidas_del_grupo(resultado, tipo))
    lineas += seccion("total", resultado["total"], desconocidas_del_grupo(resultado))
    lineas += aviso_de_formato(resultado)
    return "\n".join(lineas).rstrip("\n") + "\n"


def main(argv) -> int:
    argumentos = list(argv)
    if argumentos in (["-h"], ["--help"]):
        print(USO)
        return 0
    opciones = leer_argumentos(argumentos)
    ahora = time.time()
    desde = calcular_desde(opciones["desde"], ahora) if opciones else None
    if opciones is None or desde is None:
        print(f"orquesta tokens: {USO}", file=sys.stderr)
        return SALIDA_USO
    cuentas = cuentas_claude() if opciones["todas"] else [cuenta_actual()]
    registros = {}
    diagnostico = {}
    for cuenta in cuentas:
        for ruta, rol in listar_conversaciones(cuenta, opciones["proyecto"], desde):
            leer_respuestas(ruta, rol, desde, registros, diagnostico)
    director, subagentes, total = agrupar(registros)
    for rol in {anotada["rol"] for anotada in diagnostico.values()} - {"director"}:
        subagentes.setdefault(rol, {"modelos": {}, "total": vacio()})
    resultado = {
        "desde": datetime.fromtimestamp(desde).strftime("%Y-%m-%d"),
        "cuentas": [etiqueta_de(cuenta) for cuenta in cuentas],
        "proyecto": opciones["proyecto"],
        "director": director,
        "subagentes": dict(sorted(subagentes.items())),
        "total": total,
    }
    if diagnostico:
        roles = {anotada["rol"] for anotada in diagnostico.values()}
        resultado["formato"] = {
            "total": desconocidas_de(diagnostico),
            "por_rol": {rol: desconocidas_de(diagnostico, rol) for rol in sorted(roles)},
        }
    if opciones["json"]:
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(describir(resultado))
    return 0
