"""Locate and rename repository symbols with the project's language tools."""

import argparse
import ast
import codecs
import hashlib
import io
import difflib
import json
import keyword
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tokenize
import unicodedata
from contextlib import contextmanager
from pathlib import Path

import orquesta_policy as policy
from orquesta_workflow import guard_worktree

JS_EXTENSIONS = {".ts", ".tsx", ".cts", ".mts", ".js", ".jsx", ".mjs", ".cjs"}


def location(value):
    try:
        file, row, column = value.rsplit(":", 2)
        row, column = int(row), int(column)
        if not file or min(row, column) < 1:
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("expected file:line:column with one-based positions")
    return file, row, column


def sources(root, suffixes):
    entries = policy.split_paths(policy.git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z"))
    return sorted({p for p in entries if Path(p).suffix in suffixes
                   and not {"node_modules", ".venv", "__pycache__"}.intersection(Path(p).parts) and (root / p).is_file()
                   and (root / p).resolve() == root / p})


def file_stamp(path):
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode


def line_offset(text, row, column):
    lines = text.split("\n")
    if row > len(lines) or column > len(lines[row - 1].rstrip("\r")):
        raise policy.WorkflowError("Position is outside the file.")
    return sum(len(line) + 1 for line in lines[:row - 1]) + column - 1


def rope_report(root, request):
    try:
        import rope
        from rope.base import exceptions
        from rope.base.fscommands import FileSystemCommands
        from rope.base.project import Project
        from rope.contrib.findit import find_definition, find_occurrences
        from rope.refactor.rename import Rename
    except ImportError as exc:
        raise policy.WorkflowError(f"Rope is unavailable in {sys.executable}: {exc}. Install the missing dependency in the project Python environment.") from exc
    name = request["to"]
    if name and (not name.isidentifier() or keyword.iskeyword(name)):
        raise policy.WorkflowError("Choose a valid Python identifier.")
    if name and name != unicodedata.normalize("NFKC", name):
        raise policy.WorkflowError("Choose a Python identifier in NFKC normal form to avoid a binding collision.")

    class PythonSourceFiles(FileSystemCommands):
        def read(self, path):
            data = super().read(path)
            return data[len(codecs.BOM_UTF8):] if data.startswith(codecs.BOM_UTF8) else data

    project = Project(str(root), ropefolder=None, fscommands=PythonSourceFiles())
    try:
        resource = project.get_file(request["file"])
        source = resource.read()
        offset = line_offset(source, request["line"], request["column"])
        rename = Rename(project, resource, offset)
        symbol = rename.old_name
        allowed = [project.get_file(p) for p in request["files"]]
        occurrences = find_occurrences(project, resource, offset, unsure=True, resources=allowed)
        definition = find_definition(project, source, offset, resource=resource)
        references = []
        uncertain = False
        selected = False
        for item in occurrences:
            if item.unsure:
                uncertain = True
                continue
            start, end = item.region
            text = item.resource.read()
            if text[start:end] != symbol:
                raise policy.WorkflowError("Rope returned a reference that could not be validated.")
            if item.resource.path == request["file"] and start <= offset < end:
                selected = True
            is_definition = definition and item.resource == definition.resource and start == definition.offset
            references.append({"path": item.resource.path, "kind": "definition" if is_definition else "reference", "line": item.lineno,
                               "column": start - text.rfind("\n", 0, start)})
        if not selected:
            raise policy.WorkflowError("Place the cursor inside a resolved Python identifier.")
        if name and name != symbol:
            expected = {}
            for path, edits in grouped(references).items():
                expected[path] = replace_refs(project.get_file(path).read(), edits, symbol, name)
            planned = rename.get_changes(name, resources=allowed)
            if any(not hasattr(change, "new_contents") for change in planned.changes):
                raise policy.WorkflowError("Module and resource renames are outside this command's scope.")
            if {change.resource.path: change.new_contents for change in planned.changes} != expected:
                raise policy.WorkflowError("Rope requires edits beyond the validated references.")
        warnings = ["Rope found dynamically unresolved references."] if uncertain else []
        affected = set(grouped(references))
        for path in request["files"]:
            try:
                line = dynamic_python_access(project.get_file(path).read(), path, symbol, path in affected)
            except SyntaxError:
                warnings.append(f"Cannot inspect runtime symbol lookups in {path}.")
                continue
            if line:
                warnings.append(f"Runtime name lookup at {path}:{line} needs manual review.")
        return {"engine": "rope", "version": rope.VERSION, "symbol": symbol, "references": references,
                "incomplete": bool(warnings), "warnings": warnings}
    except (exceptions.RopeError, SyntaxError) as exc:
        raise policy.WorkflowError(str(exc)) from exc
    finally:
        project.close()


def grouped(references):
    result = {}
    for ref in references:
        result.setdefault(ref["path"], []).append(ref)
    return result


def engine_report(root, request, python):
    if python:
        interpreter = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        command = [str(interpreter) if interpreter.is_file() else sys.executable, "-B", __file__, "--rope"]
    else:
        command = ["node", str(Path(__file__).with_name("orquesta_typescript.cjs"))]
    try:
        run = subprocess.run(command, cwd=root, input=json.dumps(request), capture_output=True,
                             encoding="utf-8", errors="replace", timeout=90)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise policy.WorkflowError(f"Could not run the symbol engine: {exc}") from exc
    if run.returncode:
        raise policy.WorkflowError(run.stderr.strip() or "The symbol engine failed.")
    try:
        return json.loads(run.stdout)
    except ValueError as exc:
        raise policy.WorkflowError("Invalid response from the symbol engine.") from exc


def replace_refs(before, references, symbol, new_name):
    lines = before.split("\n")
    for ref in sorted(references, key=lambda item: (item["line"], item["column"]), reverse=True):
        row, start = ref["line"] - 1, ref["column"] - 1
        if not 0 <= row < len(lines) or start < 0 or lines[row][start:start + len(symbol)] != symbol:
            raise policy.WorkflowError("A reference changed during analysis. Run the command again.")
        replacement = ref.get("prefix", "") + new_name + ref.get("suffix", "")
        lines[row] = lines[row][:start] + replacement + lines[row][start + len(symbol):]
    return "\n".join(lines)


def unified(path, before, after):
    old_path = json.dumps("a/" + path, ensure_ascii=False)
    new_path = json.dumps("b/" + path, ensure_ascii=False)
    parts = difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                 fromfile=old_path, tofile=new_path)
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in parts)


def is_test(path):
    name = Path(path).name
    return name.startswith("test_") or name.endswith("_test.py") or any(s in name for s in (".spec.", ".test.")) or (
        any(p in ("test", "tests", "__tests__") for p in Path(path).parts[:-1]))


def dynamic_python_access(text, path, symbol, affected):
    """Flag runtime lookups which the static engine cannot bind to an identifier."""
    tree = ast.parse(text, filename=path)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        name = node.func.id
        if affected and name in ("globals", "locals", "vars", "eval", "exec"):
            return node.lineno
        if name in ("getattr", "setattr", "delattr", "hasattr") and len(node.args) > 1:
            key = node.args[1]
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                if key.value == symbol:
                    return node.lineno
            else:
                return node.lineno
    return None


def write_blob(path, content, mode):
    with path.open("xb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    path.chmod(mode)


@contextmanager
def rename_lock(path):
    # An OS lock is released even if the CLI is terminated mid-rename.
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                if stream.seek(0, os.SEEK_END) == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise policy.WorkflowError("Another rename is being applied in this worktree.") from exc
        yield


def git_state(root):
    head = policy.git_text(root, "rev-parse", "--verify", "HEAD", required=False)
    index = hashlib.sha256(policy.git(root, "ls-files", "--stage", "-z")).hexdigest()
    return {"head": head, "index": index}


def matches(path, digest, mode):
    return (not path.is_symlink() and path.is_file() and stat.S_IMODE(path.stat().st_mode) == mode
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest)


def present(path):
    return os.path.lexists(path)


def link_exclusive(source, target):
    # A regular rename/replace could discard a save made between our check and publication.
    # link() atomically fails if an editor has already populated the destination.
    if source.is_symlink():
        os.symlink(os.readlink(source), target)
    else:
        os.link(source, target)


def publish_source(target, original, prepared, published, before, mode):
    # Capture the *actual* inode atomically, then check its content and permissions.
    os.rename(target, original)
    if not matches(original, hashlib.sha256(before).hexdigest(), mode):
        raise policy.WorkflowError(f"A target changed before replacement: {target.name}")
    link_exclusive(prepared, target)
    published.touch()


def recover_target(target, original, candidate, displaced, published, replacement, mode):
    if not present(original):
        return True  # This target was never moved.
    if present(displaced) and not matches(displaced, replacement, mode):
        if not present(target):
            link_exclusive(displaced, target)
        return False
    if present(target) and not target.is_symlink() and not original.is_symlink() and target.samefile(original):
        return True  # A prior recovery completed this target.
    if present(target):
        if present(displaced) or not matches(target, replacement, mode) or not target.samefile(candidate):
            return False
        # Recheck what we actually removed. A concurrent save at this point survives in Git.
        os.rename(target, displaced)
        if not matches(displaced, replacement, mode):
            if not present(target):
                link_exclusive(displaced, target)
            return False
    elif published.exists() and not present(displaced):
        return False  # A user removed the published target.
    link_exclusive(original, target)
    return True


def recover(root, journal):
    transaction = json.loads(journal.read_text(encoding="utf-8"))
    if not isinstance(transaction, dict) or transaction.get("version") != 2:
        raise policy.WorkflowError(f"Earlier rename recovery needs manual inspection. Original copies are in {journal}.")
    directory = transaction["directory"]
    if not isinstance(directory, str) or not re.fullmatch(r"rename-[A-Za-z0-9_-]+", directory):
        raise policy.WorkflowError(f"Invalid rename recovery directory in {journal}.")
    storage = journal.parent / directory
    if storage.resolve() != storage or not storage.is_dir():
        raise policy.WorkflowError(f"Inspect the missing or moved rename recovery directory for {journal}.")
    if transaction["git"] != git_state(root):
        raise policy.WorkflowError(f"HEAD or the Git index changed. Inspect the private recovery copies in {storage}.")
    preserved = []
    for i, record in reversed(list(enumerate(transaction["targets"]))):
        relative = Path(record["path"])
        path = root / relative
        if (relative.is_absolute() or ".." in relative.parts or ".git" in relative.parts
                or relative.suffix not in JS_EXTENSIONS | {".py"} or path.parent.resolve() != path.parent):
            preserved.append(record["path"])
            continue
        try:
            restored = recover_target(path, storage / f"{i}.before", storage / f"{i}.new", storage / f"{i}.rollback",
                                      storage / f"{i}.published", record["replacement"], record["mode"])
        except OSError:
            restored = False
        if not restored:
            preserved.append(record["path"])
    if preserved:
        raise policy.WorkflowError("Concurrent edits preserved in " + ", ".join(preserved)
                                   + f". Inspect private recovery copies in {storage} and journal {journal}.")
    journal.unlink()
    shutil.rmtree(storage)


def write_changes(root, edits, journal):
    journal.parent.mkdir(parents=True, exist_ok=True)
    storage = Path(tempfile.mkdtemp(prefix="rename-", dir=journal.parent))
    records = [{"path": path, "replacement": hashlib.sha256(after).hexdigest(), "mode": mode}
               for path, _, after, mode in edits]
    transaction = {"version": 2, "directory": storage.name, "git": git_state(root), "targets": records}
    try:
        for i, (path, _, after, mode) in enumerate(edits):
            if (root / path).stat().st_dev != storage.stat().st_dev:
                raise policy.WorkflowError("Rename requires project sources and their private Git recovery directory on the same filesystem.")
            write_blob(storage / f"{i}.new", after, mode)
        policy.write_json(journal, transaction)
        for i, (path, before, _, mode) in enumerate(edits):
            target = root / path
            if target.resolve() != target:
                raise policy.WorkflowError(f"A target changed before publication: {path}")
            publish_source(target, storage / f"{i}.before", storage / f"{i}.new",
                           storage / f"{i}.published", before, mode)
        # A pre-existing open descriptor may have changed the displaced inode during publication.
        for i, (path, before, after, mode) in enumerate(edits):
            if (not matches(storage / f"{i}.before", hashlib.sha256(before).hexdigest(), mode) or
                    not matches(root / path, hashlib.sha256(after).hexdigest(), mode)):
                raise policy.WorkflowError(f"A target changed during publication: {path}")
        if transaction["git"] != git_state(root):
            raise policy.WorkflowError("HEAD or the Git index changed during the rename.")
        journal.unlink()
    except BaseException:
        if journal.exists():
            recover(root, journal)
        else:
            shutil.rmtree(storage)
        raise
    shutil.rmtree(storage)


def analyze(command, args):
    root = policy.repo_root()
    given, line, column = args.location
    target = Path(os.path.abspath(given))
    if target != target.resolve() or root not in target.parents:
        raise policy.WorkflowError("Choose a regular repository file without symlinks.")
    file = target.relative_to(root).as_posix()
    python = target.suffix == ".py"
    suffixes = {".py"} if python else JS_EXTENSIONS
    paths = sources(root, suffixes)
    if file not in paths:
        raise policy.WorkflowError("Choose a Git-visible Python or TypeScript/JavaScript source file.")
    new_name = getattr(args, "to", None)
    if command == "rename" and not new_name:
        raise policy.WorkflowError("Choose a nonempty identifier.")
    apply = getattr(args, "apply", False)
    if apply:
        guard_worktree(root)
        git_dir = policy.git_path(root, "--git-dir")
        journal = git_dir / "orquesta" / "rename-transaction.json"
        lock = git_dir / "orquesta-rename.lock"
        if journal.exists():
            with rename_lock(lock):
                if journal.exists():
                    recover(root, journal)
    stamps = {p: file_stamp(root / p) for p in paths} if apply else {}
    report = engine_report(root, {"file": file, "line": line, "column": column,
                                  "to": new_name, "files": paths, "impact": command == "impact"}, python)
    symbol = report["symbol"]
    refs = sorted(report["references"], key=lambda r: (r["path"], r["line"], r["column"]))
    if not refs or not set(r["path"] for r in refs) <= set(paths):
        raise policy.WorkflowError("No complete, editable references were found at this position.")
    by_file = grouped(refs)
    scope = "Static references in Git-visible project sources. Test files are direct references only."
    report.update(references=refs, tests=sorted(p for p in by_file if is_test(p)), scope=scope, status="analyzed")
    if command == "impact":
        return report
    if new_name == symbol:
        raise policy.WorkflowError("The new name is identical to the current symbol.")
    patches = []
    edits = []
    old_literal = re.compile(r"""(["'`])""" + re.escape(symbol) + r"\1")
    collision = re.compile(r"(?<![\w$])" + re.escape(new_name) + r"(?![\w$])")
    residuals = []
    other_mentions = []
    old_word = re.compile(r"(?<![\w$])" + re.escape(symbol) + r"(?![\w$])")
    for p in paths:
        data = (root / p).read_bytes()
        if python:
            try:
                encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
                codec = codecs.lookup(encoding).name
            except (SyntaxError, LookupError) as exc:
                raise policy.WorkflowError(f"Cannot determine the Python source encoding of {p}: {exc}") from exc
            if codec not in ("utf-8", "utf-8-sig"):
                raise policy.WorkflowError(f"Rename requires UTF-8 Python sources. {p} declares {encoding}.")
        text = data.decode("utf-8-sig")
        if (p in by_file or report.get("global_scope")) and collision.search(unicodedata.normalize("NFKC", text) if python else text):
            report["incomplete"] = True
            report["warnings"].append(f"The new name already occurs in {p}. Check for scope collisions.")
        if p in by_file:
            after = replace_refs(text, by_file[p], symbol, new_name)
            bom = "\ufeff" if data.startswith(b"\xef\xbb\xbf") else ""
            patches.append(unified(p, bom + text, bom + after))
            if apply:
                edits.append((p, data, (bom + after).encode("utf-8"), stamps[p][3] & 0o7777))
        resolved = {(ref["line"], ref["column"]) for ref in by_file.get(p, [])}
        for i, source in enumerate(text.splitlines(), 1):
            for match in old_word.finditer(source):
                if (i, match.start() + 1) not in resolved:
                    other_mentions.append({"path": p, "line": i, "column": match.start() + 1})
            if old_literal.search(source):
                residuals.append({"path": p, "line": i})
    if other_mentions:
        report["warnings"].append(f"{len(other_mentions)} textual occurrence(s) are outside resolved references.")
    if residuals:
        report["incomplete"] = True
        report["warnings"].append("Exact-name string literals may be dynamic references. Inspect them before renaming.")
    report.update(patch="".join(patches), literal_mentions=residuals, other_mentions=other_mentions, status="preview")
    if apply:
        if report["incomplete"]:
            raise policy.WorkflowError("Rename needs manual review: " + " ".join(report["warnings"]))
        with rename_lock(lock):
            if sources(root, suffixes) != paths or any(file_stamp(root / p) != stamp for p, stamp in stamps.items()):
                raise policy.WorkflowError("Repository sources changed during analysis. Run the command again.")
            if journal.exists():
                raise policy.WorkflowError("A previous rename needs recovery. Run the command again.")
            write_changes(root, edits, journal)
        report["status"] = "applied"
    return report


def main(command, argv):
    parser = argparse.ArgumentParser(prog="orquesta " + command)
    parser.add_argument("location", type=location, help="file:line:column (one-based Unicode character positions)")
    parser.add_argument("--json", action="store_true", help="emit machine-readable evidence")
    if command == "rename":
        parser.add_argument("--to", required=True, metavar="NAME")
        parser.add_argument("--apply", action="store_true", help="apply a complete preview in the task worktree")
    args = parser.parse_args(argv)
    try:
        result = analyze(command, args)
    except (policy.WorkflowError, OSError, UnicodeError) as exc:
        print(f"orquesta {command}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"{result['symbol']} · {result['engine']} {result['version']} · {result['status']}")
        print(result["scope"])
        for ref in result["references"]:
            label = ref.get("kind", "reference")
            if ref.get("rename_edit") is False:
                label += f" (usage via {ref['spelling']})"
            print(f"{ref['path']}:{ref['line']}:{ref['column']} {label}")
        if result["tests"]:
            print("Test files referencing this symbol: " + ", ".join(result["tests"]))
        for warning in result["warnings"]:
            print("Warning: " + warning)
        if command == "rename":
            print(result["patch"], end="")
            if result["status"] == "applied":
                print("Run the project's checks and orquesta verify for this change.")
    return 0


if __name__ == "__main__" and sys.argv[1:] == ["--rope"]:
    try:
        print(json.dumps(rope_report(Path.cwd(), json.load(sys.stdin))))
    except (policy.WorkflowError, OSError, UnicodeError, ValueError) as error:
        sys.exit(str(error))
