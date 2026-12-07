import json
import os
import re
import shlex
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime

import orquesta_registro as registro_lib
from cmd_formats import unknown_format
from orquesta_platform import IS_WINDOWS, native_path, same_path, which
from orquesta_transcripciones import cuentas_claude, desconocidas_de, leer_respuestas, listar_conversaciones, marca_de_tiempo

USO = (
    "usage: orquesta metrics verify -- <command> [args...]\n"
    "       orquesta metrics close --class <class> --implementer codex|sonnet|director "
    "[--rounds N] [--findings N] [--reviewer-findings N]\n"
    "                              [--winner codex|sonnet|tie --sonnet-findings N --codex-findings N] [--no-ci]\n"
    "       orquesta metrics report [--since 30d|YYYY-MM-DD] [--json]"
)
SALIDA_USO = 64
SALIDA_SIN_EJECUTAR = 127
LIMITE_DE_COMANDO = 300
CLASES = ("mecanico", "normal", "dificil")
ALIAS_DE_CLASE = {"mecánico": "mecanico", "difícil": "dificil", "mechanical": "mecanico", "hard": "dificil"}
CLASS_LABELS = {"mecanico": "mechanical", "normal": "normal", "dificil": "hard"}
IMPLEMENTADORES = ("codex", "sonnet", "director")
GANADORES = ("codex", "sonnet", "empate")
AGENTES_IMPLEMENTADORES = ("orquesta:implementer", "implementer", "orquesta:implementador", "implementador")
FALLAS_DE_CI = {"failure", "cancelled", "timed_out", "action_required", "startup_failure"}
SEGUNDOS_DE_ESPERA_DE_GH = 60
DESDE_PREDETERMINADO = "30d"
DIAS_PREVIOS_AL_CIERRE = 14
SEGUNDOS_POR_DIA = 86400
MUESTRA_MINIMA = 5
VENTANAS_SEMANALES = 4
ETIQUETAS_DE_VENTANA = {300: "5h", 10080: "7d"}
SIN_DATO = "—"


def avisar(texto):
    print(f"orquesta metrics: {texto}", file=sys.stderr)


def leer_opciones(argumentos, con_valor, banderas):
    opciones = dict.fromkeys(con_valor)
    opciones.update(dict.fromkeys(banderas, False))
    pendientes = list(argumentos)
    while pendientes:
        actual = pendientes.pop(0)
        nombre = actual[2:] if actual.startswith("--") else None
        if nombre in banderas:
            opciones[nombre] = True
        elif nombre in con_valor and pendientes:
            opciones[nombre] = pendientes.pop(0)
        else:
            return None
    return opciones


def entero_opcional(texto):
    if texto is None:
        return None
    if not texto.isdigit():
        raise ValueError(texto)
    return int(texto)


def invalid_arguments():
    avisar("invalid arguments")
    print(USO, file=sys.stderr)
    return SALIDA_USO


def class_label(clase):
    return CLASS_LABELS.get(clase, clase)


def winner_label(ganador):
    return "tie" if ganador == "empate" else ganador


def same_logged_path(path, expected):
    return isinstance(path, str) and bool(path) and (
        path == expected or same_path(native_path(path), native_path(expected))
    )


def path_key(path):
    return os.path.normcase(os.path.realpath(native_path(path))) if isinstance(path, str) and path else path


def verificar(argumentos):
    if not argumentos or argumentos[0] != "--" or len(argumentos) < 2:
        return invalid_arguments()
    comando = argumentos[1:]
    identidad = registro_lib.identidad()
    if identidad is None:
        avisar("running outside a Git repository without recording metrics")
    inicio = time.monotonic()
    programa = native_path(comando[0])
    if IS_WINDOWS and programa.lower() == "npm":
        programa = "npm.cmd"
    executable = which(programa)
    if not executable:
        avisar(f"could not run {comando[0]}: executable not found")
        codigo = SALIDA_SIN_EJECUTAR
    else:
        try:
            codigo = subprocess.run([executable, *comando[1:]], shell=False).returncode
        except OSError as error:
            avisar(f"could not run {comando[0]}: {error.strerror or error}")
            codigo = SALIDA_SIN_EJECUTAR
    segundos = round(time.monotonic() - inicio, 1)
    if identidad is not None:
        texto = shlex.join(comando)[:LIMITE_DE_COMANDO]
        registro_lib.registrar(
            "verificacion",
            {
                "comando": texto,
                "codigo": codigo,
                "ok": codigo == 0,
                "segundos": segundos,
                "intento": 1 + verificaciones_previas(identidad, texto),
            },
            identidad,
        )
    return codigo if codigo >= 0 else 128 - codigo


def verificaciones_previas(identidad, comando):
    return sum(
        1
        for evento in registro_lib.leer_lineas(registro_lib.METRICAS)
        if evento.get("evento") == "verificacion"
        and same_logged_path(evento.get("tarea"), identidad["tarea"])
        and same_logged_path(evento.get("worktree"), identidad["worktree"])
        and evento.get("comando") == comando
    )


def rondas_de_codex(identidad):
    corridas = sum(
        1
        for evento in registro_lib.leer_lineas(registro_lib.METRICAS)
        if evento.get("evento") == "codex"
        and same_logged_path(evento.get("tarea"), identidad["tarea"])
        and same_logged_path(evento.get("worktree"), identidad["tarea"])
    )
    return max(0, corridas - 1)


def borrar_aparte(identidad):
    aparte = registro_lib.ruta_aparte(identidad["tarea"])
    if not os.path.isdir(aparte):
        return
    base = identidad["tarea"] if os.path.isdir(identidad["tarea"]) else identidad["repo"]
    registro_lib.git(["worktree", "unlock", aparte], base)
    if registro_lib.git(["worktree", "remove", "--force", aparte], base) is None:
        avisar(f"could not remove the separate worktree {aparte}")


def bajar_comparaciones_pendientes():
    actual = registro_lib.config_value("orquesta.compare", args=("--global",))
    if actual and actual.isdigit() and int(actual) > 0:
        clave = registro_lib.config_key_in_use("orquesta.compare", args=("--global",))
        registro_lib.git(["config", "--global", clave, str(int(actual) - 1)])


def consultar_gh(argumentos, directorio):
    gh = which("gh")
    if not gh:
        return None
    try:
        resultado = subprocess.run(
            [gh, *argumentos],
            cwd=directorio,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=SEGUNDOS_DE_ESPERA_DE_GH,
        )
        if resultado.returncode != 0:
            return None
        return json.loads(resultado.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def pr_de_la_tarea(tarea):
    respuesta = consultar_gh(["pr", "view", "--json", "number,url"], tarea)
    if isinstance(respuesta, dict) and respuesta.get("number") is not None:
        return {"numero": respuesta["number"], "url": respuesta.get("url")}
    return None


def ci_del_primer_intento(rama, tarea):
    if not rama:
        return None
    corridas = consultar_gh(
        [
            "run", "list", "--branch", rama, "--limit", "100",
            "--json", "headSha,conclusion,status,createdAt",
        ],
        tarea,
    )
    if not isinstance(corridas, list):
        return None
    terminadas = [
        corrida
        for corrida in corridas
        if isinstance(corrida, dict) and corrida.get("status") == "completed" and corrida.get("headSha")
    ]
    if not terminadas:
        return None
    primera = min(terminadas, key=lambda corrida: corrida.get("createdAt") or "")["headSha"]
    conclusiones = {c.get("conclusion") for c in terminadas if c["headSha"] == primera}
    if conclusiones & FALLAS_DE_CI:
        return False
    return True if "success" in conclusiones else None


def validar_cierre(opciones):
    clase = ALIAS_DE_CLASE.get(opciones["class"], opciones["class"])
    ganador = "empate" if opciones["winner"] == "tie" else opciones["winner"]
    hallazgos_de_brazos = (opciones["sonnet-findings"], opciones["codex-findings"])
    if clase not in CLASES or opciones["implementer"] not in IMPLEMENTADORES:
        return None
    if ganador is not None and (ganador not in GANADORES or None in hallazgos_de_brazos):
        return None
    if ganador is None and any(valor is not None for valor in hallazgos_de_brazos):
        return None
    comparacion = None
    if ganador is not None:
        comparacion = {
            "ganador": ganador,
            "hallazgos_sonnet": entero_opcional(opciones["sonnet-findings"]),
            "hallazgos_codex": entero_opcional(opciones["codex-findings"]),
        }
    return {
        "clase": clase,
        "implementador": opciones["implementer"],
        "rondas": entero_opcional(opciones["rounds"]),
        "hallazgos": entero_opcional(opciones["findings"]),
        "hallazgos_revisor": entero_opcional(opciones["reviewer-findings"]),
        "comparacion": comparacion,
    }


def resumen_de_cierre(identidad, datos):
    pr = f"#{datos['pr']['numero']}" if datos["pr"] else SIN_DATO
    ci = {True: "green", False: "failed", None: SIN_DATO}[datos["ci_primer_intento"]]
    rondas = SIN_DATO if datos["rondas"] is None else datos["rondas"]
    hallazgos = SIN_DATO if datos["hallazgos"] is None else datos["hallazgos"]
    hallazgos_revisor = SIN_DATO if datos["hallazgos_revisor"] is None else datos["hallazgos_revisor"]
    resumen = (
        f"Closure recorded: {os.path.basename(identidad['tarea'])} · class {class_label(datos['clase'])} · "
        f"{datos['implementador']} · rounds {rondas} · findings {hallazgos} · "
        f"reviewer findings {hallazgos_revisor} · PR {pr} · CI on first attempt {ci}"
    )
    if datos["comparacion"]:
        resumen += f" · comparison winner {winner_label(datos['comparacion']['ganador'])}"
    return resumen


def cerrar(argumentos):
    opciones = leer_opciones(
        argumentos,
        (
            "class", "implementer", "rounds", "findings", "reviewer-findings",
            "winner", "sonnet-findings", "codex-findings",
        ),
        ("no-ci",),
    )
    try:
        datos = validar_cierre(opciones) if opciones and opciones["class"] else None
    except ValueError:
        datos = None
    if datos is None:
        return invalid_arguments()
    identidad = registro_lib.identidad()
    if identidad is None:
        avisar("run this command inside a Git repository")
        return 1
    if datos["rondas"] is None and datos["implementador"] == "codex":
        datos["rondas"] = rondas_de_codex(identidad)
    borrar_aparte(identidad)
    if datos["comparacion"]:
        bajar_comparaciones_pendientes()
    datos["pr"] = None
    datos["ci_primer_intento"] = None
    if not opciones["no-ci"]:
        datos["pr"] = pr_de_la_tarea(identidad["tarea"])
        datos["ci_primer_intento"] = ci_del_primer_intento(identidad["rama"], identidad["tarea"])
    registro_lib.registrar("cierre", datos, identidad)
    print(resumen_de_cierre(identidad, datos))
    return 0


def calcular_desde(texto, ahora):
    relativo = re.fullmatch(r"(\d+)d", texto)
    if relativo:
        return ahora - int(relativo.group(1)) * SEGUNDOS_POR_DIA
    try:
        return datetime.strptime(texto, "%Y-%m-%d").timestamp()
    except ValueError:
        return None


def cifra(valor):
    return valor if isinstance(valor, (int, float)) and not isinstance(valor, bool) else 0


def valores_conocidos(valores):
    return [valor for valor in valores if valor is not None]


def mediana(valores):
    if not valores:
        return None
    valor = round(statistics.median(valores), 1)
    return int(valor) if valor == int(valor) else valor


def promedio(valores):
    return round(sum(valores) / len(valores), 1) if valores else None


def porcentaje(booleanos):
    return round(100 * sum(booleanos) / len(booleanos)) if booleanos else None


def medida(valor, n):
    return {"valor": valor, "n": n, "muestra_chica": n < MUESTRA_MINIMA}


def uso_vacio():
    return {"pedidos": 0, "nuevos": 0, "cache": 0}


def sumar_uso(destino, valores):
    entrada, escrita, leida, salida = valores
    destino["pedidos"] += 1
    destino["nuevos"] += entrada + escrita + salida
    destino["cache"] += leida


def rol_de_respuesta(rol):
    if rol == "director":
        return "director"
    return "implementador" if rol in AGENTES_IMPLEMENTADORES else "otros"


def uso_de_claude_por_tarea(cierres, diagnostico):
    tareas = {cierre["tarea"] for cierre in cierres}
    desde = min(cierre["_t"] for cierre in cierres) - DIAS_PREVIOS_AL_CIERRE * SEGUNDOS_POR_DIA
    registros = {}
    for cuenta in cuentas_claude():
        for ruta, rol in listar_conversaciones(cuenta, None, desde):
            leer_respuestas(ruta, rol, desde, registros, diagnostico)
    tareas_por_cwd = {}
    uso = {id(cierre): vacio_de_claude() for cierre in cierres}
    por_tarea = defaultdict(list)
    for cierre in cierres:
        por_tarea[cierre["tarea"]].append(cierre)

    def cierres_de(cwd, momento):
        if not cwd:
            return []
        if cwd not in tareas_por_cwd:
            tareas_por_cwd[cwd] = tareas_que_contienen(cwd, tareas)
        return [
            cierre
            for tarea in tareas_por_cwd[cwd]
            for cierre in por_tarea[tarea]
            if cierre["_t"] - DIAS_PREVIOS_AL_CIERRE * SEGUNDOS_POR_DIA <= momento <= cierre["_t"]
        ]

    for registro in registros.values():
        for cierre in cierres_de(registro["cwd"], registro["momento"]):
            acumular_respuesta(uso[id(cierre)], registro)
    for anotada in diagnostico.values():
        for cierre in cierres_de(anotada["cwd"], anotada["momento"]):
            anotar_uso_desconocido(uso[id(cierre)], anotada)
    return uso


def vacio_de_claude():
    return {
        "director": uso_vacio(),
        "implementador": uso_vacio(),
        "otros": uso_vacio(),
        "total": uso_vacio(),
        "implementador_primera": None,
        "implementador_ultima": None,
    }


def tareas_que_contienen(cwd, tareas):
    path = path_key(cwd)
    contenidas = []
    for tarea in tareas:
        root = path_key(tarea)
        try:
            parent = os.path.commonpath((path, root))
        except ValueError:
            continue
        if parent and same_path(parent, root):
            contenidas.append(tarea)
    return contenidas


def acumular_respuesta(uso, registro):
    rol = rol_de_respuesta(registro["rol"])
    sumar_uso(uso[rol], registro["valores"])
    sumar_uso(uso["total"], registro["valores"])
    if rol == "implementador":
        momento = registro["momento"]
        uso["implementador_primera"] = min(uso["implementador_primera"] or momento, momento)
        uso["implementador_ultima"] = max(uso["implementador_ultima"] or momento, momento)


def anotar_uso_desconocido(uso, anotada):
    formato = uso.setdefault("formato", {"respuestas": 0, "falta": []})
    formato["respuestas"] += 1
    formato["falta"] = registro_lib.unir_faltas(formato["falta"], anotada["falta"])


def claude_conocido(tarea):
    return "formato" not in tarea["claude"]


def sin_tokens_por_formato(evento):
    return "tokens" in evento and evento["tokens"] is None


def tokens_nuevos_de_codex(evento):
    tokens = evento.get("tokens") if isinstance(evento.get("tokens"), dict) else {}
    return cifra(tokens.get("entrada")) - cifra(tokens.get("cache")) + cifra(tokens.get("salida"))


def consumo_de_cuota(evento):
    antes = {
        ventana.get("minutos"): ventana
        for ventana in evento.get("cuota_antes") or []
        if isinstance(ventana, dict)
    }
    consumo = {}
    for ventana in evento.get("cuota_despues") or []:
        if not isinstance(ventana, dict):
            continue
        usado = cifra(ventana.get("usado"))
        previa = antes.get(ventana.get("minutos"))
        if previa and previa.get("reinicia") == ventana.get("reinicia"):
            usado -= cifra(previa.get("usado"))
        consumo[ventana.get("minutos")] = max(0, usado)
    return consumo


def resumir_codex(eventos):
    cuota = defaultdict(float)
    for evento in eventos:
        for minutos, consumido in consumo_de_cuota(evento).items():
            cuota[minutos] += consumido
    con_tokens = [evento for evento in eventos if not sin_tokens_por_formato(evento)]
    return {
        "corridas": len(eventos),
        "tokens_nuevos": None if eventos and not con_tokens else sum(tokens_nuevos_de_codex(e) for e in con_tokens),
        "segundos": sum(cifra(evento.get("segundos")) for evento in eventos),
        "cuota": {minutos: round(valor, 1) for minutos, valor in sorted(cuota.items())},
    }


def verificacion_al_primer_intento(eventos, worktree):
    primeras = [
        evento
        for evento in eventos
        if evento.get("evento") == "verificacion"
        and same_logged_path(evento.get("worktree"), worktree)
        and evento.get("intento") == 1
    ]
    return all(evento.get("ok") is True for evento in primeras) if primeras else None


def armar_tarea(cierre, eventos, uso_de_claude):
    tarea = cierre["tarea"]
    aparte = registro_lib.ruta_aparte(tarea)
    codex = [evento for evento in eventos if evento.get("evento") == "codex"]
    de_la_tarea = [e for e in codex if same_logged_path(e.get("worktree"), tarea)]
    del_aparte = [e for e in codex if same_logged_path(e.get("worktree"), aparte)]
    revisiones = [e for e in eventos if e.get("evento") == "revision"]
    resumen = {
        "tarea": tarea,
        "nombre": os.path.basename(tarea),
        "cierre": cierre.get("ts"),
        "clase": cierre.get("clase"),
        "implementador": cierre.get("implementador"),
        "rondas": cierre.get("rondas"),
        "hallazgos": cierre.get("hallazgos"),
        "hallazgos_revisor": cierre.get("hallazgos_revisor"),
        "comparacion": cierre.get("comparacion"),
        "ci_primer_intento": cierre.get("ci_primer_intento"),
        "pr": cierre.get("pr"),
        "claude": uso_de_claude,
        "codex": {
            "tarea": resumir_codex(de_la_tarea),
            "aparte": resumir_codex(del_aparte),
            "revision": resumir_codex(revisiones),
        },
        "verificacion_primer_intento": {
            "tarea": verificacion_al_primer_intento(eventos, tarea),
            "aparte": verificacion_al_primer_intento(eventos, aparte),
        },
    }
    sin_tokens = [evento for evento in [*de_la_tarea, *del_aparte, *revisiones] if sin_tokens_por_formato(evento)]
    if sin_tokens:
        resumen["formato"] = {"corridas": len(sin_tokens), "falta": faltas_de_eventos(sin_tokens)}
    return resumen


def eventos_por_tarea(eventos):
    agrupados = defaultdict(list)
    for evento in eventos:
        if evento.get("evento") != "cierre":
            agrupados[path_key(evento.get("tarea"))].append(evento)
    return agrupados


def cargar_eventos():
    eventos = []
    for evento in registro_lib.leer_lineas(registro_lib.METRICAS):
        momento = marca_de_tiempo(evento.get("ts"))
        if momento is not None:
            eventos.append({**evento, "_t": momento})
    return eventos


def armar_tareas(eventos, desde, diagnostico):
    cierres = sorted((e for e in eventos if e.get("evento") == "cierre"), key=lambda e: e["_t"])
    elegidos = [cierre for cierre in cierres if cierre["_t"] >= desde and cierre.get("tarea")]
    if not elegidos:
        return []
    uso = uso_de_claude_por_tarea(elegidos, diagnostico)
    agrupados = eventos_por_tarea(eventos)
    anterior_por_tarea = {}
    previos = {}
    for cierre in cierres:
        key = path_key(cierre.get("tarea"))
        previos[id(cierre)] = anterior_por_tarea.get(key, 0)
        anterior_por_tarea[key] = cierre["_t"]
    tareas = []
    for cierre in elegidos:
        propios = [
            evento
            for evento in agrupados[path_key(cierre["tarea"])]
            if previos[id(cierre)] < evento["_t"] <= cierre["_t"]
        ]
        tareas.append(armar_tarea(cierre, propios, uso[id(cierre)]))
    return tareas


def worktree_que_implemento(tarea):
    if tarea["comparacion"] and tarea["implementador"] == "codex":
        return "aparte"
    return "tarea"


def calcular_muestra(tareas):
    por_implementador = {}
    for tarea in tareas:
        clases = por_implementador.setdefault(tarea["implementador"], {})
        label = class_label(tarea["clase"])
        clases[label] = clases.get(label, 0) + 1
    return {
        "tareas": len(tareas),
        "por_implementador": por_implementador,
        "comparaciones": sum(1 for tarea in tareas if tarea["comparacion"]),
    }


def calcular_ahorro(tareas):
    sin_comparar = [
        tarea
        for tarea in tareas
        if not tarea["comparacion"] and tarea["claude"]["total"]["pedidos"] > 0 and claude_conocido(tarea)
    ]
    claude = {}
    for implementador in IMPLEMENTADORES:
        grupo = [tarea for tarea in sin_comparar if tarea["implementador"] == implementador]
        claude[implementador] = {
            "n": len(grupo),
            **{
                rol: mediana([tarea["claude"][rol]["nuevos"] for tarea in grupo])
                for rol in ("director", "implementador", "total")
            },
        }
    de_codex = [tarea for tarea in tareas if tarea["implementador"] == "codex" and not tarea["comparacion"]]
    minutos = sorted({m for tarea in de_codex for m in tarea["codex"]["tarea"]["cuota"]})
    tokens_de_codex = valores_conocidos(tarea["codex"]["tarea"]["tokens_nuevos"] for tarea in de_codex)
    codex = {
        "n": len(de_codex),
        "n_tokens": len(tokens_de_codex),
        "tokens_nuevos": mediana(tokens_de_codex),
        "cuota": {
            m: mediana([tarea["codex"]["tarea"]["cuota"].get(m, 0) for tarea in de_codex]) for m in minutos
        },
    }
    revisadas = [tarea for tarea in tareas if tarea["codex"]["revision"]["corridas"] > 0]
    minutos_de_revision = sorted({m for tarea in revisadas for m in tarea["codex"]["revision"]["cuota"]})
    tokens_de_revision = valores_conocidos(tarea["codex"]["revision"]["tokens_nuevos"] for tarea in revisadas)
    revision = {
        "n": len(revisadas),
        "n_tokens": len(tokens_de_revision),
        "tokens_nuevos": mediana(tokens_de_revision),
        "cuota": {
            m: mediana([tarea["codex"]["revision"]["cuota"].get(m, 0) for tarea in revisadas])
            for m in minutos_de_revision
        },
    }
    return {
        "claude": claude,
        "codex": codex,
        "revision": revision,
        "sonnet_evitado": calcular_sonnet_evitado(tareas, de_codex),
    }


def calcular_sonnet_evitado(tareas, de_codex):
    base = [
        (tarea["clase"], tarea["claude"]["implementador"]["nuevos"])
        for tarea in tareas
        if tarea["claude"]["implementador"]["pedidos"] > 0
        and claude_conocido(tarea)
        and (tarea["comparacion"] or tarea["implementador"] == "sonnet")
    ]
    if not base:
        return {"tokens": None, "tareas_de_codex": len(de_codex), "base_n": 0}
    general = mediana([nuevos for _, nuevos in base])
    por_clase = {}
    for clase in {clase for clase, _ in base}:
        por_clase[clase] = mediana([nuevos for otra, nuevos in base if otra == clase])
    evitado = sum(por_clase.get(tarea["clase"], general) for tarea in de_codex)
    return {"tokens": evitado, "tareas_de_codex": len(de_codex), "base_n": len(base)}


def calcular_calidad(tareas):
    grupos = defaultdict(list)
    for tarea in tareas:
        grupos[(tarea["implementador"], tarea["clase"])].append(tarea)
    filas = []
    for (implementador, clase), grupo in sorted(grupos.items(), key=lambda par: clave_de_orden(*par[0])):
        verificaciones = [
            tarea["verificacion_primer_intento"][worktree_que_implemento(tarea)] for tarea in grupo
        ]
        con_verificacion = [valor for valor in verificaciones if valor is not None]
        rondas = [tarea["rondas"] for tarea in grupo if tarea["rondas"] is not None]
        hallazgos = [tarea["hallazgos"] for tarea in grupo if tarea["hallazgos"] is not None]
        hallazgos_revisor = [
            tarea["hallazgos_revisor"] for tarea in grupo if tarea["hallazgos_revisor"] is not None
        ]
        ci = [tarea["ci_primer_intento"] for tarea in grupo if tarea["ci_primer_intento"] is not None]
        filas.append(
            {
                "implementador": implementador,
                "clase": class_label(clase),
                "n": len(grupo),
                "verificacion_primer_intento": medida(porcentaje(con_verificacion), len(con_verificacion)),
                "rondas": medida(promedio(rondas), len(rondas)),
                "hallazgos": medida(promedio(hallazgos), len(hallazgos)),
                "hallazgos_revisor": medida(promedio(hallazgos_revisor), len(hallazgos_revisor)),
                "ci_primer_intento": medida(porcentaje(ci), len(ci)),
            }
        )
    return filas


def clave_de_orden(implementador, clase):
    posicion = IMPLEMENTADORES.index(implementador) if implementador in IMPLEMENTADORES else len(IMPLEMENTADORES)
    orden_de_clase = CLASES.index(clase) if clase in CLASES else len(CLASES)
    return (posicion, orden_de_clase, str(implementador), str(clase))


def minutos_de_claude(uso):
    primera, ultima = uso["implementador_primera"], uso["implementador_ultima"]
    return None if primera is None else round((ultima - primera) / 60, 1)


def brazo_de_comparacion(tarea, nombre):
    if nombre == "sonnet":
        return {
            "verificacion_primer_intento": tarea["verificacion_primer_intento"]["tarea"],
            "hallazgos": tarea["comparacion"]["hallazgos_sonnet"],
            "tokens_nuevos": tarea["claude"]["implementador"]["nuevos"] if claude_conocido(tarea) else None,
            "minutos": minutos_de_claude(tarea["claude"]),
        }
    aparte = tarea["codex"]["aparte"]
    return {
        "verificacion_primer_intento": tarea["verificacion_primer_intento"]["aparte"],
        "hallazgos": tarea["comparacion"]["hallazgos_codex"],
        "tokens_nuevos": aparte["tokens_nuevos"],
        "minutos": round(aparte["segundos"] / 60, 1),
    }


def calcular_comparaciones(tareas):
    detalle = [
        {
            "tarea": tarea["nombre"],
            "clase": class_label(tarea["clase"]),
            "ganador": winner_label(tarea["comparacion"]["ganador"]),
            "sonnet": brazo_de_comparacion(tarea, "sonnet"),
            "codex": brazo_de_comparacion(tarea, "codex"),
        }
        for tarea in tareas
        if tarea["comparacion"]
    ]
    con_tokens = [
        fila
        for fila in detalle
        if all((fila[brazo]["tokens_nuevos"] or 0) > 0 for brazo in ("sonnet", "codex"))
    ]
    total_sonnet = sum(fila["sonnet"]["tokens_nuevos"] for fila in con_tokens)
    total_codex = sum(fila["codex"]["tokens_nuevos"] for fila in con_tokens)
    cuenta = {ganador: sum(1 for fila in detalle if fila["ganador"] == winner_label(ganador)) for ganador in GANADORES}
    return {
        "tareas": detalle,
        "codex_gano": cuenta["codex"],
        "codex_empato": cuenta["empate"],
        "codex_perdio": cuenta["sonnet"],
        "razon_de_tokens_codex_sobre_sonnet": medida(
            round(total_codex / total_sonnet, 2) if total_sonnet else None, len(con_tokens)
        ),
    }


def epoca(valor):
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return float(valor)
    return marca_de_tiempo(valor)


def picos_semanales_de_claude():
    picos = defaultdict(dict)
    for linea in registro_lib.leer_lineas(registro_lib.CUOTA):
        ventanas = linea.get("ventanas")
        semanal = ventanas.get("seven_day") if isinstance(ventanas, dict) else None
        if not isinstance(semanal, dict):
            continue
        reinicia = epoca(semanal.get("resets_at"))
        usado = semanal.get("used_percentage")
        if reinicia is None or not isinstance(usado, (int, float)):
            continue
        label = linea.get("cuenta") or SIN_DATO
        cuenta = picos["default" if label == "cuenta1" else label]
        cuenta[reinicia] = max(cuenta.get(reinicia, usado), usado)
    return picos


def calcular_cuota_semanal(eventos):
    cierres = [e for e in eventos if e.get("evento") == "cierre"]
    resultado = {}
    for cuenta, picos in sorted(picos_semanales_de_claude().items()):
        filas = []
        for reinicia in sorted(picos)[-VENTANAS_SEMANALES:]:
            cerradas = [e for e in cierres if reinicia - 7 * SEGUNDOS_POR_DIA < e["_t"] <= reinicia]
            filas.append(
                {
                    "reinicia": datetime.fromtimestamp(reinicia).strftime("%Y-%m-%d %H:%M"),
                    "pico": picos[reinicia],
                    "tareas": len(cerradas),
                    "tareas_de_codex": sum(1 for e in cerradas if e.get("implementador") == "codex"),
                }
            )
        resultado[cuenta] = filas
    return resultado


def faltas_de_eventos(eventos):
    return registro_lib.unir_faltas(
        *(
            evento["formato"]["falta"]
            for evento in eventos
            if isinstance(evento.get("formato"), dict) and isinstance(evento["formato"].get("falta"), list)
        )
    )


def formato_desconocido_del_informe(tareas, diagnostico):
    con_formato = [tarea["formato"] for tarea in tareas if "formato" in tarea]
    formato = {}
    if con_formato:
        formato["codex"] = {
            "corridas": sum(propio["corridas"] for propio in con_formato),
            "falta": registro_lib.unir_faltas(*(propio["falta"] for propio in con_formato)),
        }
    claude = desconocidas_de(diagnostico)
    if claude["respuestas"]:
        formato["claude"] = claude
    return formato


def public_task(tarea):
    comparacion = tarea["comparacion"]
    if comparacion:
        comparacion = {**comparacion, "ganador": winner_label(comparacion["ganador"])}
    return {**tarea, "clase": class_label(tarea["clase"]), "comparacion": comparacion}


def calcular_informe(desde):
    eventos = cargar_eventos()
    diagnostico = {}
    tareas = armar_tareas(eventos, desde, diagnostico)
    informe = {
        "desde": datetime.fromtimestamp(desde).strftime("%Y-%m-%d"),
        "muestra": calcular_muestra(tareas),
        "ahorro": calcular_ahorro(tareas),
        "calidad": calcular_calidad(tareas),
        "comparaciones": calcular_comparaciones(tareas),
        "cuota_semanal": calcular_cuota_semanal(eventos),
        "tareas": [public_task(tarea) for tarea in tareas],
    }
    formato = formato_desconocido_del_informe(tareas, diagnostico)
    if formato:
        informe["formato"] = formato
    return informe


def miles(valor):
    return f"{valor:,}"


def decimal(valor):
    return f"{valor:.1f}"


def etiqueta_de_ventana(minutos):
    if minutos in ETIQUETAS_DE_VENTANA:
        return ETIQUETAS_DE_VENTANA[minutos]
    return f"{minutos} min" if isinstance(minutos, int) else str(minutos)


def con_marca(texto, chica):
    return texto + (" *" if chica else "")


def texto_de_medida(dato, formato):
    if dato["valor"] is None:
        return SIN_DATO
    return con_marca(f"{formato(dato['valor'])} (n={dato['n']})", dato["muestra_chica"])


def texto_de_cantidad(valor, n):
    if valor is None:
        return SIN_DATO
    return con_marca(f"{miles(valor)}", n < MUESTRA_MINIMA)


def tabla(filas):
    anchos = [max(len(fila[i]) for fila in filas) for i in range(len(filas[0]))]
    lineas = []
    for fila in filas:
        celdas = [fila[0].ljust(anchos[0])] + [fila[i].rjust(anchos[i]) for i in range(1, len(fila))]
        lineas.append("  " + "  ".join(celdas))
    return lineas


def clases_presentes(por_implementador):
    clases = {clase for grupo in por_implementador.values() for clase in grupo}
    order = tuple(class_label(clase) for clase in CLASES)
    return sorted(clases, key=lambda clase: (order.index(clase) if clase in order else len(order), str(clase)))


def seccion_de_muestra(muestra):
    lineas = ["Sample", f"  {muestra['tareas']} closed tasks · {muestra['comparaciones']} comparisons"]
    if not muestra["tareas"]:
        return lineas + ["  no data", ""]
    clases = clases_presentes(muestra["por_implementador"])
    filas = [("implementer", *clases, "total")]
    for implementador in sorted(muestra["por_implementador"], key=lambda i: clave_de_orden(i, "")):
        grupo = muestra["por_implementador"][implementador]
        filas.append((implementador, *(str(grupo.get(clase, 0)) for clase in clases), str(sum(grupo.values()))))
    return lineas + tabla(filas) + [""]


def texto_de_cuota(cuota):
    if not cuota:
        return SIN_DATO
    return " · ".join(f"{etiqueta_de_ventana(minutos)} {decimal(valor)}%" for minutos, valor in cuota.items())


def nota_de_tokens(datos):
    if datos["n_tokens"] == datos["n"]:
        return ""
    return f" (among {datos['n_tokens']} with known tokens)"


def seccion_de_ahorro(ahorro):
    lineas = ["Savings", "  Median new Claude tokens per task, excluding comparisons"]
    filas = [("implementer", "tasks", "director", "implementer", "total")]
    for implementador, datos in ahorro["claude"].items():
        n = datos["n"]
        filas.append(
            (
                implementador,
                str(n),
                *(texto_de_cantidad(datos[rol], n) for rol in ("director", "implementador", "total")),
            )
        )
    lineas += tabla(filas)
    codex = ahorro["codex"]
    lineas.append(
        f"  Codex per task, median across {codex['n']} tasks: "
        f"{texto_de_cantidad(codex['tokens_nuevos'], codex['n_tokens'])} new tokens{nota_de_tokens(codex)} "
        f"· quota {texto_de_cuota(codex['cuota'])}"
    )
    revision = ahorro["revision"]
    lineas.append(
        f"  Codex reviews per task, median across {revision['n']} tasks: "
        f"{texto_de_cantidad(revision['tokens_nuevos'], revision['n_tokens'])} new tokens{nota_de_tokens(revision)} "
        f"· quota {texto_de_cuota(revision['cuota'])}"
    )
    evitado = ahorro["sonnet_evitado"]
    if evitado["tokens"] is None:
        lineas.append("  Sonnet tokens avoided: no Sonnet baseline")
    else:
        lineas.append(
            f"  Sonnet tokens avoided ≈ {texto_de_cantidad(evitado['tokens'], evitado['base_n'])} "
            f"across {evitado['tareas_de_codex']} Codex tasks, based on {evitado['base_n']} Sonnet tasks"
        )
    return lineas + [""]


def seccion_de_calidad(calidad):
    lineas = ["Quality by implementer and class"]
    if not calidad:
        return lineas + ["  no data", ""]
    filas = [
        (
            "implementer", "class", "n", "first-attempt verification", "rounds",
            "findings", "reviewer findings", "first-attempt CI",
        )
    ]
    for fila in calidad:
        filas.append(
            (
                fila["implementador"],
                str(fila["clase"]),
                con_marca(str(fila["n"]), fila["n"] < MUESTRA_MINIMA),
                texto_de_medida(fila["verificacion_primer_intento"], lambda v: f"{v}%"),
                texto_de_medida(fila["rondas"], decimal),
                texto_de_medida(fila["hallazgos"], decimal),
                texto_de_medida(fila["hallazgos_revisor"], decimal),
                texto_de_medida(fila["ci_primer_intento"], lambda v: f"{v}%"),
            )
        )
    return lineas + tabla(filas) + [""]


def texto_de_brazo(brazo):
    verificacion = {True: "yes", False: "no", None: SIN_DATO}[brazo["verificacion_primer_intento"]]
    hallazgos = SIN_DATO if brazo["hallazgos"] is None else str(brazo["hallazgos"])
    minutos = SIN_DATO if brazo["minutos"] is None else decimal(brazo["minutos"])
    tokens = SIN_DATO if brazo["tokens_nuevos"] is None else miles(brazo["tokens_nuevos"])
    return (verificacion, hallazgos, tokens, minutos)


def seccion_de_comparaciones(comparaciones):
    lineas = ["Comparisons"]
    if not comparaciones["tareas"]:
        return lineas + ["  no data", ""]
    filas = [
        (
            "task", "class", "winner",
            "sonnet verify", "findings", "tokens", "min",
            "codex verify", "findings", "tokens", "min",
        )
    ]
    for fila in comparaciones["tareas"]:
        filas.append(
            (fila["tarea"], str(fila["clase"]), fila["ganador"], *texto_de_brazo(fila["sonnet"]), *texto_de_brazo(fila["codex"]))
        )
    razon = comparaciones["razon_de_tokens_codex_sobre_sonnet"]
    n = len(comparaciones["tareas"])
    lineas += tabla(filas)
    lineas.append(
        con_marca(
            f"  Codex won {comparaciones['codex_gano']}, tied {comparaciones['codex_empato']} "
            f"and lost {comparaciones['codex_perdio']} of {n}",
            n < MUESTRA_MINIMA,
        )
    )
    lineas.append(f"  Codex/Sonnet token ratio: {texto_de_medida(razon, lambda v: f'{v:.2f}')}")
    return lineas + [""]


def seccion_de_cuota_semanal(cuota_semanal):
    lineas = ["Claude weekly quota"]
    if not cuota_semanal:
        return lineas + ["  no data", ""]
    filas = [("account", "window ending", "peak", "tasks", "with Codex")]
    for cuenta, ventanas in cuota_semanal.items():
        for ventana in ventanas:
            filas.append(
                (
                    cuenta,
                    ventana["reinicia"],
                    f"{decimal(ventana['pico'])}%",
                    con_marca(str(ventana["tareas"]), ventana["tareas"] < MUESTRA_MINIMA),
                    str(ventana["tareas_de_codex"]),
                )
            )
    return lineas + tabla(filas) + [""]


def plural(cantidad, singular, plural_):
    return f"{cantidad} {singular if cantidad == 1 else plural_}"


def avisos_de_formato(informe):
    formato = informe.get("formato", {})
    lineas = []
    if "codex" in formato:
        corridas = plural(formato["codex"]["corridas"], "run", "runs")
        lineas.append(
            f"Notice: {corridas} from Codex excluded from token totals due to "
            f"{unknown_format(formato['codex']['falta'])} · {registro_lib.REVISAR_FORMATOS}"
        )
    if "claude" in formato:
        respuestas = plural(formato["claude"]["respuestas"], "response", "responses")
        lineas.append(
            f"Notice: {respuestas} from Claude excluded due to "
            f"{unknown_format(formato['claude']['falta'])} · {registro_lib.REVISAR_FORMATOS}"
        )
    return lineas + [""] if lineas else []


def describir(informe):
    lineas = [f"Orquesta report since {informe['desde']}", ""]
    lineas += avisos_de_formato(informe)
    lineas += seccion_de_muestra(informe["muestra"])
    lineas += seccion_de_ahorro(informe["ahorro"])
    lineas += seccion_de_calidad(informe["calidad"])
    lineas += seccion_de_comparaciones(informe["comparaciones"])
    lineas += seccion_de_cuota_semanal(informe["cuota_semanal"])
    lineas.append("* small sample, fewer than 5 cases")
    return "\n".join(lineas) + "\n"


def informe(argumentos):
    opciones = leer_opciones(argumentos, ("since",), ("json",))
    desde = None
    if opciones is not None:
        desde = calcular_desde(opciones["since"] or DESDE_PREDETERMINADO, time.time())
    if desde is None:
        return invalid_arguments()
    resultado = calcular_informe(desde)
    if opciones["json"]:
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
    else:
        print(describir(resultado), end="")
    return 0


def main(argumentos):
    comandos = {"verify": verificar, "close": cerrar, "report": informe}
    if argumentos in (["--help"], ["-h"]) or (
        len(argumentos) == 2 and argumentos[0] in comandos and argumentos[1] in ("--help", "-h")
    ):
        print(USO)
        return 0
    if not argumentos or argumentos[0] not in comandos:
        return invalid_arguments()
    return comandos[argumentos[0]](argumentos[1:])
