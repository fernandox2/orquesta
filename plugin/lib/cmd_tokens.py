import json
import os
import re
import statistics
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
    missing_cost_fields,
)

USO = "usage: orquesta tokens [--since 7d|YYYY-MM-DD] [--project <text>] [--all] [--sessions] [--json]"
SALIDA_USO = 64
DESDE_PREDETERMINADO = "7d"
CAMPOS = ("pedidos", "entrada", "cache_escrita", "cache_leida", "salida")
ENCABEZADOS = ("model", "requests", "input", "cache written", "cache read", "output")
SESSION_HEADERS = (
    "started", "account", "project", "API USD", "requests",
    "context p50", "first context", "compactions", "lines",
)
SESSION_ROWS = 10


def leer_argumentos(argumentos):
    opciones = {"desde": DESDE_PREDETERMINADO, "proyecto": None, "todas": False, "json": False, "sesiones": False}
    pendientes = list(argumentos)
    while pendientes:
        actual = pendientes.pop(0)
        if actual == "--all":
            opciones["todas"] = True
        elif actual == "--sessions":
            opciones["sesiones"] = True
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


def alinear(filas, izquierda=1):
    anchos = [max(len(fila[i]) for fila in filas) for i in range(len(filas[0]))]
    lineas = []
    for fila in filas:
        celdas = [
            fila[i].ljust(anchos[i]) if i < izquierda else fila[i].rjust(anchos[i])
            for i in range(len(fila))
        ]
        lineas.append("  " + "  ".join(celdas))
    return lineas


def tabla(grupo):
    filas = [ENCABEZADOS]
    for modelo in sorted(grupo["modelos"]):
        uso = grupo["modelos"][modelo]
        filas.append((modelo, *(miles(uso[campo]) for campo in CAMPOS)))
    filas.append(("total", *(miles(grupo["total"][campo]) for campo in CAMPOS)))
    return alinear(filas)


def project_label(cwd):
    if not cwd:
        return "unknown"
    path = cwd.replace("\\", "/").rstrip("/")
    worktree = re.search(r"([^/]+)/(?:\.claude/worktrees|\.worktrees)/([^/]+)", path)
    if worktree:
        return "/".join(worktree.groups())
    return path.rsplit("/", 1)[-1] or "unknown"


def session_row(ruta, cuenta, registros, sesion):
    requests = sorted(registros.values(), key=lambda registro: registro["momento"])
    contexts = [sum(registro["valores"][:3]) for registro in requests]
    cwds = [registro["cwd"] for registro in requests if registro["cwd"]]
    cost = sesion["cost"]
    complete = cost is not None and not missing_cost_fields(cost)
    return {
        "session": os.path.basename(ruta)[: -len(".jsonl")],
        "account": etiqueta_de(cuenta),
        "project": project_label(cwds[-1] if cwds else None),
        "started": datetime.fromtimestamp(requests[0]["momento"]).strftime("%Y-%m-%d"),
        "api_usd": cost["totalCostUSD"] if complete and not cost["hasUnknownModelCost"] else None,
        "requests": len(requests),
        "context_p50": statistics.median_low(contexts),
        "context_first": contexts[0],
        "compactions": sesion["compactions"],
        "lines_added": cost["totalLinesAdded"] if complete else None,
        "lines_removed": cost["totalLinesRemoved"] if complete else None,
    }


def collect_sessions(cuentas, proyecto, desde, diagnostico):
    por_sesion = {}
    for cuenta in cuentas:
        for ruta, rol in listar_conversaciones(cuenta, proyecto, desde):
            if rol != "director":
                continue
            registros = {}
            sesion = {"cost": None, "compactions": 0}
            leer_respuestas(ruta, rol, 0, registros, diagnostico, sesion)
            if not registros:
                continue
            fila = session_row(ruta, cuenta, registros, sesion)
            previa = por_sesion.get(fila["session"])
            if previa is None or fila["requests"] > previa["requests"]:
                por_sesion[fila["session"]] = fila
    return sorted(
        por_sesion.values(),
        key=lambda fila: (fila["api_usd"] is None, -(fila["api_usd"] or 0), -fila["requests"]),
    )


def session_cells(fila):
    if fila["lines_added"] is None:
        lines = "unknown"
    else:
        lines = f"+{miles(fila['lines_added'])} -{miles(fila['lines_removed'])}"
    return (
        fila["started"],
        fila["account"],
        fila["project"],
        "unknown" if fila["api_usd"] is None else f"{fila['api_usd']:,.2f}",
        miles(fila["requests"]),
        miles(fila["context_p50"]),
        miles(fila["context_first"]),
        miles(fila["compactions"]),
        lines,
    )


def describir_sesiones(resultado):
    cabecera = f"Director sessions since {resultado['since']} · {', '.join(resultado['accounts'])}"
    if resultado["project"]:
        cabecera += f" · project «{resultado['project']}»"
    sesiones = resultado["sessions"]
    lineas = [cabecera, ""]
    if sesiones:
        filas = [SESSION_HEADERS] + [session_cells(fila) for fila in sesiones[:SESSION_ROWS]]
        lineas += alinear(filas, izquierda=3)
    else:
        lineas.append("  no sessions")
    resumen = f"{len(sesiones)} {'session' if len(sesiones) == 1 else 'sessions'}"
    if len(sesiones) > SESSION_ROWS:
        resumen += " · --json lists all"
    lineas += ["", resumen]
    formato = resultado.get("unknown_format")
    if formato:
        lineas.append(aviso_de_formato(formato["responses"], formato["missing"]))
    return "\n".join(lineas) + "\n"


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


def aviso_de_formato(respuestas, falta):
    texto = texto_de_formato_desconocido(falta)
    return f"Warning: {respuestas} {'response' if respuestas == 1 else 'responses'} with {texto}"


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
    total = desconocidas_del_grupo(resultado)
    if total:
        lineas.append(aviso_de_formato(total["respuestas"], total["falta"]))
    return "\n".join(lineas).rstrip("\n") + "\n"


def report_sessions(opciones, cuentas, desde):
    diagnostico = {}
    resultado = {
        "since": datetime.fromtimestamp(desde).strftime("%Y-%m-%d"),
        "accounts": [etiqueta_de(cuenta) for cuenta in cuentas],
        "project": opciones["proyecto"],
        "sessions": collect_sessions(cuentas, opciones["proyecto"], desde, diagnostico),
    }
    if diagnostico:
        desconocidas = desconocidas_de(diagnostico)
        resultado["unknown_format"] = {"responses": desconocidas["respuestas"], "missing": desconocidas["falta"]}
    if opciones["json"]:
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(describir_sesiones(resultado))
    return 0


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
    if opciones["sesiones"]:
        return report_sessions(opciones, cuentas, desde)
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
