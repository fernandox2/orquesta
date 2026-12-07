import os
import re
import shutil
import sys
from datetime import datetime

import cmd_quota as cuota
import orquesta_platform as platform
from orquesta_cuenta import cuenta_actual, etiqueta_de

USO = (
    "usage: orquesta memory status\n"
    "       orquesta memory merge <source-account> <central-account> [--dry-run] [--project <text>]\n"
    "       orquesta memory link [--quiet]"
)
SALIDA_USO = 64
INDICE = "MEMORY.md"
MARCA_CENTRAL = os.path.join("orquesta", "memoria-central")
RESPALDOS = os.path.join("orquesta", "respaldo-memoria")
ENLACE_DE_INDICE = re.compile(r"\]\(([^)]+)\)")


def carpeta_de_proyectos(cuenta):
    return os.path.join(cuenta, "projects")


def memoria_de(cuenta, slug):
    return os.path.join(carpeta_de_proyectos(cuenta), slug, "memory")


def listar_slugs(cuenta):
    try:
        return sorted(os.listdir(carpeta_de_proyectos(cuenta)))
    except OSError:
        return []


def slugs_con_memoria(cuenta):
    return [slug for slug in listar_slugs(cuenta) if os.path.lexists(memoria_de(cuenta, slug))]


def es_carpeta_real(ruta):
    return os.path.isdir(ruta) and not platform.is_dir_link(ruta)


def contar_archivos(ruta):
    try:
        return sum(1 for nombre in os.listdir(ruta) if os.path.isfile(os.path.join(ruta, nombre)))
    except OSError:
        return 0


def leer_texto(ruta):
    with open(ruta, encoding="utf-8") as archivo:
        return archivo.read()


def escribir_texto(ruta, texto):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write(texto)


def contenido_igual(a, b):
    if os.path.isfile(a) and os.path.isfile(b):
        with open(a, "rb") as primero, open(b, "rb") as segundo:
            return primero.read() == segundo.read()
    if os.path.isdir(a) and os.path.isdir(b):
        nombres = sorted(os.listdir(a))
        return nombres == sorted(os.listdir(b)) and all(
            contenido_igual(os.path.join(a, n), os.path.join(b, n)) for n in nombres
        )
    return False


def nombre_de_conflicto(nombre, etiqueta, central):
    base, extension = os.path.splitext(nombre)
    candidato = f"{base}.desde-{etiqueta}{extension or '.md'}"
    numero = 2
    while os.path.exists(os.path.join(central, candidato)):
        candidato = f"{base}.desde-{etiqueta}-{numero}{extension or '.md'}"
        numero += 1
    return candidato


def fusionar_indice(indice_origen, indice_central, renombres):
    existentes = set(ENLACE_DE_INDICE.findall(indice_central))
    agregadas = []
    for linea in indice_origen.splitlines():
        coincidencia = ENLACE_DE_INDICE.search(linea) if linea.startswith("- [") else None
        if not coincidencia:
            continue
        destino_original = coincidencia.group(1)
        destino = renombres.get(destino_original, destino_original)
        if destino in existentes:
            continue
        existentes.add(destino)
        agregadas.append(linea.replace(f"]({destino_original})", f"]({destino})", 1))
    if not agregadas:
        return indice_central, agregadas
    separador = "" if indice_central.endswith("\n") or not indice_central else "\n"
    return indice_central + separador + "\n".join(agregadas) + "\n", agregadas


def planificar_union(origen, central, etiqueta_origen):
    plan = {
        "mover": [],
        "identicos": [],
        "conflictos": {},
        "fusiona_indice": False,
        "indice": None,
        "agregadas": [],
    }
    if not os.path.lexists(central):
        plan["mover_carpeta"] = True
        return plan
    plan["mover_carpeta"] = False
    for nombre in sorted(os.listdir(origen)):
        en_origen = os.path.join(origen, nombre)
        en_central = os.path.join(central, nombre)
        if not os.path.lexists(en_central):
            plan["mover"].append(nombre)
        elif contenido_igual(en_origen, en_central):
            plan["identicos"].append(nombre)
        elif nombre != INDICE:
            plan["conflictos"][nombre] = nombre_de_conflicto(nombre, etiqueta_origen, central)
    indice_origen = os.path.join(origen, INDICE)
    indice_central = os.path.join(central, INDICE)
    if os.path.isfile(indice_origen) and os.path.isfile(indice_central):
        texto, agregadas = fusionar_indice(
            leer_texto(indice_origen), leer_texto(indice_central), plan["conflictos"]
        )
        plan["fusiona_indice"] = True
        plan["agregadas"] = agregadas
        plan["indice"] = texto if agregadas else None
        if INDICE in plan["mover"]:
            plan["mover"].remove(INDICE)
        if INDICE in plan["identicos"]:
            plan["identicos"].remove(INDICE)
    return plan


def carpeta_de_respaldo(cuenta_origen, slug, ahora):
    base = os.path.join(cuenta_origen, RESPALDOS, f"{slug}-{ahora.strftime('%Y%m%d-%H%M%S')}")
    destino = base
    numero = 2
    while os.path.exists(destino):
        destino = f"{base}-{numero}"
        numero += 1
    return destino


def respaldar(origen, central, destino):
    shutil.copytree(origen, os.path.join(destino, "origen"), symlinks=True)
    if os.path.isdir(central):
        shutil.copytree(central, os.path.join(destino, "central"), symlinks=True)
    else:
        os.makedirs(os.path.join(destino, "central"))


def remove_entry(path):
    if platform.is_dir_link(path):
        platform.remove_dir_link(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def move_and_link(origen, central):
    os.makedirs(os.path.dirname(central), exist_ok=True)
    shutil.move(origen, central)
    try:
        platform.link_dir(os.path.abspath(central), origen)
    except OSError:
        if platform.is_dir_link(origen) and platform.same_path(origen, central):
            platform.remove_dir_link(origen)
        if not os.path.lexists(origen):
            shutil.move(central, origen)
        raise


def aplicar_union(origen, central, plan, respaldo):
    if plan["mover_carpeta"]:
        move_and_link(origen, central)
        return
    for nombre in plan["mover"]:
        shutil.move(os.path.join(origen, nombre), os.path.join(central, nombre))
    for nombre, nuevo in plan["conflictos"].items():
        shutil.move(os.path.join(origen, nombre), os.path.join(central, nuevo))
    for nombre in plan["identicos"]:
        remove_entry(os.path.join(origen, nombre))
    if plan["fusiona_indice"]:
        if plan["indice"] is not None:
            escribir_texto(os.path.join(central, INDICE), plan["indice"])
        os.remove(os.path.join(origen, INDICE))
    os.rmdir(origen)
    try:
        platform.link_dir(os.path.abspath(central), origen)
    except OSError:
        if platform.is_dir_link(origen) and platform.same_path(origen, central):
            platform.remove_dir_link(origen)
        if not os.path.lexists(origen):
            shutil.copytree(os.path.join(respaldo, "origen"), origen, symlinks=True)
            for nombre in [*plan["mover"], *plan["conflictos"].values()]:
                remove_entry(os.path.join(central, nombre))
            if plan["indice"] is not None:
                shutil.copy2(os.path.join(respaldo, "central", INDICE), os.path.join(central, INDICE))
        raise


def escribir_marca_central(cuenta, central):
    marca = os.path.join(cuenta, MARCA_CENTRAL)
    try:
        anterior = leer_texto(marca).strip()
        if anterior and platform.same_path(anterior, central):
            return
    except OSError:
        pass
    escribir_texto(marca, central + "\n")


def describir_plan(slug, plan, respaldo):
    lineas = [slug]
    if plan["mover_carpeta"]:
        lineas.append("  central account has no memory for this project, moving the entire directory")
    else:
        lineas.append(f"  moved: {', '.join(plan['mover']) or 'none'}")
        lineas.append(f"  duplicates removed: {', '.join(plan['identicos']) or 'none'}")
        for nombre, nuevo in plan["conflictos"].items():
            lineas.append(f"  conflict: {nombre} saved as {nuevo}")
        if plan["agregadas"]:
            lineas.append(f"  index: {len(plan['agregadas'])} lines added")
    if respaldo:
        lineas.append(f"  backup: {respaldo}")
    return lineas


def unir(argumentos):
    simulacro = False
    filtro = None
    cuentas = []
    pendientes = list(argumentos)
    while pendientes:
        actual = pendientes.pop(0)
        if actual == "--dry-run":
            simulacro = True
        elif actual == "--project" and pendientes and not pendientes[0].startswith("--"):
            filtro = pendientes.pop(0)
        elif not actual.startswith("-"):
            cuentas.append(actual)
        else:
            return imprimir_uso()
    if len(cuentas) != 2:
        return imprimir_uso()
    rutas = [cuota.account_path(etiqueta) for etiqueta in cuentas]
    for etiqueta, ruta in zip(cuentas, rutas):
        if ruta is None:
            print(f"orquesta memory: no account with label {etiqueta}", file=sys.stderr)
            return 1
    cuenta_origen, cuenta_central = rutas
    if platform.same_path(cuenta_origen, cuenta_central):
        print("orquesta memory: source and central accounts are the same", file=sys.stderr)
        return 1
    etiqueta_origen = etiqueta_de(cuenta_origen)
    ahora = datetime.now()
    procesados = 0
    for slug in slugs_con_memoria(cuenta_origen):
        if filtro and filtro not in slug:
            continue
        origen = memoria_de(cuenta_origen, slug)
        central = memoria_de(cuenta_central, slug)
        if not es_carpeta_real(origen) or platform.same_path(origen, central):
            continue
        plan = planificar_union(origen, central, etiqueta_origen)
        respaldo = carpeta_de_respaldo(cuenta_origen, slug, ahora)
        print("\n".join(describir_plan(slug, plan, respaldo)))
        procesados += 1
        if simulacro:
            continue
        respaldar(origen, central, respaldo)
        aplicar_union(origen, central, plan, respaldo)
    if not procesados:
        print("nothing to merge")
    if not simulacro:
        central_absoluta = os.path.abspath(cuenta_central)
        escribir_marca_central(cuenta_origen, central_absoluta)
        escribir_marca_central(cuenta_central, central_absoluta)
    return 0


def describir_entrada(cuenta, slug):
    ruta = memoria_de(cuenta, slug)
    etiqueta = etiqueta_de(cuenta)
    if platform.is_dir_link(ruta):
        destino = os.path.realpath(platform.read_dir_link(ruta))
        return f"{etiqueta}: {contar_archivos(destino)} files, linked to {destino}"
    return f"{etiqueta}: {contar_archivos(ruta)} files, local directory"


def estado():
    cuentas = cuota.listar_cuentas()
    por_proyecto = {}
    for cuenta in cuentas:
        for slug in slugs_con_memoria(cuenta):
            por_proyecto.setdefault(slug, []).append(cuenta)
    for slug in sorted(por_proyecto):
        presentes = por_proyecto[slug]
        primera_memoria = memoria_de(presentes[0], slug)
        if len(presentes) == 1:
            condicion = "one account"
        elif all(platform.same_path(memoria_de(cuenta, slug), primera_memoria) for cuenta in presentes[1:]):
            condicion = "shared"
        else:
            condicion = "separate"
        print(f"{slug} [{condicion}]")
        for cuenta in presentes:
            print(f"  {describir_entrada(cuenta, slug)}")
    if not por_proyecto:
        print("no accounts have project memory")
    return 0


def leer_central(cuenta):
    try:
        central = leer_texto(os.path.join(cuenta, MARCA_CENTRAL)).strip()
    except OSError:
        return None
    if central:
        central = platform.native_path(central)
    return central if central and os.path.isdir(central) else None


def tiene_contenido(carpeta):
    return es_carpeta_real(carpeta) and bool(os.listdir(carpeta))


def enlazar(argumentos):
    if argumentos not in ([], ["--quiet"]):
        return imprimir_uso()
    silencioso = bool(argumentos)
    actual = cuenta_actual()
    central = leer_central(actual)
    if central is None or platform.same_path(central, actual):
        return 0
    informes = []
    for slug in slugs_con_memoria(central):
        propia = memoria_de(actual, slug)
        empty = es_carpeta_real(propia) and not os.listdir(propia)
        if empty:
            os.rmdir(propia)
        if os.path.lexists(propia):
            if tiene_contenido(propia):
                informes.append(f"merge pending: {slug} (has local and central memory)")
            continue
        os.makedirs(os.path.dirname(propia), exist_ok=True)
        target = os.path.abspath(memoria_de(central, slug))
        try:
            platform.link_dir(target, propia)
        except OSError:
            if platform.is_dir_link(propia) and platform.same_path(propia, target):
                platform.remove_dir_link(propia)
            if empty and not os.path.lexists(propia):
                os.mkdir(propia)
            raise
        informes.append(f"linked: {slug}")
    for slug in listar_slugs(actual):
        propia = memoria_de(actual, slug)
        en_central = memoria_de(central, slug)
        if tiene_contenido(propia) and not os.path.lexists(en_central):
            move_and_link(propia, en_central)
            informes.append(f"moved to central memory: {slug}")
    if not silencioso:
        print("\n".join(informes) if informes else "nothing to link")
    return 0


def imprimir_uso():
    print(f"orquesta memory: {USO}", file=sys.stderr)
    return SALIDA_USO


def main(argv) -> int:
    argumentos = list(argv)
    if argumentos in (["-h"], ["--help"]):
        print(USO)
        return 0
    try:
        if argumentos == ["status"]:
            return estado()
        if argumentos[:1] == ["merge"]:
            return unir(argumentos[1:])
        if argumentos[:1] == ["link"]:
            return enlazar(argumentos[1:])
    except OSError as error:
        print(f"orquesta memory: {error}", file=sys.stderr)
        return 1
    return imprimir_uso()
