#!/usr/bin/env python3
import json
import os
import statistics
import sys

ARMAS = (("with", "con"), ("without", "sin"))


def cargar(ruta):
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def corridas(caso, brazo):
    return (caso.get("arms") or {}).get(brazo) or []


def es_indicador_definicion(grader):
    config = grader.get("config") or {}
    arm = config.get("arm")
    if arm == "with-only":
        return True
    return grader.get("type") == "tool_used" and config.get("tool") == "Skill" and arm != "both"


def indicadores(caso):
    nombres = set()
    for g in caso.get("graders") or []:
        if es_indicador_definicion(g):
            nombres.add(g.get("name"))
    for brazo, _ in ARMAS:
        for c in corridas(caso, brazo):
            for g in c.get("graders") or []:
                if g.get("withOnly") or g.get("scored") is False:
                    nombres.add(g.get("name"))
    return nombres


def nombres_definidos(caso):
    return [g.get("name") for g in caso.get("graders") or []]


def comunes(caso):
    todos = nombres_definidos(caso)
    if not todos:
        for brazo, _ in ARMAS:
            for c in corridas(caso, brazo):
                for g in c.get("graders") or []:
                    if g.get("name") not in todos:
                        todos.append(g.get("name"))
    ind = indicadores(caso)
    puntuan = [n for n in todos if n not in ind]
    return puntuan or todos


def resultado(corrida, nombres):
    graders = corrida.get("graders") or []
    if not graders:
        return 0, len(nombres) if nombres is not None else 0, True
    if nombres is not None:
        graders = [g for g in graders if g.get("name") in nombres]
    return sum(1 for g in graders if g.get("passed")), len(graders), False


def fraccion(corrida, nombres=None):
    ok, total, _ = resultado(corrida, nombres)
    return ok / total if total else 0.0


def fracciones(caso, brazo, nombres=None):
    return [fraccion(c, nombres) for c in corridas(caso, brazo)]


def media(valores):
    return sum(valores) / len(valores) if valores else None


def pct(valor):
    return "-" if valor is None else "%.0f %%" % (valor * 100)


def rango(valores):
    if len(valores) < 2:
        return ""
    return " (%.0f-%.0f)" % (min(valores) * 100, max(valores) * 100)


def celda_brazo(valores):
    if not valores:
        return "-"
    return pct(media(valores)) + rango(valores)


def por_corrida(caso, brazo, nombres):
    partes = []
    for c in corridas(caso, brazo):
        ok, total, vacia = resultado(c, nombres)
        partes.append("%d/%d%s" % (ok, total, "*" if vacia else ""))
    return ", ".join(partes) if partes else "-"


def delta(con, sin):
    if con is None or sin is None:
        return "-"
    return "%+.0f pp" % ((con - sin) * 100)


def costo(corrida):
    return corrida.get("costUsd") or 0


def costo_caso(caso):
    return sum(costo(c) for brazo, _ in ARMAS for c in corridas(caso, brazo))


def aprobados(caso, brazo):
    cuenta = {}
    orden = []
    for c in corridas(caso, brazo):
        for g in c.get("graders") or []:
            nombre = g.get("name")
            if nombre not in cuenta:
                cuenta[nombre] = {"ok": 0, "total": 0}
                orden.append(nombre)
            cuenta[nombre]["total"] += 1
            if g.get("passed"):
                cuenta[nombre]["ok"] += 1
    return cuenta, orden


def graders_de(caso):
    nombres = nombres_definidos(caso)
    for brazo, _ in ARMAS:
        _, orden = aprobados(caso, brazo)
        for n in orden:
            if n not in nombres:
                nombres.append(n)
    return nombres


def fraccion_texto(cuenta, nombre):
    dato = cuenta.get(nombre)
    if not dato:
        return "-"
    return "%d/%d" % (dato["ok"], dato["total"])


def tasa(cuenta, nombre):
    dato = cuenta.get(nombre)
    if not dato or not dato["total"]:
        return None
    return dato["ok"] / dato["total"]


def contexto_inicial(ruta):
    if not ruta or not os.path.isfile(ruta):
        return None
    try:
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                try:
                    d = json.loads(linea)
                except ValueError:
                    continue
                if d.get("type") != "assistant":
                    continue
                uso = (d.get("message") or {}).get("usage") or {}
                return sum(
                    uso.get(k) or 0
                    for k in (
                        "input_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                    )
                )
    except OSError:
        return None
    return None


def contextos(caso, brazo):
    valores = [
        c["contextoInicial"] if c.get("contextoInicial") is not None else contexto_inicial(c.get("tracePath"))
        for c in corridas(caso, brazo)
    ]
    return [v for v in valores if v is not None]


def indexar(datos):
    return {c.get("name"): c for c in datos.get("cases") or []}


def tabla(encabezado, filas):
    salida = ["| " + " | ".join(encabezado) + " |"]
    salida.append("|" + "|".join("---" for _ in encabezado) + "|")
    for fila in filas:
        salida.append("| " + " | ".join(str(x) for x in fila) + " |")
    return salida


def resumen_casos(datos):
    filas = []
    for caso in datos.get("cases") or []:
        puntuan = set(comunes(caso))
        con = fracciones(caso, "with", puntuan)
        sin = fracciones(caso, "without", puntuan)
        filas.append(
            [
                caso.get("name"),
                celda_brazo(con),
                celda_brazo(sin),
                delta(media(con), media(sin)),
                "con %s; sin %s" % (por_corrida(caso, "with", puntuan), por_corrida(caso, "without", puntuan)),
                "%.2f USD" % costo_caso(caso),
            ]
        )
    return tabla(
        ["Caso", "Con plugin", "Sin plugin", "Δ", "Aprobados por corrida", "Costo"], filas
    )


def resumen_graders(datos):
    filas = []
    for caso in datos.get("cases") or []:
        con, _ = aprobados(caso, "with")
        sin, _ = aprobados(caso, "without")
        ind = indicadores(caso)
        for nombre in graders_de(caso):
            etiqueta = " (indicador)" if nombre in ind else ""
            filas.append(
                [caso.get("name"), nombre + etiqueta, fraccion_texto(con, nombre), fraccion_texto(sin, nombre)]
            )
    return tabla(["Caso", "Grader", "Con plugin", "Sin plugin"], filas)


def resumen_contexto(datos):
    filas = []
    for caso in datos.get("cases") or []:
        con = contextos(caso, "with")
        sin = contextos(caso, "without")
        if not con and not sin:
            continue
        m_con = statistics.median(con) if con else None
        m_sin = statistics.median(sin) if sin else None
        dif = "-" if m_con is None or m_sin is None else "%+.0f" % (m_con - m_sin)
        filas.append(
            [
                caso.get("name"),
                "-" if m_con is None else "%.0f" % m_con,
                "-" if m_sin is None else "%.0f" % m_sin,
                dif,
            ]
        )
    if not filas:
        return None
    return tabla(["Caso", "Con plugin (mediana)", "Sin plugin (mediana)", "Diferencia"], filas)


def marca(antes, despues):
    if antes is None or despues is None:
        return ""
    return "peor" if despues < antes - 1e-9 else ""


def comparar_casos(base, nuevo):
    a = indexar(base)
    b = indexar(nuevo)
    filas = []
    for nombre in b:
        if nombre not in a:
            continue
        antes = media(fracciones(a[nombre], "with"))
        despues = media(fracciones(b[nombre], "with"))
        filas.append([nombre, pct(antes), pct(despues), delta(despues, antes), marca(antes, despues)])
    return tabla(["Caso", "Antes (con plugin)", "Después (con plugin)", "Cambio", ""], filas)


def comparar_graders(base, nuevo):
    a = indexar(base)
    b = indexar(nuevo)
    filas = []
    for nombre in b:
        if nombre not in a:
            continue
        antes, _ = aprobados(a[nombre], "with")
        despues, _ = aprobados(b[nombre], "with")
        todos = graders_de(b[nombre])
        for g in graders_de(a[nombre]):
            if g not in todos:
                todos.append(g)
        for g in todos:
            filas.append(
                [
                    nombre,
                    g,
                    fraccion_texto(antes, g),
                    fraccion_texto(despues, g),
                    marca(tasa(antes, g), tasa(despues, g)),
                ]
            )
    return tabla(["Caso", "Grader", "Antes (con plugin)", "Después (con plugin)", ""], filas)


def totales(datos):
    total = 0.0
    errores = []
    vacias = []
    for caso in datos.get("cases") or []:
        for brazo, etiqueta in ARMAS:
            for i, c in enumerate(corridas(caso, brazo), 1):
                total += costo(c)
                donde = "%s (%s, corrida %d)" % (caso.get("name"), etiqueta, i)
                if c.get("error"):
                    errores.append("%s: %s" % (donde, c["error"]))
                if not c.get("graders"):
                    vacias.append(donde)
    return total, errores, vacias


def seccion(titulo, lineas):
    return ["", "## " + titulo, ""] + lineas


FAMILIAS = (("Opus", "opus"), ("Sonnet", "sonnet"), ("Haiku", "haiku"))


def paso(corrida):
    score = corrida.get("score")
    if score is not None:
        return score == 1
    graders = corrida.get("graders") or []
    return bool(graders) and all(g.get("passed") for g in graders)


def costo_sin_juez(corrida):
    return costo(corrida) - (corrida.get("judgeCostUsd") or 0)


def miles_de_tokens(corrida, familia):
    uso = corrida.get("modelUsage")
    if not isinstance(uso, dict):
        return None
    total = 0
    for modelo, datos in uso.items():
        if familia in str(modelo).lower() and isinstance(datos, dict):
            total += sum(
                datos.get(k) or 0
                for k in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
            )
    return total / 1000.0


def con_rango(valores, formato):
    if not valores:
        return "—"
    texto = formato % media(valores)
    if len(valores) > 1:
        texto += " (" + formato % min(valores) + "–" + formato % max(valores) + ")"
    return texto


def medias_de_caso(caso, brazo):
    runs = corridas(caso, brazo)
    columnas = {
        "costo": [costo_sin_juez(c) for c in runs],
        "duracion": [c["durationSeconds"] for c in runs if c.get("durationSeconds") is not None],
    }
    for etiqueta, familia in FAMILIAS:
        columnas[etiqueta] = [v for v in (miles_de_tokens(c, familia) for c in runs) if v is not None]
    return runs, columnas


def es_de_ahorro(caso):
    return str(caso.get("name") or "").startswith("ahorro-")


def resumen_ahorro(datos):
    casos = [c for c in datos.get("cases") or [] if es_de_ahorro(c)]
    if not casos:
        return None
    encabezado = ["Caso", "Brazo", "Pasan", "Costo USD", "Duración s", "Opus", "Sonnet", "Haiku"]
    filas = []
    suma = {}
    for brazo, _ in ARMAS:
        suma[brazo] = {"pasan": 0, "total": 0, "costo": 0.0, "duracion": 0.0, "tokens": {}}
    completos = [c for c in casos if corridas(c, "with") and corridas(c, "without")]
    sumados = completos or casos
    excluidos = [c.get("name") for c in casos if c not in sumados]
    for caso in casos:
        for brazo, etiqueta in ARMAS:
            runs, col = medias_de_caso(caso, brazo)
            if not runs:
                continue
            pasan = sum(1 for c in runs if paso(c))
            filas.append(
                [
                    caso.get("name"),
                    etiqueta + " plugin",
                    "%d/%d" % (pasan, len(runs)),
                    con_rango(col["costo"], "%.2f"),
                    con_rango(col["duracion"], "%.0f"),
                ]
                + [con_rango(col[e], "%.0f") for e, _ in FAMILIAS]
            )
            if caso not in sumados:
                continue
            s = suma[brazo]
            s["pasan"] += pasan
            s["total"] += len(runs)
            s["costo"] += media(col["costo"]) or 0.0
            s["duracion"] += media(col["duracion"]) or 0.0
            for e, _ in FAMILIAS:
                if col[e]:
                    s["tokens"][e] = s["tokens"].get(e, 0.0) + media(col[e])
    for brazo, etiqueta in ARMAS:
        s = suma[brazo]
        if not s["total"]:
            continue
        filas.append(
            [
                "**Total**",
                etiqueta + " plugin",
                "%d/%d" % (s["pasan"], s["total"]),
                "%.2f" % s["costo"],
                "%.0f" % s["duracion"],
            ]
            + ["%.0f" % s["tokens"][e] if e in s["tokens"] else "—" for e, _ in FAMILIAS]
        )
    salida = tabla(encabezado, filas)
    salida += [
        "",
        "Costo sin el juez, duración y miles de tokens por familia: media por corrida y, entre paréntesis, "
        "mínimo–máximo. El total suma las medias de los casos.",
    ]
    if excluidos:
        salida += [
            "",
            "Fuera del total y de la variación, por tener corridas en un solo brazo: %s." % ", ".join(excluidos),
        ]
    con, sin = suma["with"], suma["without"]
    if con["total"] and sin["total"]:
        salida += [
            "",
            "Con plugin frente a sin plugin: costo %s, duración %s."
            % (variacion(con["costo"], sin["costo"]), variacion(con["duracion"], sin["duracion"])),
        ]
    return salida


def variacion(con, sin):
    if not sin:
        return "—"
    return "%+.0f %%" % ((con - sin) / sin * 100)


def resumen_idioma(datos):
    filas = []
    totals = {}
    for caso in datos.get("cases") or []:
        nombres = [n for n in graders_de(caso) if str(n).startswith("idioma-")]
        if not nombres:
            continue
        cuenta, _ = aprobados(caso, "with")
        for i, nombre in enumerate(nombres):
            filas.append([caso.get("name") if i == 0 else "", nombre, fraccion_texto(cuenta, nombre)])
            if nombre in cuenta:
                total = totals.setdefault(nombre, {"ok": 0, "total": 0})
                total["ok"] += cuenta[nombre]["ok"]
                total["total"] += cuenta[nombre]["total"]
    if not filas:
        return None
    filas += [["**Total**", nombre, fraccion_texto(totals, nombre)] for nombre in totals]
    return tabla(["Caso", "Grader", "Pasan (con plugin)"], filas)


def secciones_nuevas(ruta, datos, con_nombre):
    sufijo = ": " + os.path.basename(ruta) if con_nombre else ""
    salida = []
    ahorro = resumen_ahorro(datos)
    if ahorro:
        salida += seccion("Ahorro" + sufijo, ahorro)
    idioma = resumen_idioma(datos)
    if idioma:
        salida += seccion("Idioma" + sufijo, idioma)
    return salida


def imprimir(ruta, datos, base=None, ruta_base=None):
    salida = ["# Resumen de evals: " + os.path.basename(ruta)]
    salida += [
        "",
        "La fracción por caso y la Δ usan solo los graders que puntúan en los dos brazos; "
        "los indicadores quedan fuera. Una corrida sin graders cuenta como 0 y lleva `*`.",
    ]
    salida += seccion("Por caso", resumen_casos(datos))
    salida += seccion("Por grader", resumen_graders(datos))
    ctx = resumen_contexto(datos)
    if ctx:
        salida += seccion("Contexto de la primera llamada (tokens)", ctx)
    if base is not None:
        salida += seccion(
            "Por caso, antes y después (todos los graders del brazo con plugin)", comparar_casos(base, datos)
        )
        salida += seccion("Por grader, antes y después", comparar_graders(base, datos))
    total, errores, vacias = totales(datos)
    salida += seccion(
        "Totales",
        [
            "- Costo total: %.2f USD" % total,
            "- Corridas con error: %d" % len(errores),
        ]
        + ["  - " + e for e in errores]
        + ["- Corridas sin graders (cuentan como 0): %d" % len(vacias)]
        + ["  - " + e for e in vacias],
    )
    if base is not None:
        salida += secciones_nuevas(ruta_base, base, True)
    salida += secciones_nuevas(ruta, datos, base is not None)
    print("\n".join(salida))


def main(argv):
    if len(argv) not in (2, 3):
        sys.stderr.write("uso: resumen.py <base.json> [<despues.json>]\n")
        return 2
    try:
        base = cargar(argv[1])
        nuevo = cargar(argv[2]) if len(argv) == 3 else None
    except (OSError, ValueError) as e:
        sys.stderr.write("no se pudo leer el JSON: %s\n" % e)
        return 1
    if nuevo is None:
        imprimir(argv[1], base)
    else:
        imprimir(argv[2], nuevo, base, argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
