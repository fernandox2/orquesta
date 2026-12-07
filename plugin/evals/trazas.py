#!/usr/bin/env python3
import json
import os
import shutil
import stat
import sys
import tempfile

from resumen import contexto_inicial

BRAZOS = ("with", "without")


def ultimo_resultado(ruta):
    ultimo = None
    try:
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                if '"result"' not in linea:
                    continue
                try:
                    dato = json.loads(linea)
                except ValueError:
                    continue
                if isinstance(dato, dict) and dato.get("type") == "result":
                    ultimo = dato
    except OSError:
        return None
    return ultimo


def corridas(datos):
    for caso in datos.get("cases") or []:
        for brazo in BRAZOS:
            for corrida in (caso.get("arms") or {}).get(brazo) or []:
                yield corrida


def incorporar(corrida):
    ruta = corrida.get("tracePath")
    if not ruta or not os.path.isfile(ruta):
        return False, False
    cambio = False
    contexto = contexto_inicial(ruta)
    if contexto is not None:
        corrida["contextoInicial"] = contexto
        cambio = True
    resultado = ultimo_resultado(ruta)
    if resultado is None or not isinstance(resultado.get("modelUsage"), dict):
        return False, cambio
    corrida["modelUsage"] = resultado["modelUsage"]
    if resultado.get("duration_ms") is not None:
        corrida["durationMs"] = resultado["duration_ms"]
    return True, True


def es_enlace(ruta):
    try:
        return stat.S_ISLNK(os.lstat(ruta).st_mode)
    except OSError:
        return True


def guardar_json(ruta, datos):
    directorio = os.path.dirname(os.path.abspath(ruta))
    fd, temporal = tempfile.mkstemp(dir=directorio, prefix=".trazas-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
            f.write("\n")
        shutil.copymode(ruta, temporal)
        os.replace(temporal, ruta)
    except BaseException:
        try:
            os.unlink(temporal)
        except OSError:
            pass
        raise


def raiz_borrable(ruta):
    if not ruta or os.path.basename(ruta) != "trace.jsonl":
        return None
    salida = os.path.dirname(ruta)
    if os.path.basename(salida) != "out":
        return None
    raiz = os.path.dirname(salida)
    if not os.path.basename(raiz).startswith("e-"):
        return None
    if es_enlace(raiz) or es_enlace(salida) or es_enlace(ruta):
        return None
    if not os.path.isdir(raiz) or not os.path.isdir(salida) or not os.path.isfile(ruta):
        return None
    return raiz


def dar_permiso(ruta):
    modo = os.lstat(ruta).st_mode
    if stat.S_ISLNK(modo):
        return
    if stat.S_ISDIR(modo):
        os.chmod(ruta, modo | 0o700)
        for nombre in os.listdir(ruta):
            dar_permiso(os.path.join(ruta, nombre))
    else:
        os.chmod(ruta, modo | 0o600)


def borrar(raiz):
    try:
        dar_permiso(raiz)
        shutil.rmtree(raiz)
    except OSError as e:
        sys.stderr.write("no se pudo borrar %s: %s\n" % (raiz, e))
        return False
    return True


def main(argv):
    if len(argv) != 2:
        sys.stderr.write("uso: trazas.py <resultados.json>\n")
        return 2
    try:
        with open(argv[1], encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError) as e:
        sys.stderr.write("no se pudo leer el JSON: %s\n" % e)
        return 1
    resultados = [incorporar(c) for c in corridas(datos)]
    incorporadas = sum(1 for modelo, _ in resultados if modelo)
    if any(cambio for _, cambio in resultados):
        try:
            guardar_json(argv[1], datos)
        except OSError as e:
            sys.stderr.write("no se pudo guardar el JSON: %s\n" % e)
            return 1
    raices = []
    for corrida in corridas(datos):
        raiz = raiz_borrable(corrida.get("tracePath"))
        if raiz and raiz not in raices:
            raices.append(raiz)
    borradas = sum(1 for r in raices if borrar(r))
    print("corridas con uso por modelo incorporado: %d; raíces temporales borradas: %d" % (incorporadas, borradas))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
