import glob
import json
import os
import shutil
import unicodedata
from datetime import date, datetime, timedelta, timezone

import orquesta_cuenta as cuenta_lib
import orquesta_platform as platform
import orquesta_registro as registro

ESFUERZO_POR_CLASE = {"mecanico": "medium", "normal": "high", "dificil": "xhigh"}
ESFUERZO_DE_SONNET_POR_CLASE = {"mecanico": "medium", "normal": "high", "dificil": "max"}
CLASS_ALIASES = {"mechanical": "mecanico", "hard": "dificil"}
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
CAMPO_OPCIONAL_DE_USO = "razonamiento"
CLAVES_DE_VENTANA = ("used_percent", "window_minutes")
VENTANAS_DE_CODEX = ("primary", "secondary")
EVENTO_DE_MENSAJE = "event_msg"
MENSAJE_DE_CONTEO = "token_count"
EVENTO_DE_CONTEXTO = "turn_context"
EVENTO_DE_SESION = "session_meta"
CLAVE_DE_SESION = "id"
CLAVE_DE_PADRE = "parent_thread_id"
CLAVE_DE_LIMITES = "rate_limits"
CLAVE_DE_INFO = "info"
CLAVE_DE_TOTAL = "total_token_usage"
MARCA_DE_PAYLOAD_ILEGIBLE = "payload_ilegible"
FALTA_DE_PAYLOAD = "payload"
FALTA_DE_CONTEO = f"{EVENTO_DE_MENSAJE}.{MENSAJE_DE_CONTEO}"
FALTA_DE_PADRE = f"{EVENTO_DE_SESION}.{CLAVE_DE_PADRE}"
PISTAS_DE_REGISTRO = (b"turn_context", b"token_count")


def es_numero(valor):
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def cuentas_codex(directorio=None):
    definidas = registro.env_value("ORQUESTA_CODEX_ACCOUNTS") or registro.config_value(
        "orquesta.codexAccounts", directorio
    )
    if definidas:
        rutas = [platform.native_path(os.path.expanduser(ruta)) for ruta in platform.split_path_list(definidas)]
    else:
        home = os.path.expanduser("~")
        rutas = [os.path.join(home, ".codex")] + sorted(glob.glob(os.path.join(home, ".codex-*")))
    return [ruta for ruta in rutas if os.path.isfile(os.path.join(ruta, "auth.json"))]


def etiqueta(home):
    nombre = os.path.basename(os.path.normpath(home))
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
            if not isinstance(objeto, dict):
                continue
            if not isinstance(objeto.get("payload"), dict):
                objeto = {**objeto, "payload": {}, MARCA_DE_PAYLOAD_ILEGIBLE: True}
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


def es_conteo(objeto):
    return objeto.get("type") == EVENTO_DE_MENSAJE and objeto["payload"].get("type") == MENSAJE_DE_CONTEO


def ventana_valida(ventana):
    return isinstance(ventana, dict) and all(es_numero(ventana.get(clave)) for clave in CLAVES_DE_VENTANA)


def ventanas_de(limites):
    ventanas = []
    for clave in VENTANAS_DE_CODEX:
        ventana = limites.get(clave)
        if ventana_valida(ventana):
            ventanas.append(
                {
                    "minutos": ventana["window_minutes"],
                    "usado": ventana["used_percent"],
                    "reinicia": ventana.get("resets_at"),
                }
            )
    return ventanas


def faltas_de_limites(limites):
    presentes = [clave for clave in VENTANAS_DE_CODEX if isinstance(limites.get(clave), dict)]
    if not presentes:
        return [f"{CLAVE_DE_LIMITES}.{clave}" for clave in VENTANAS_DE_CODEX]
    return [
        f"{CLAVE_DE_LIMITES}.{clave}.{campo}"
        for clave in presentes
        for campo in CLAVES_DE_VENTANA
        if not es_numero(limites[clave].get(campo))
    ]


def cuota_de_objeto(objeto):
    payload = objeto["payload"]
    if not es_conteo(objeto):
        return None
    if CLAVE_DE_LIMITES not in payload:
        return registro.formato_desconocido([CLAVE_DE_LIMITES])
    limites = payload[CLAVE_DE_LIMITES]
    if limites is None:
        return {"estado": registro.SIN_DATOS}
    if not isinstance(limites, dict):
        return registro.formato_desconocido([CLAVE_DE_LIMITES])
    ventanas = ventanas_de(limites)
    if not ventanas:
        return registro.formato_desconocido(faltas_de_limites(limites))
    return {
        "estado": registro.DATOS,
        "ventanas": ventanas,
        "plan": limites.get("plan_type"),
        "actualizado": epoch_de(objeto.get("timestamp")),
    }


def cuota_valida_de_objeto(objeto):
    cuota = cuota_de_objeto(objeto)
    return cuota if cuota and cuota["estado"] == registro.DATOS else None


def uso_en_cero():
    return dict.fromkeys(CAMPOS_DE_USO, 0)


def claves_obligatorias_de_uso():
    return [clave for campo, clave in CAMPOS_DE_USO.items() if campo != CAMPO_OPCIONAL_DE_USO]


def uso_total_de_objeto(objeto):
    payload = objeto["payload"]
    if not es_conteo(objeto):
        return None
    if CLAVE_DE_INFO not in payload:
        return registro.formato_desconocido([CLAVE_DE_INFO])
    info = payload[CLAVE_DE_INFO]
    if info is None:
        return None
    total = info.get(CLAVE_DE_TOTAL) if isinstance(info, dict) else None
    if not isinstance(total, dict):
        return registro.formato_desconocido([f"{CLAVE_DE_INFO}.{CLAVE_DE_TOTAL}"])
    falta = [
        f"{CLAVE_DE_INFO}.{CLAVE_DE_TOTAL}.{clave}"
        for clave in claves_obligatorias_de_uso()
        if not es_numero(total.get(clave))
    ]
    if falta:
        return registro.formato_desconocido(falta)
    return {
        "estado": registro.DATOS,
        "uso": {
            campo: int(total[clave]) if es_numero(total.get(clave)) else 0
            for campo, clave in CAMPOS_DE_USO.items()
        },
    }


def uso_acumulado_de(ruta):
    vio_contexto = False
    vio_conteo = False
    for objeto in objetos_desde_el_final(ruta):
        if objeto.get(MARCA_DE_PAYLOAD_ILEGIBLE):
            return registro.formato_desconocido([FALTA_DE_PAYLOAD])
        vio_contexto = vio_contexto or objeto.get("type") == EVENTO_DE_CONTEXTO
        vio_conteo = vio_conteo or es_conteo(objeto)
        uso = uso_total_de_objeto(objeto)
        if uso is not None:
            return uso
    if vio_contexto and not vio_conteo:
        return registro.formato_desconocido([FALTA_DE_CONTEO])
    return {"estado": registro.SIN_DATOS}


def restar_uso(total, base):
    return {campo: max(0, total[campo] - base[campo]) for campo in CAMPOS_DE_USO}


def sumar_usos(primero, segundo):
    return {campo: primero[campo] + segundo[campo] for campo in CAMPOS_DE_USO}


def apertura_de(ruta):
    try:
        with open(ruta, "rb") as archivo:
            apertura = json.loads(archivo.readline())
    except (OSError, ValueError):
        return None
    return apertura if isinstance(apertura, dict) else None


def claves_de_apertura(apertura):
    payload = apertura.get("payload") if apertura else None
    if not isinstance(payload, dict):
        return None, None
    return tuple(
        valor if isinstance(valor, str) and valor else None
        for valor in (payload.get(CLAVE_DE_SESION), payload.get(CLAVE_DE_PADRE))
    )


def sesion_padre_de(ruta):
    return claves_de_apertura(apertura_de(ruta))[1]


def faltas_de_apertura(apertura, con_padre=False):
    if not isinstance(apertura, dict) or apertura.get("type") != EVENTO_DE_SESION:
        return [EVENTO_DE_SESION]
    payload = apertura.get("payload")
    claves = (CLAVE_DE_SESION, CLAVE_DE_PADRE) if con_padre else (CLAVE_DE_SESION,)
    return [
        f"{EVENTO_DE_SESION}.{clave}"
        for clave in claves
        if not (isinstance(payload, dict) and isinstance(payload.get(clave), str) and payload[clave])
    ]


def faltas_de_contexto(contexto):
    modelo = contexto.get("model")
    return [] if isinstance(modelo, str) and modelo else [f"{EVENTO_DE_CONTEXTO}.model"]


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


def uso_con_hijos(ruta, sesion, exigir_hijos=False):
    if not ruta:
        return {"estado": registro.SIN_DATOS}
    hijos = registros_hijos(ruta, sesion)
    if exigir_hijos and not hijos:
        return registro.formato_desconocido([FALTA_DE_PADRE])
    lecturas = [uso_acumulado_de(registro_hijo) for registro_hijo in [ruta, *hijos]]
    falta = registro.unir_faltas(
        *(lectura["falta"] for lectura in lecturas if lectura["estado"] == registro.DESCONOCIDO)
    )
    if falta:
        return registro.formato_desconocido(falta)
    presentes = [lectura["uso"] for lectura in lecturas if lectura["estado"] == registro.DATOS]
    if not presentes:
        return {"estado": registro.SIN_DATOS}
    total = uso_en_cero()
    for uso in presentes:
        total = sumar_usos(total, uso)
    return {"estado": registro.DATOS, "uso": total}


def leer_cuota_de_registro(ruta):
    falta = []
    vio_contexto = False
    vio_conteo = False
    for objeto in objetos_desde_el_final(ruta):
        vio_contexto = vio_contexto or objeto.get("type") == EVENTO_DE_CONTEXTO
        if objeto.get(MARCA_DE_PAYLOAD_ILEGIBLE):
            falta = registro.unir_faltas(falta, [FALTA_DE_PAYLOAD])
            return {"cuota": None, "falta": falta, "contexto": vio_contexto, "conteo": vio_conteo}
        cuota = cuota_de_objeto(objeto)
        if cuota is None:
            continue
        vio_conteo = True
        if cuota["estado"] == registro.DATOS:
            return {"cuota": cuota, "falta": [], "contexto": vio_contexto, "conteo": True}
        falta = registro.unir_faltas(falta, cuota.get("falta", []))
    return {"cuota": None, "falta": falta, "contexto": vio_contexto, "conteo": vio_conteo}


def leer_registro(ruta):
    contexto = None
    cuota = None
    for objeto in objetos_desde_el_final(ruta):
        if contexto is None and objeto.get("type") == EVENTO_DE_CONTEXTO:
            contexto = objeto["payload"]
        if cuota is None:
            cuota = cuota_valida_de_objeto(objeto)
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
    falta = []
    vio_contexto = False
    vio_conteo = False
    for ruta in registros_recientes(home, REGISTROS_PARA_CUOTA):
        lectura = leer_cuota_de_registro(ruta)
        cuota = lectura["cuota"]
        if cuota:
            return {
                "ventanas": cuota["ventanas"],
                "libre": libre_de(cuota["ventanas"], ahora),
                "actualizado": cuota["actualizado"],
                "plan": cuota["plan"],
                "estado": registro.DATOS,
                "falta": [],
            }
        falta = registro.unir_faltas(falta, lectura["falta"])
        vio_contexto = vio_contexto or lectura["contexto"]
        vio_conteo = vio_conteo or lectura["conteo"]
    sin_ventanas = {"ventanas": [], "actualizado": None, "plan": None}
    if not falta and vio_contexto and not vio_conteo:
        falta = [FALTA_DE_CONTEO]
    if falta:
        return {**sin_ventanas, "libre": None, **registro.formato_desconocido(falta)}
    return {**sin_ventanas, "libre": 100, "estado": registro.SIN_DATOS, "falta": []}


def modelo_de(home, directorio=None):
    configurado = registro.config_value("orquesta.codexModel", directorio)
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
    sin_tildes = CLASS_ALIASES.get(sin_tildes, sin_tildes)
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
    return registro.config_value("orquesta.mode", directorio, "").strip().lower() == "mixed"


def entero_de_config(clave, directorio, defecto, minimo, maximo):
    try:
        valor = int(registro.config_value(clave, directorio))
    except (TypeError, ValueError):
        return defecto
    return valor if minimo <= valor <= maximo else defecto


def reserva_de(directorio=None):
    return entero_de_config("orquesta.codexReserve", directorio, RESERVA_PREDETERMINADA, 0, 100)


def comparaciones_pendientes(directorio=None):
    return entero_de_config("orquesta.compare", directorio, 0, 0, 10**9)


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


def con_formato_conocido(cuentas):
    return [cuenta for cuenta in cuentas if cuenta["cuota"]["estado"] != registro.DESCONOCIDO]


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
        for cuenta in con_formato_conocido(cuentas_con_cuota(directorio, ahora))
        if cuenta["libre"] > 0 and not any(platform.same_path(cuenta["home"], home) for home in agotadas)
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
        return recomendacion_claude("orquesta.mode is not mixed")
    if platform.which("codex") is None:
        return recomendacion_claude("codex is not installed")
    cuentas = cuentas_con_cuota(directorio, ahora)
    if not cuentas:
        return recomendacion_claude("no signed-in Codex accounts")
    cuentas = con_formato_conocido(cuentas)
    if not cuentas:
        return recomendacion_claude("unknown Codex quota format")
    reserva = reserva_de(directorio)
    sobre_la_reserva = [cuenta for cuenta in cuentas if cuenta["libre"] > reserva]
    al_limite = cuenta_lib.claude_al_limite(ahora)
    if sobre_la_reserva:
        accion = "compare" if not al_limite and comparaciones_pendientes(directorio) > 0 else "codex"
        motivo = "claude at limit" if al_limite else None
        return recomendacion_codex(accion, elegir_cuenta(sobre_la_reserva), clase, directorio, motivo)
    con_algo_libre = [cuenta for cuenta in cuentas if cuenta["libre"] >= LIBRE_MINIMO_CON_CLAUDE_AL_LIMITE]
    if al_limite and con_algo_libre:
        return recomendacion_codex(
            "codex", elegir_cuenta(con_algo_libre), clase, directorio, "claude at limit"
        )
    libre = elegir_cuenta(cuentas)["libre"]
    if al_limite:
        return recomendacion_claude("claude and codex at limit", libre)
    return recomendacion_claude(
        f"Codex has {int(round(libre))}% free, below the {reserva}% reserve", libre
    )
