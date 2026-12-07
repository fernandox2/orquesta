import json
import os
import subprocess
import sys

from orquesta_platform import in_use, native_path, which
from orquesta_registro import SUFIJO_APARTE, env_value

USO = "usage: orquesta tasks [--json]"
SIN_DATO = "—"
FALLAS = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
PENDIENTES = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}
ENCABEZADOS = ("TASK", "BRANCH", "CHANGES", "AHEAD", "PR", "CI", "IN USE")


def git(argumentos, cwd=None):
    ejecutable = which("git")
    if not ejecutable:
        return None
    try:
        resultado = subprocess.run(
            [ejecutable, *argumentos], cwd=cwd, capture_output=True,
            encoding="utf-8", errors="surrogateescape", stdin=subprocess.DEVNULL,
        )
    except OSError:
        return None
    return resultado.stdout.strip() if resultado.returncode == 0 else None


def worktree_entries(salida):
    worktrees = []
    for bloque in salida.split("\0\0"):
        campos = {}
        for campo in bloque.split("\0"):
            clave, _, valor = campo.partition(" ")
            if clave:
                campos[clave] = valor
        if "worktree" in campos:
            campos["worktree"] = native_path(campos["worktree"])
            worktrees.append(campos)
    return worktrees


def listar_worktrees():
    salida = git(["worktree", "list", "--porcelain", "-z"])
    if salida is None:
        return None
    return [
        {"ruta": entrada["worktree"], "rama": entrada.get("branch", "")[len("refs/heads/"):] or None}
        for entrada in worktree_entries(salida)[1:]
        if not entrada["worktree"].endswith(SUFIJO_APARTE)
    ]


def base_de_comparacion():
    defecto = git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"])
    if defecto is None:
        defecto = "origin/main" if git(["rev-parse", "--verify", "--quiet", "origin/main"]) else "origin/master"
    return defecto if git(["rev-parse", "--verify", "--quiet", defecto]) else None


def commits_por_delante(ruta, base):
    if base is None:
        return None
    cuenta = git(["rev-list", "--count", f"{base}..HEAD"], cwd=ruta)
    return int(cuenta) if cuenta is not None else None


def tiene_cambios(ruta):
    estado = git(["status", "--porcelain"], cwd=ruta)
    return None if estado is None else bool(estado)


def consultar_prs():
    gh = which("gh")
    if not gh:
        return None
    limite = env_value("ORQUESTA_PR_LIMIT", "300")
    try:
        resultado = subprocess.run(
            [
                gh, "pr", "list", "--state", "all", "--limit", limite, "--json",
                "number,state,isDraft,headRefName,statusCheckRollup",
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
        )
        prs = json.loads(resultado.stdout)
    except (OSError, ValueError):
        return None
    if resultado.returncode != 0 or not isinstance(prs, list) or not all(isinstance(pr, dict) for pr in prs):
        return None
    return prs


def pr_de_la_rama(prs, rama):
    propios = [pr for pr in prs if pr.get("headRefName") == rama]
    if not propios:
        return None
    abiertos = [pr for pr in propios if pr.get("state") == "OPEN"]
    return max(abiertos or propios, key=lambda pr: pr.get("number", 0))


def estado_del_pr(pr):
    estado = pr.get("state")
    if estado == "OPEN":
        return "draft" if pr.get("isDraft") else "open"
    return {"MERGED": "merged", "CLOSED": "closed"}.get(estado, SIN_DATO)


def estado_del_ci(pr):
    revisiones = pr.get("statusCheckRollup") or []
    valores = set()
    for revision in revisiones:
        if revision.get("status") not in (None, "COMPLETED"):
            valores.add(revision["status"])
        else:
            valores.add(revision.get("conclusion") or revision.get("state") or "")
    if valores & FALLAS:
        return "red"
    if valores & PENDIENTES:
        return "running"
    return "green" if valores else None


def en_uso(ruta):
    try:
        return in_use(ruta)
    except OSError:
        return None


def construir_fila(worktree, base, prs):
    ruta = worktree["ruta"]
    existe = os.path.isdir(ruta)
    fila = {
        "nombre": os.path.basename(ruta),
        "ruta": ruta,
        "rama": worktree["rama"],
        "cambios": tiene_cambios(ruta) if existe else None,
        "adelante": commits_por_delante(ruta, base) if existe else None,
        "pr": None,
        "ci": None,
        "en_uso": en_uso(ruta) if existe else None,
    }
    pr = pr_de_la_rama(prs, worktree["rama"]) if prs is not None and worktree["rama"] else None
    if pr:
        fila["pr"] = {"numero": pr.get("number"), "estado": estado_del_pr(pr)}
        fila["ci"] = estado_del_ci(pr)
    return fila


def texto_de_pr(fila, hay_gh):
    if not hay_gh:
        return SIN_DATO
    return f"#{fila['pr']['numero']} {fila['pr']['estado']}" if fila["pr"] else "no PR"


def textos_de(fila, hay_gh):
    cambios = SIN_DATO if fila["cambios"] is None else ("yes" if fila["cambios"] else "no")
    adelante = SIN_DATO if fila["adelante"] is None else str(fila["adelante"])
    uso = SIN_DATO if fila["en_uso"] is None else ("in use" if fila["en_uso"] else "")
    return (
        fila["nombre"],
        fila["rama"] or "(detached)",
        cambios,
        adelante,
        texto_de_pr(fila, hay_gh),
        fila["ci"] or SIN_DATO,
        uso,
    )


def imprimir_tabla(filas, hay_gh):
    renglones = [ENCABEZADOS] + [textos_de(fila, hay_gh) for fila in filas]
    anchos = [max(len(renglon[i]) for renglon in renglones) for i in range(len(ENCABEZADOS))]
    for renglon in renglones:
        linea = "  ".join(texto.ljust(ancho) for texto, ancho in zip(renglon, anchos)).rstrip()
        print(linea)


def main(argumentos):
    if argumentos in (["--help"], ["-h"]):
        print(USO)
        return 0
    if argumentos not in ([], ["--json"]):
        print(f"orquesta tasks: unknown option\n{USO}", file=sys.stderr)
        return 2
    worktrees = listar_worktrees()
    if worktrees is None:
        print("orquesta tasks: run this command inside a Git repository", file=sys.stderr)
        return 1
    base = base_de_comparacion()
    prs = consultar_prs()
    filas = [construir_fila(worktree, base, prs) for worktree in worktrees]
    if argumentos == ["--json"]:
        print(json.dumps(filas, ensure_ascii=False, indent=2))
    elif not filas:
        print("No linked worktrees")
    else:
        imprimir_tabla(filas, prs is not None)
    return 0
