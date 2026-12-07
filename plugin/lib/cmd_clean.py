import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from orquesta_platform import IS_WINDOWS, WorktreeRestoreError, in_use, native_path, pid_alive, processes_using_many, same_path, which
from orquesta_registro import RAZON_DE_BLOQUEO, SUFIJO_APARTE, config_value, env_value, list_worktrees

RAMAS_PROTEGIDAS_FIJAS = {"main", "master", "develop", "staging"}
MINUTOS_LOCK_VENCIDO = 30
TANDA_BORRADO_REMOTO = 50
SESSION_LOCK = re.compile(r"claude session [^ ]+ \(pid ([0-9]+) start .+\)")
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f"orquesta clean: {message}\n")


def minutes(text):
    if not re.fullmatch(r"[0-9]+", text):
        raise argparse.ArgumentTypeError("expected minutes as a non-negative integer")
    return int(text)


def leer_argumentos(argv):
    parser = ArgumentParser(prog="orquesta clean", allow_abbrev=False)
    parser.add_argument("--dry-run", action="store_true", help="show the changes cleanup would make")
    parser.add_argument("--remote", action="store_true", help="include merged branches on origin")
    parser.add_argument("--quiet", action="store_true", help="suppress routine notices")
    parser.add_argument("--every", type=minutes, metavar="MINUTES", help="run at most once per interval when cleanup is enabled")
    return parser.parse_args(argv)


def run(command, cwd=None):
    try:
        return subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="surrogateescape")
    except OSError as error:
        return subprocess.CompletedProcess(command, 1, "", str(error))


def checksum(data):
    # Match the 1.x POSIX cksum so both versions share the cleanup lock and timestamp.
    size = len(data)
    crc = 0
    for byte in data + size.to_bytes((size.bit_length() + 7) // 8, "little"):
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return crc ^ 0xFFFFFFFF


def preparar_rutas_de_estado(principal):
    tmp = Path(native_path(env_value("TMPDIR") or tempfile.gettempdir()))
    huella = checksum(os.fsencode(os.path.normcase(principal)))
    stem = tmp / f"orquesta-limpieza-{huella}"
    return stem.with_suffix(".lock"), stem.with_suffix(".marca")


def age(path):
    try:
        return time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return None


def marca_reciente(marca, cada):
    elapsed = age(marca) if cada is not None else None
    return elapsed is not None and elapsed < cada * 60


def adquirir_lock(lock):
    try:
        lock.mkdir()
    except FileExistsError:
        elapsed = age(lock)
        if elapsed is not None and elapsed <= MINUTOS_LOCK_VENCIDO * 60:
            return None
        try:
            lock.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            return None
        try:
            lock.mkdir()
        except FileExistsError:
            return None
    return lock.stat()


def soltar_lock(lock, own):
    try:
        current = lock.stat()
        if os.path.samestat(current, own) and current.st_mtime_ns == own.st_mtime_ns:
            lock.rmdir()
    except FileNotFoundError:
        pass


def branch_name(entrada):
    return entrada.get("branch", "")[len("refs/heads/"):]


def lock_de_sesion_vencida(motivo):
    match = SESSION_LOCK.fullmatch(motivo)
    return match is not None and not pid_alive(int(match[1]))


class Cleanup:
    def __init__(self, args, ejecutable_git, principal):
        self.args = args
        self.ejecutable_git = ejecutable_git
        self.principal = principal
        self.gh = which("gh")
        self.docker = which("docker")
        self.docker_ready = None
        self.aviso_uso_dado = False
        self.uso = None
        self.worktrees_borrados = 0
        self.ramas_locales_borradas = 0
        self.ramas_remotas_borradas = 0
        self.worktrees_abiertos = 0

    def git(self, *args, cwd=None):
        return run([self.ejecutable_git, *args], cwd=cwd or self.principal)

    def git_text(self, *args, cwd=None):
        result = self.git(*args, cwd=cwd)
        return result.stdout.strip() if result.returncode == 0 else ""

    def worktrees(self):
        return list_worktrees(self.ejecutable_git, self.principal) or []

    def informar(self, mensaje):
        if not self.args.quiet:
            print(mensaje)

    def error(self, mensaje):
        print(f"orquesta clean: {mensaje}", file=sys.stderr)

    def remote_prs(self, state, limit, fields):
        if not self.gh:
            return None
        result = run([self.gh, "pr", "list", "--state", state, "--limit", limit, "--json", fields],
                     cwd=self.principal)
        if result.returncode != 0:
            return None
        try:
            prs = json.loads(result.stdout)
        except ValueError:
            return None
        return prs if isinstance(prs, list) and all(isinstance(pr, dict) for pr in prs) else None

    def consultar_prs_fusionados(self):
        limite = env_value("ORQUESTA_PR_LIMIT", "2000" if self.args.remote else "300")
        prs = self.remote_prs("merged", limite, "headRefName,headRefOid")
        if prs is None:
            if self.gh:
                self.informar("Could not query GitHub. Continuing without PR data")
            return None
        fusionados = {}
        for pr in prs:
            nombre = pr.get("headRefName")
            oid = pr.get("headRefOid")
            if isinstance(nombre, str) and isinstance(oid, str) and OID.fullmatch(oid):
                fusionados.setdefault(nombre, set()).add(oid)
        return fusionados

    def es_protegida(self, rama):
        return rama == self.defecto or rama in RAMAS_PROTEGIDAS_FIJAS

    def es_ancestro(self, source, target):
        return self.git("merge-base", "--is-ancestor", source, target).returncode == 0

    def pr_fusionado(self, rama, sha):
        return any(
            sha == oid or self.es_ancestro(sha, oid)
            for oid in (self.fusionados or {}).get(rama, ())
        )

    def pr_fusionado_para_algun_candidato(self, rama, sha):
        if self.pr_fusionado(rama, sha):
            return True
        upstream = self.git_text("for-each-ref", "--format=%(upstream:lstrip=3)", f"refs/heads/{rama}")
        return bool(upstream and upstream != rama and self.pr_fusionado(upstream, sha))

    def fusionada(self, rama, sha):
        if self.fusionados is not None:
            return self.pr_fusionado_para_algun_candidato(rama, sha)
        tracking = self.git_text("for-each-ref", "--format=%(upstream:track)", f"refs/heads/{rama}")
        return tracking == "[gone]" and self.es_ancestro(sha, self.base)

    def borrar_recursos_docker(self, ruta):
        if not self.docker:
            return
        if self.docker_ready is None:
            self.docker_ready = run([self.docker, "info"], cwd=self.principal).returncode == 0
        if not self.docker_ready:
            return
        etiqueta = f"label=orquesta.worktree={os.path.basename(ruta)}"
        for listar, borrar in ((["ps", "-aq"], ["rm", "-f"]), (["volume", "ls", "-q"], ["volume", "rm"])):
            result = run([self.docker, *listar, "--filter", etiqueta], cwd=self.principal)
            if result.returncode == 0:
                for resource in result.stdout.split():
                    run([self.docker, *borrar, resource], cwd=self.principal)

    def listo_para_borrar(self, ruta, descripcion, rama=None):
        detalle = f"{ruta} (branch {rama})" if rama else ruta
        try:
            if IS_WINDOWS:
                ocupada = None if self.args.dry_run else in_use(ruta)
            else:
                ocupada = None if self.uso is None else bool(self.uso[ruta])
        except WorktreeRestoreError:
            raise
        except OSError as error:
            self.error(f"could not check worktree use for {ruta}: {error}")
            return False
        if ocupada is None:
            if not self.aviso_uso_dado:
                print("Could not determine worktree use. Keeping worktrees with unknown usage")
                self.aviso_uso_dado = True
            return False
        if ocupada:
            self.informar(f"{descripcion} but in use: {detalle}")
            return False
        estado = self.git("status", "--porcelain", cwd=ruta)
        if estado.returncode != 0 or estado.stdout:
            print(f"{descripcion} but has uncommitted changes: {detalle}")
            return False
        return True

    def codex_corriendo_en(self, ruta):
        git_dir = self.git_text("rev-parse", "--absolute-git-dir", cwd=ruta)
        if not git_dir:
            return True
        archivo_pid = Path(native_path(git_dir)) / "orquesta" / "codex.pid"
        try:
            pid = archivo_pid.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return False
        except (OSError, UnicodeError):
            return True
        return bool(re.fullmatch(r"[0-9]+", pid) and pid_alive(int(pid)))

    def borrar_worktree(self, ruta, rama, motivo=None, aparte=False):
        descripcion = "separate comparison" if aparte else f"branch {rama}"
        if self.args.dry_run:
            print(f"Would remove worktree {ruta} ({descripcion})")
            self.worktrees_borrados += 1
            return
        if motivo is not None:
            result = self.git("worktree", "unlock", "--", ruta)
            if result.returncode != 0:
                self.error(f"could not unlock worktree {ruta}: {result.stderr.strip()}")
                return
        flags = ("--force",) if aparte else ()
        result = self.git("worktree", "remove", *flags, "--", ruta)
        if result.returncode != 0:
            if motivo is not None and os.path.isdir(ruta):
                self.git("worktree", "lock", "--reason", motivo, "--", ruta)
            self.error(f"could not remove worktree {ruta}: {result.stderr.strip()}")
            return
        self.borrar_recursos_docker(ruta)
        if rama:
            self.git("branch", "-D", "--", rama)
        self.worktrees_borrados += 1
        print(f"Removed worktree {ruta} ({descripcion})")

    def evaluar_worktree(self, entrada, todos):
        ruta = entrada["worktree"]
        rama = branch_name(entrada)
        motivo = entrada.get("locked")
        if (not os.path.isdir(ruta) or self.es_protegida(rama)
                or same_path(ruta, self.principal)):
            return
        if motivo == RAZON_DE_BLOQUEO and ruta.endswith(SUFIJO_APARTE):
            tarea = ruta[:-len(SUFIJO_APARTE)]
            if any(same_path(tarea, worktree) for worktree in todos) or self.codex_corriendo_en(ruta):
                return
            self.borrar_worktree(ruta, None, motivo, aparte=True)
            return
        if not rama or "detached" in entrada or (motivo is not None and not lock_de_sesion_vencida(motivo)):
            self.informar(f"Worktree {ruta} is detached or locked. Keeping it")
            return
        sha = self.git_text("rev-parse", "--verify", "--quiet", f"refs/heads/{rama}^{{commit}}")
        if not sha or not self.fusionada(rama, sha):
            self.worktrees_abiertos += 1
            return
        if self.listo_para_borrar(ruta, "merged", rama):
            self.borrar_worktree(ruta, rama, motivo)

    def borrar_ramas_locales_sin_worktree(self):
        worktrees = self.worktrees()
        if not worktrees:
            return
        ocupadas = {branch_name(entrada) for entrada in worktrees}
        ramas = self.git_text("for-each-ref", "--format=%(objectname) %(refname:lstrip=2)", "refs/heads/")
        for linea in ramas.splitlines():
            sha, _, rama = linea.partition(" ")
            if rama in ocupadas or self.es_protegida(rama):
                continue
            if not (self.es_ancestro(sha, self.base) or self.pr_fusionado_para_algun_candidato(rama, sha)):
                continue
            if self.args.dry_run:
                print(f"Would remove branch {rama}")
            elif self.git("branch", "-D", "--", rama).returncode == 0:
                print(f"Removed branch {rama}")
            else:
                continue
            self.ramas_locales_borradas += 1

    def borrar_ramas_remotas_fusionadas(self):
        if self.fusionados is None:
            self.informar("--remote requires GitHub access through gh")
            return
        prs = self.remote_prs("open", "1000", "headRefName,baseRefName")
        if prs is None:
            self.informar("Could not list open PRs. Skipping remote branch cleanup")
            return
        abiertas = {pr.get(campo) for pr in prs for campo in ("headRefName", "baseRefName")
                    if isinstance(pr.get(campo), str)}
        remotas = self.git_text("for-each-ref", "--format=%(objectname) %(refname:lstrip=3)", "refs/remotes/origin/")
        candidatas = []
        for linea in remotas.splitlines():
            sha, _, rama = linea.partition(" ")
            if rama == "HEAD" or self.es_protegida(rama) or rama in abiertas or not self.pr_fusionado(rama, sha):
                continue
            candidatas.append((rama, sha))
        if self.args.dry_run:
            for rama, _ in candidatas:
                print(f"Would remove remote branch {rama}")
            self.ramas_remotas_borradas = len(candidatas)
            return
        for offset in range(0, len(candidatas), TANDA_BORRADO_REMOTO):
            tanda = candidatas[offset:offset + TANDA_BORRADO_REMOTO]
            leases = [f"--force-with-lease=refs/heads/{rama}:{sha}" for rama, sha in tanda]
            refs = [f":refs/heads/{rama}" for rama, _ in tanda]
            result = self.git("push", "--quiet", *leases, "origin", *refs)
            if result.returncode != 0:
                self.error(f"could not remove all remote branches in batch: {result.stderr.strip()}")
            self.ramas_remotas_borradas += sum(
                self.git("show-ref", "--verify", "--quiet", f"refs/remotes/origin/{rama}").returncode != 0
                for rama, _ in tanda
            )

    def actualizar_checkout_principal(self):
        actual = self.git_text("symbolic-ref", "--quiet", "--short", "HEAD")
        if actual != self.defecto or not self.git_text("rev-parse", "--verify", "--quiet", self.base):
            return
        if self.args.dry_run:
            atrasados = self.git_text("rev-list", "--count", f"HEAD..{self.base}")
            self.informar(f"Main checkout is {atrasados} commits behind {self.base}")
            return
        antes = self.git_text("rev-parse", "--short=9", "HEAD")
        if self.git("merge", "--ff-only", "--quiet", self.base).returncode == 0:
            despues = self.git_text("rev-parse", "--short=9", "HEAD")
            if antes != despues:
                self.informar(f"Main checkout updated: {antes}..{despues}")
        else:
            self.error("could not fast-forward the main checkout (conflicting changes or divergent history)")

    def imprimir_resumen(self):
        if self.args.quiet and not (self.worktrees_borrados or self.ramas_locales_borradas or self.ramas_remotas_borradas):
            return
        prefijo = "Dry run" if self.args.dry_run else "Cleanup"
        print(f"{prefijo}: {self.worktrees_borrados} worktrees, {self.ramas_locales_borradas} local branches, "
              f"{self.ramas_remotas_borradas} remote branches removed · {self.worktrees_abiertos} worktrees with open work")

    def ejecutar(self):
        if "origin" not in self.git_text("remote").splitlines():
            if not self.args.dry_run:
                self.git("worktree", "prune")
            self.informar("Repository has no origin remote. Only stale worktree records can be pruned")
            return
        if self.git("fetch", "--prune", "--quiet", "origin").returncode != 0:
            self.informar("Could not update origin. Using local references")
        defecto = self.git_text("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
        if not defecto:
            has_main = self.git("show-ref", "--verify", "--quiet", "refs/remotes/origin/main").returncode == 0
            defecto = "origin/main" if has_main else "origin/master"
        self.defecto = defecto[len("origin/"):] if defecto.startswith("origin/") else defecto
        self.base = f"origin/{self.defecto}"
        self.fusionados = self.consultar_prs_fusionados()
        if not self.args.dry_run:
            self.git("worktree", "prune")
        worktrees = self.worktrees()
        todos = [entrada["worktree"] for entrada in worktrees]
        self.uso = processes_using_many(todos[1:])
        for entrada in worktrees[1:]:
            self.evaluar_worktree(entrada, todos)
        self.borrar_ramas_locales_sin_worktree()
        if self.args.remote:
            self.borrar_ramas_remotas_fusionadas()
        self.actualizar_checkout_principal()
        self.imprimir_resumen()


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv):
    try:
        args = leer_argumentos(argv)
    except SystemExit as error:
        return error.code
    ejecutable_git = which("git")
    if not ejecutable_git:
        print("orquesta clean: git not found", file=sys.stderr)
        return 1
    worktrees = list_worktrees(ejecutable_git)
    if not worktrees:
        print("orquesta clean: run this command inside a Git repository", file=sys.stderr)
        return 1

    principal = worktrees[0]["worktree"]
    if args.every is not None and config_value("orquesta.cleanup", directory=principal, args=("--type=bool",)) != "true":
        return 0
    cleanup = Cleanup(args, ejecutable_git, principal)
    lock, marca = preparar_rutas_de_estado(principal)
    previous = signal.signal(signal.SIGTERM, interrupt)
    try:
        if marca_reciente(marca, args.every):
            return 0
        own = adquirir_lock(lock)
        if own is None:
            cleanup.informar("Cleanup is already running for this repository")
            return 0
        try:
            if marca_reciente(marca, args.every):
                return 0
            if not args.dry_run:
                marca.touch()
            cleanup.ejecutar()
        finally:
            soltar_lock(lock, own)
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        cleanup.error(str(error))
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous)
    return 0
