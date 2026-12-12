import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from orquesta_platform import processes_using_many, which
from orquesta_registro import env_value, list_worktrees

USO = "usage: orquesta tasks [--all] [--json]"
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


def entradas_de(directorio=None):
    executable = which("git")
    entries = list_worktrees(executable, directorio) if executable else None
    return entries or None


def worktrees_vinculados(entries):
    return [
        {"ruta": entrada["worktree"], "rama": entrada.get("branch", "")[len("refs/heads/"):] or None}
        for entrada in entries[1:]
    ]


def base_de_comparacion(cwd=None):
    defecto = git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], cwd=cwd)
    if defecto is None:
        origin_main = git(["rev-parse", "--verify", "--quiet", "origin/main"], cwd=cwd)
        defecto = "origin/main" if origin_main else "origin/master"
    return defecto if git(["rev-parse", "--verify", "--quiet", defecto], cwd=cwd) else None


def commits_por_delante(ruta, base):
    if base is None:
        return None
    cuenta = git(["rev-list", "--count", f"{base}..HEAD"], cwd=ruta)
    return int(cuenta) if cuenta is not None else None


def tiene_cambios(ruta):
    estado = git(["status", "--porcelain"], cwd=ruta)
    return None if estado is None else bool(estado)


def consultar_prs(ramas, cwd=None):
    gh = which("gh")
    if not gh:
        return None
    limite = env_value("ORQUESTA_PR_LIMIT", "300")
    with ThreadPoolExecutor(max_workers=max(1, min(8, len(ramas)))) as pool:
        listas = list(pool.map(lambda rama: prs_de_la_rama(gh, rama, limite, cwd), ramas))
    return None if None in listas else [pr for lista in listas for pr in lista]


def prs_de_la_rama(gh, rama, limite, cwd):
    try:
        resultado = subprocess.run(
            [
                gh, "pr", "list", "--state", "all", "--head", rama, "--limit", limite, "--json",
                "number,state,isDraft,headRefName,statusCheckRollup",
            ],
            cwd=cwd,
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
    return "green" if len(revisiones) < 100 and "SUCCESS" in valores and valores <= {"SUCCESS", "NEUTRAL", "SKIPPED"} else None


def construir_fila(worktree, base, prs, uso, repo=None):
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
        "en_uso": bool(uso[ruta]) if existe and uso is not None else None,
        "repo": repo,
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


def textos_de(fila, hay_gh, con_repo):
    cambios = SIN_DATO if fila["cambios"] is None else ("yes" if fila["cambios"] else "no")
    adelante = SIN_DATO if fila["adelante"] is None else str(fila["adelante"])
    uso = SIN_DATO if fila["en_uso"] is None else ("in use" if fila["en_uso"] else "")
    textos = (
        fila["nombre"],
        fila["rama"] or "(detached)",
        cambios,
        adelante,
        texto_de_pr(fila, hay_gh),
        fila["ci"] or SIN_DATO,
        uso,
    )
    return textos + (os.path.basename(fila["repo"].rstrip("/\\")),) if con_repo else textos


def imprimir_tabla(filas, repos_con_gh, con_repo):
    encabezados = ENCABEZADOS + (("REPO",) if con_repo else ())
    renglones = [encabezados] + [textos_de(fila, fila["repo"] in repos_con_gh, con_repo) for fila in filas]
    anchos = [max(len(renglon[i]) for renglon in renglones) for i in range(len(encabezados))]
    for renglon in renglones:
        linea = "  ".join(texto.ljust(ancho) for texto, ancho in zip(renglon, anchos)).rstrip()
        print(linea)


def repositorios_registrados():
    import orquesta_ledger

    try:
        return orquesta_ledger.repositories()
    except (OSError, sqlite3.Error, ValueError):
        print("orquesta tasks: could not read the task ledger; listing the current repository only", file=sys.stderr)
        return []


def repositorios_a_listar(todos):
    actual = entradas_de()
    candidatos = []
    if actual is not None:
        candidatos.append((actual[0]["worktree"], actual))
    if todos:
        candidatos += [(ruta, None) for ruta in repositorios_registrados()]
    vistos = set()
    unicos = []
    for ruta, entradas in candidatos:
        real = os.path.realpath(ruta)
        if real in vistos or not os.path.isdir(ruta):
            continue
        vistos.add(real)
        unicos.append((ruta, entradas))
    return actual is not None, unicos


def reunir(ruta, entradas):
    entradas = entradas or entradas_de(ruta)
    if not entradas:
        return {"repo": ruta, "worktrees": [], "base": None, "prs": None}
    repo = entradas[0]["worktree"]
    worktrees = worktrees_vinculados(entradas)
    if not worktrees:
        return {"repo": repo, "worktrees": [], "base": None, "prs": None}
    return {
        "repo": repo, "worktrees": worktrees,
        "base": base_de_comparacion(repo),
        "prs": consultar_prs([worktree["rama"] for worktree in worktrees if worktree["rama"]], repo),
    }


def main(argumentos):
    if argumentos in (["--help"], ["-h"]):
        print(USO)
        return 0
    opciones = set(argumentos)
    if len(opciones) != len(argumentos) or not opciones <= {"--json", "--all"}:
        print(f"orquesta tasks: unknown option\n{USO}", file=sys.stderr)
        return 2
    todos = "--all" in opciones
    en_repositorio, repositorios = repositorios_a_listar(todos)
    if not todos and not en_repositorio:
        print("orquesta tasks: run this command inside a Git repository", file=sys.stderr)
        return 1
    with ThreadPoolExecutor(max_workers=min(8, len(repositorios) or 1)) as pool:
        grupos = list(pool.map(lambda par: reunir(*par), repositorios))
    rutas = [worktree["ruta"] for grupo in grupos for worktree in grupo["worktrees"]]
    uso = processes_using_many(rutas)
    filas = [
        construir_fila(worktree, grupo["base"], grupo["prs"], uso, grupo["repo"])
        for grupo in grupos for worktree in grupo["worktrees"]
    ]
    if "--json" in opciones:
        print(json.dumps(filas, ensure_ascii=False, indent=2))
    elif not filas:
        print("No linked worktrees")
    else:
        con_gh = {grupo["repo"] for grupo in grupos if grupo["prs"] is not None}
        imprimir_tabla(filas, con_gh, todos)
    return 0
