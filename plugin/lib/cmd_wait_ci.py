import json
import math
import subprocess
import sys
import time

from orquesta_platform import which

USO = """usage: orquesta wait-ci <pr> [--sha <sha>] [--require <check>] [--interval <s>] [--max-minutes <m>]

exit codes:
  0   the checks pass
  1   a check fails
  2   timed out while waiting
  3   gh cannot read the PR or its checks
  64  invalid arguments"""
SALIDA_USO = 64
SALIDA_GH = 3
FALLAS_SEGUIDAS = 3
BUCKETS_FALLIDOS = ("fail", "cancel")


def leer_argumentos(argumentos):
    if not argumentos or argumentos[0].startswith("-"):
        return None
    opciones = {"pr": argumentos[0], "sha": None, "intervalo": 30.0, "max_min": 60.0, "required": []}
    resto = argumentos[1:]
    conversores = {"--sha": str, "--interval": float, "--max-minutes": float}
    claves = {"--sha": "sha", "--interval": "intervalo", "--max-minutes": "max_min"}
    while resto:
        if len(resto) >= 2 and resto[0] == "--require" and resto[1].strip():
            opciones["required"].append(resto[1])
            resto = resto[2:]
            continue
        if len(resto) < 2 or resto[0] not in conversores:
            return None
        try:
            opciones[claves[resto[0]]] = conversores[resto[0]](resto[1])
        except ValueError:
            return None
        resto = resto[2:]
    if not math.isfinite(opciones["intervalo"]) or not opciones["intervalo"] >= 0 or not opciones["max_min"] >= 0:
        return None
    return opciones


class GhAusente(Exception):
    pass


class GhFalla(Exception):
    pass


def ejecutar_gh(argumentos):
    gh = which("gh")
    if not gh:
        raise GhAusente("gh is not installed or not on PATH")
    try:
        resultado = subprocess.run(
            [gh, *argumentos], capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
        )
    except OSError as error:
        raise GhAusente(f"cannot run gh: {error}") from error
    try:
        return json.loads(resultado.stdout)
    except ValueError:
        detalle = resultado.stderr.strip() or resultado.stdout.strip()
        raise GhFalla(detalle or f"gh exited with code {resultado.returncode}") from None


def head_del_pr(pr):
    contenido = ejecutar_gh(["pr", "view", pr, "--json", "headRefOid"])
    head = contenido.get("headRefOid") if isinstance(contenido, dict) else None
    if not isinstance(head, str):
        raise GhFalla("unexpected output from gh pr view")
    return head


def checks_del_pr(pr):
    try:
        contenido = ejecutar_gh(["pr", "checks", pr, "--json", "name,state,bucket,link"])
    except GhFalla:
        return None
    return contenido if isinstance(contenido, list) and all(isinstance(check, dict) for check in contenido) else None


def evaluar(opciones):
    head = None
    if opciones["sha"]:
        head = head_del_pr(opciones["pr"])
        if not head.startswith(opciones["sha"]):
            return None, f"PR head is {head[:9]}, waiting for {opciones['sha'][:9]}"
    checks = checks_del_pr(opciones["pr"])
    if not checks:
        if checks is None and head is None:
            head_del_pr(opciones["pr"])
        return None, "PR has no checks yet"
    pendientes = [c for c in checks if c.get("bucket") == "pending"]
    if pendientes:
        return None, f"{len(pendientes)} of {len(checks)} checks pending"
    if any(c.get("bucket") in BUCKETS_FALLIDOS for c in checks):
        return checks, None
    incomplete = [name for name in opciones.get("required", []) if not any(
        check.get("name") == name and check.get("bucket") == "pass" for check in checks
    )]
    if incomplete:
        return None, "required checks without success: " + ", ".join(incomplete)
    if all(check.get("bucket") not in ("pass", *BUCKETS_FALLIDOS) for check in checks):
        return None, "no checks ran successfully"
    return checks, None


def informar(checks):
    fallidos = [c for c in checks if c.get("bucket") in BUCKETS_FALLIDOS]
    if not fallidos:
        print(f"Green: {len(checks)} checks")
        return 0
    print(f"{len(fallidos)} of {len(checks)} checks failed:")
    for check in fallidos:
        print(f"- {check.get('name')}: {check.get('link') or 'no link'}")
    return 1


def main(argumentos):
    if argumentos in (["--help"], ["-h"]):
        print(USO)
        return 0
    opciones = leer_argumentos(argumentos)
    if opciones is None:
        print(f"orquesta wait-ci: invalid arguments\n{USO}", file=sys.stderr)
        return SALIDA_USO
    limite = time.monotonic() + opciones["max_min"] * 60
    fallas = 0
    while True:
        try:
            checks, motivo = evaluar(opciones)
            fallas = 0
        except GhAusente as error:
            print(f"orquesta wait-ci: {error}", file=sys.stderr)
            return SALIDA_GH
        except GhFalla as error:
            fallas += 1
            if fallas >= FALLAS_SEGUIDAS:
                print(f"orquesta wait-ci: gh cannot read the PR or its checks: {error}", file=sys.stderr)
                return SALIDA_GH
            checks, motivo = None, f"gh failed: {error}"
        if checks is not None:
            return informar(checks)
        remaining = limite - time.monotonic()
        if remaining <= 0:
            print(f"orquesta wait-ci: timed out after {opciones['max_min']:g} min: {motivo}", file=sys.stderr)
            return 2
        time.sleep(min(opciones["intervalo"], remaining))
