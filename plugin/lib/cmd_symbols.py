"""Locate and rename repository symbols with the project's language tools."""

import argparse
import ast
import base64
import hashlib
import difflib
import json
import keyword
import os
import re
import subprocess
import sys
import tempfile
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
        from rope.base.project import Project
        from rope.contrib.findit import find_definition, find_occurrences
        from rope.refactor.rename import Rename
    except ImportError:
        raise policy.WorkflowError("Rope is unavailable. Use a project Python environment with rope installed.")
    name = request["to"]
    if name and (not name.isidentifier() or keyword.iskeyword(name)):
        raise policy.WorkflowError("Choose a valid Python identifier.")
    project = Project(str(root), ropefolder=None)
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
        for path in grouped(references):
            line = dynamic_python_access(project.get_file(path).read(), path, symbol, True)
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
            elif affected or any(isinstance(part, ast.Constant) and isinstance(part.value, str)
                                 and part.value and part.value in symbol for part in ast.walk(key)):
                return node.lineno
    return None


def replace_file(path, content, mode):
    fd, tmp = tempfile.mkstemp(prefix=".orquesta-rename-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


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


def recover(root, journal, records=None):
    if records is None:
        records = json.loads(journal.read_text(encoding="utf-8"))
    preserved = []
    for record in reversed(records):
        path = root / record["path"]
        original = base64.b64decode(record["original"], validate=True)
        relative = Path(record["path"])
        if (relative.is_absolute() or ".." in relative.parts or ".git" in relative.parts
                or relative.suffix not in JS_EXTENSIONS | {".py"} or root not in path.resolve().parents
                or path.resolve() != path or not path.is_file()):
            preserved.append(record["path"])
            continue
        current = path.read_bytes()
        if current == original:
            continue
        if hashlib.sha256(current).hexdigest() == record["replacement"]:
            replace_file(path, original, record["mode"])
        else:
            preserved.append(record["path"])
    if preserved:
        raise policy.WorkflowError("Concurrent edits preserved in " + ", ".join(preserved)
                                   + f". Original copies are in the private recovery file {journal}.")
    journal.unlink()


def write_changes(root, edits, journal):
    # The per-worktree journal is atomically written with user-only permissions outside the working tree.
    # Each replacement is atomic on its own filesystem. A subsequent apply recovers a killed process.
    records = [{"path": path, "original": base64.b64encode(before).decode("ascii"),
                "replacement": hashlib.sha256(after).hexdigest(), "mode": mode}
               for path, before, after, mode in edits]
    policy.write_json(journal, records)
    attempted = 0
    try:
        for path, before, after, mode in edits:
            target = root / path
            if target.resolve() != target or target.read_bytes() != before:
                raise policy.WorkflowError("A target changed before replacement: " + path)
            attempted += 1
            replace_file(target, after, mode)
        journal.unlink()
    except BaseException:
        recover(root, journal, records[:attempted])
        raise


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
                                  "to": new_name, "files": paths}, python)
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
        text = data.decode("utf-8-sig")
        if (p in by_file or report.get("global_scope")) and collision.search(text):
            report["incomplete"] = True
            report["warnings"].append(f"The new name already occurs in {p}. Check for scope collisions.")
        if p in by_file:
            after = replace_refs(text, by_file[p], symbol, new_name)
            bom = "\ufeff" if data.startswith(b"\xef\xbb\xbf") else ""
            patches.append(unified(p, bom + text, bom + after))
            if apply:
                edits.append((p, data, (bom + after).encode("utf-8"), stamps[p][3] & 0o7777))
        if python and p not in by_file:
            try:
                dynamic = dynamic_python_access(text, p, symbol, False)
            except SyntaxError:
                dynamic = None
                report["incomplete"] = True
                report["warnings"].append(f"Cannot inspect runtime symbol lookups in {p}.")
            if dynamic:
                report["incomplete"] = True
                report["warnings"].append(f"Runtime name lookup at {p}:{dynamic} needs manual review.")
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
            print(f"{ref['path']}:{ref['line']}:{ref['column']} {ref.get('kind', 'reference')}")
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
