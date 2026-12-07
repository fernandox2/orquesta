import glob
import json
import os
import shutil
import unicodedata
from datetime import date, datetime, timedelta, timezone

import orquesta_cuenta as cuenta_lib
import orquesta_registro as registro

ESFUERZO_POR_CLASE = {"mecanico": "medium", "normal": "high", "dificil": "xhigh"}
ESFUERZO_DE_SONNET_POR_CLASE = {"mecanico": "medium", "normal": "high", "dificil": "max"}
RESERVA_PREDETERMINADA = 20
LIBRE_MINIMO_CON_CLAUDE_AL_LIMITE = 5
REGISTROS_PARA_CUOTA = 5
BLOQUE_DE_LECTURA = 262144
NOMBRES_DE_VENTANA = {300: "5h", 10080: "7d"}
CAMPOS_DE_USO = {
    "entrada": "input_tokens",
    "cache": "cached_input_tokens",
    "salida": "output_tokens",
    "razonamiento": "reasoning_output_tokens",
}
PISTAS_DE_REGISTRO = (b"turn_context", b"token_count")


def es_numero(valor):
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def cuentas_codex(directorio=None):
    definidas = os.environ.get("ORQUESTA_CODEX_CUENTAS") or registro.leer_config(
        "orquesta.codexCuentas", directorio
    )
    if definidas:
        rutas = [os.path.expanduser(ruta) for ruta in definidas.split(":") if ruta]
    else:
        rutas = [os.path.expanduser("~/.codex")] + sorted(glob.glob(os.path.expanduser("~/.codex-*")))
    return [ruta for ruta in rutas if os.path.isfile(os.path.join(ruta, "auth.json"))]


def etiqueta(home):
    nombre = os.path.basename(home.rstrip("/"))
    return nombre[1:] if nombre.startswith(".") else nombre


def nombre_de_ventana(minutos):
    return NOMBRES_DE_VENTANA.get(minutos) or f"{minutos}min"


def subcarpetas_descendentes(carpeta):
    try:
        nombres = os.listdir(carpeta)
    except OSError:
        return []
    rutas = [os.path.join(carpeta, nombre) for nombre in sorted(nombres, reverse=True)]
    return [ruta for ruta in rutas if os.path.isdir(ruta)]


def registros_recientes(home, limite):
    encontrados = []
    for anio in subcarpetas_descendentes(os.path.join(home, "sessions")):
        for mes in subcarpetas_descendentes(anio):
            for dia in subcarpetas_descendentes(mes):
                del_dia = sorted(glob.glob(os.path.join(glob.escape(dia), "rollout-*.jsonl")), reverse=True)
                encontrados.extend(del_dia[: limite - len(encontrados)])
                if len(encontrados) >= limite:
                    return encontrados
    return encontrados


def lineas_desde_el_final(ruta):
    with open(ruta, "rb") as archivo:
        posicion = archivo.seek(0, os.SEEK_END)
        resto = b""
        while posicion > 0:
            tamano = min(BLOQUE_DE_LECTURA, posicion)
            posicion -= tamano
            archivo.seek(posicion)
            lineas = (archivo.read(tamano) + resto).split(b"\n")
            resto = lineas[0]
            yield from reversed(lineas[1:])
        yield resto


def objetos_desde_el_final(ruta):
    try:
        for linea in lineas_desde_el_final(ruta):
            if not any(pista in linea for pista in PISTAS_DE_REGISTRO):
                continue
            try:
                objeto = json.loads(linea)
            except ValueError:
                continue
            if isinstance(objeto, dict) and isinstance(objeto.get("payload"), dict):
                yield objeto
    except OSError:
        return


def epoch_de(marca):
    if not isinstance(marca, str):
        return None
    try:
        return datetime.fromisoformat(marca.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except ValueError:
        return None


def ventanas_de(limites):
    ventanas = []
    for clave in ("primary", "secondary"):
        ventana = limites.get(clave)
        if isinstance(ventana, dict) and es_numero(ventana.get("used_percent")):
            ventanas.append(
                {
                    "minutos": ventana.get("window_minutes"),
                    "usado": ventana["used_percent"],
                    "reinicia": ventana.get("resets_at"),
                }
            )
    return ventanas


def cuota_de_objeto(objeto):
    payload = objeto["payload"]
    if objeto.get("type") != "event_msg" or payload.get("type") != "token_count":
        return None
    limites = payload.get("rate_limits")
    ventanas = ventanas_de(limites) if isinstance(limites, dict) else []
    if not ventanas:
        return None
    return {
        "ventanas": ventanas,
        "plan": limites.get("plan_type"),
        "actualizado": epoch_de(objeto.get("timestamp")),
    }


def uso_en_cero():
    return dict.fromkeys(CAMPOS_DE_USO, 0)


def uso_total_de_objeto(objeto):
    payload = objeto["payload"]
    if objeto.get("type") != "event_msg" or payload.get("type") != "token_count":
        return None
    info = payload.get("info")
    total = info.get("total_token_usage") if isinstance(info, dict) else None
    if not isinstance(total, dict):
        return None
    return {
        campo: int(total[clave]) if es_numero(total.get(clave)) else 0
        for campo, clave in CAMPOS_DE_USO.items()
    }


def uso_acumulado_de(ruta):
    for objeto in objetos_desde_el_final(ruta):
        uso = uso_total_de_objeto(objeto)
        if uso is not None:
            return uso
    return None


def restar_uso(total, base):
    return {campo: max(0, total[campo] - base[campo]) for campo in CAMPOS_DE_USO}


def sumar_usos(primero, segundo):
    return {campo: primero[campo] + segundo[campo] for campo in CAMPOS_DE_USO}


def sesion_padre_de(ruta):
    try:
        with open(ruta, "rb") as archivo:
            apertura = json.loads(archivo.readline())
    except (OSError, ValueError):
        return None
    payload = apertura.get("payload") if isinstance(apertura, dict) else None
    return payload.get("parent_thread_id") if isinstance(payload, dict) else None


def carpetas_de_dia_hasta_hoy(carpeta):
    mes_carpeta, dia = os.path.split(carpeta)
    anio_carpeta, mes = os.path.split(mes_carpeta)
    raiz, anio = os.path.split(anio_carpeta)
    try:
        fecha = date(int(anio), int(mes), int(dia))
    except ValueError:
        return [carpeta]
    carpetas = [carpeta]
    while fecha < date.today():
        fecha += timedelta(days=1)
        carpetas.append(os.path.join(raiz, f"{fecha:%Y}", f"{fecha:%m}", f"{fecha:%d}"))
    return carpetas


def registros_hijos(ruta, sesion):
    if not ruta or not sesion:
        return []
    carpeta, nombre = os.path.split(ruta)
    candidatos = [
        candidato
        for del_dia in carpetas_de_dia_hasta_hoy(carpeta)
        for candidato in sorted(glob.glob(os.path.join(glob.escape(del_dia), "rollout-*.jsonl")))
        if os.path.basename(candidato) > nombre
    ]
    return [candidato for candidato in candidatos if sesion_padre_de(candidato) == sesion]


def uso_con_hijos(ruta, sesion):
    if not ruta:
        return None
    usos = [uso_acumulado_de(registro_hijo) for registro_hijo in [ruta, *registros_hijos(ruta, sesion)]]
    presentes = [uso for uso in usos if uso is not None]
    if not presentes:
        return None
    total = uso_en_cero()
    for uso in presentes:
        total = sumar_usos(total, uso)
    return total


def ultima_cuota_de(ruta):
    for objeto in objetos_desde_el_final(ruta):
        cuota = cuota_de_objeto(objeto)
        if cuota:
            return cuota
    return None


def leer_registro(ruta):
    contexto = None
    cuota = None
    for objeto in objetos_desde_el_final(ruta):
        if contexto is None and objeto.get("type") == "turn_context":
            contexto = objeto["payload"]
        if cuota is None:
            cuota = cuota_de_objeto(objeto)
        if contexto is not None and cuota is not None:
            break
    contexto = contexto or {}
    cuota = cuota or {"ventanas": [], "plan": None, "actualizado": None}
    return {
        "modelo": contexto.get("model") or None,
        "esfuerzo": contexto.get("effort") or None,
        "ventanas": cuota["ventanas"],
        "plan": cuota["plan"],
        "actualizado": cuota["actualizado"],
    }


def leer_registro_con_hijos(ruta, sesion):
    lecturas = [leer_registro(registro) for registro in [*reversed(registros_hijos(ruta, sesion)), ruta]]
    con_cuota = [lectura for lectura in lecturas if lectura["ventanas"]]
    vigente = max(con_cuota, key=lambda lectura: lectura["actualizado"] or 0) if con_cuota else lecturas[0]
    return {
        "modelo": next((lectura["modelo"] for lectura in lecturas if lectura["modelo"]), None),
        "esfuerzo": next((lectura["esfuerzo"] for lectura in lecturas if lectura["esfuerzo"]), None),
        "ventanas": vigente["ventanas"],
        "plan": vigente["plan"],
        "actualizado": vigente["actualizado"],
    }


def usado_vigente(ventana, ahora):
    reinicia = ventana.get("reinicia")
    if es_numero(reinicia) and reinicia <= ahora:
        return 0
    return ventana["usado"]


def libre_de(ventanas, ahora):
    if not ventanas:
        return 100
    usado = max(usado_vigente(ventana, ahora) for ventana in ventanas)
    return max(0, min(100, 100 - usado))


def cuota_de(home, ahora):
    for ruta in registros_recientes(home, REGISTROS_PARA_CUOTA):
        cuota = ultima_cuota_de(ruta)
        if cuota:
            return {
                "ventanas": cuota["ventanas"],
                "libre": libre_de(cuota["ventanas"], ahora),
                "actualizado": cuota["actualizado"],
                "plan": cuota["plan"],
            }
    return {"ventanas": [], "libre": 100, "actualizado": None, "plan": None}


def modelo_de(home, directorio=None):
    configurado = registro.leer_config("orquesta.codexModelo", directorio)
    if configurado:
        return configurado
    try:
        import tomllib

        with open(os.path.join(home, "config.toml"), "rb") as archivo:
            modelo = tomllib.load(archivo).get("model")
    except (ImportError, OSError, ValueError):
        return None
    return modelo if isinstance(modelo, str) and modelo else None


def normalizar_clase(texto):
    if not isinstance(texto, str):
        return None
    descompuesto = unicodedata.normalize("NFD", texto.strip().lower())
    sin_tildes = "".join(caracter for caracter in descompuesto if not unicodedata.combining(caracter))
    return sin_tildes if sin_tildes in ESFUERZO_POR_CLASE else None


def registro_de_sesion(home, sesion):
    if not sesion:
        return None
    patron = os.path.join(
        glob.escape(home), "sessions", "*", "*", "*", f"rollout-*-{glob.escape(sesion)}.jsonl"
    )
    coincidencias = sorted(glob.glob(patron))
    return coincidencias[-1] if coincidencias else None


def copiar_registro_de_sesion(home_origen, home_destino, sesion):
    ruta = registro_de_sesion(home_origen, sesion)
    if ruta is None:
        return None
    relativa = os.path.relpath(ruta, os.path.join(home_origen, "sessions"))
    destino = os.path.join(home_destino, "sessions", relativa)
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    try:
        with open(ruta, "rb") as original, open(destino, "xb") as copia:
            shutil.copyfileobj(original, copia)
    except FileExistsError:
        pass
    return destino


def modo_mixto(directorio=None):
    return (registro.leer_config("orquesta.modo", directorio) or "").strip().lower() == "mixto"


def entero_de_config(clave, directorio, defecto, minimo, maximo):
    try:
        valor = int(registro.leer_config(clave, directorio))
    except (TypeError, ValueError):
        return defecto
    return valor if minimo <= valor <= maximo else defecto


def reserva_de(directorio=None):
    return entero_de_config("orquesta.codexReserva", directorio, RESERVA_PREDETERMINADA, 0, 100)


def comparaciones_pendientes(directorio=None):
    return entero_de_config("orquesta.comparar", directorio, 0, 0, 10**9)


def proximo_reinicio(ventanas, ahora):
    futuros = [
        ventana["reinicia"]
        for ventana in ventanas
        if es_numero(ventana.get("reinicia")) and ventana["reinicia"] > ahora
    ]
    return min(futuros) if futuros else None


def cuentas_con_cuota(directorio, ahora):
    cuentas = []
    for home in cuentas_codex(directorio):
        cuota = cuota_de(home, ahora)
        cuentas.append(
            {
                "home": home,
                "etiqueta": etiqueta(home),
                "cuota": cuota,
                "libre": cuota["libre"],
                "reinicio": proximo_reinicio(cuota["ventanas"], ahora),
            }
        )
    return cuentas


def clave_de_eleccion(posicion, cuenta):
    reinicio = cuenta["reinicio"] if cuenta["reinicio"] is not None else float("inf")
    return (-cuenta["libre"], reinicio, posicion)


def elegir_cuenta(cuentas):
    if not cuentas:
        return None
    return min(enumerate(cuentas), key=lambda par: clave_de_eleccion(*par))[1]


def cuenta_de_relevo(directorio, ahora, agotadas):
    candidatas = [
        cuenta
        for cuenta in cuentas_con_cuota(directorio, ahora)
        if os.path.realpath(cuenta["home"]) not in agotadas and cuenta["libre"] > 0
    ]
    return elegir_cuenta(candidatas)


def recomendacion_claude(motivo, libre=None):
    return {
        "accion": "claude",
        "motivo": motivo,
        "cuenta": None,
        "home": None,
        "modelo": None,
        "esfuerzo": None,
        "libre": libre,
    }


def recomendacion_codex(accion, cuenta, clase, directorio, motivo=None):
    return {
        "accion": accion,
        "motivo": motivo,
        "cuenta": cuenta["etiqueta"],
        "home": cuenta["home"],
        "modelo": modelo_de(cuenta["home"], directorio),
        "esfuerzo": ESFUERZO_POR_CLASE[clase],
        "libre": cuenta["libre"],
    }


def recomendar(clase, directorio, ahora):
    if not modo_mixto(directorio):
        return recomendacion_claude("orquesta.modo no es mixto")
    if shutil.which("codex") is None:
        return recomendacion_claude("codex no está instalado")
    cuentas = cuentas_con_cuota(directorio, ahora)
    if not cuentas:
        return recomendacion_claude("no hay cuentas de Codex con sesión iniciada")
    reserva = reserva_de(directorio)
    sobre_la_reserva = [cuenta for cuenta in cuentas if cuenta["libre"] > reserva]
    if sobre_la_reserva:
        accion = "comparar" if comparaciones_pendientes(directorio) > 0 else "codex"
        return recomendacion_codex(accion, elegir_cuenta(sobre_la_reserva), clase, directorio)
    al_limite = cuenta_lib.claude_al_limite(ahora)
    con_algo_libre = [cuenta for cuenta in cuentas if cuenta["libre"] >= LIBRE_MINIMO_CON_CLAUDE_AL_LIMITE]
    if al_limite and con_algo_libre:
        return recomendacion_codex(
            "codex", elegir_cuenta(con_algo_libre), clase, directorio, "claude al límite"
        )
    libre = elegir_cuenta(cuentas)["libre"]
    if al_limite:
        return recomendacion_claude("claude y codex al límite", libre)
    return recomendacion_claude(
        f"Codex tiene {int(round(libre))}% libre, bajo la reserva de {reserva}%", libre
    )
