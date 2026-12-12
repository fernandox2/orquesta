"""Locate and rename repository symbols with the project's language tools."""

import argparse
import ast
import builtins
import codecs
import configparser
import doctest
import ctypes
import errno
import hashlib
import io
import importlib.machinery
import difflib
import json
import keyword
import os
import re
import shutil
import shlex
import stat
import subprocess
import sys
import tempfile
import textwrap
import tokenize
import unicodedata
from bisect import bisect_left
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import orquesta_policy as policy
import orquesta_rename_verify
from orquesta_workflow import guard_worktree

JS_EXTENSIONS = {".ts", ".tsx", ".cts", ".mts", ".js", ".jsx", ".mjs", ".cjs"}
TEXT_EXAMPLES = {".md", ".rst", ".txt"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico"}
PLAIN_INPUT_NAMES = {".gitignore", ".editorconfig", "LICENSE", "NOTICE"}
NODE_LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock"}
# Rope covers .py; notebooks, compiled modules, templates and alternate script
# formats can call the same API without producing locations in the language service.
OTHER_PYTHON_EXTENSIONS = {".pyw", ".pyc", ".pyo", ".pyz", ".pyzw", ".pyx", ".pxi", ".pxd",
                           ".pyd", ".so", ".pth", ".ipy", ".ipynb"}


def unverified_python_source(root, relative, executable):
    path = root / relative
    if (path.suffix.lower() in OTHER_PYTHON_EXTENSIONS
            or path.suffix.lower() in {".py", ".pyi"} and path.suffix != path.suffix.lower()
            or re.search(r"\.pyw?\.(?:in|j2|jinja2?|tmpl)$", path.name, re.I)):
        return True
    check_first_line = bool(path.suffix and not executable)
    if check_first_line and path.suffix.lower() not in TEXT_EXAMPLES:
        return False
    # Python scripts can be extensionless or executable with a custom suffix.
    # A symlink or unreadable script cannot establish an independent runtime.
    try:
        if path.is_symlink() or path.resolve() != path:
            return True
        if not path.is_file():
            return executable
        with path.open("rb") as stream:
            if check_first_line:
                first = stream.readline(4096)
                truncated = len(first) == 4096
                if first.startswith(codecs.BOM_UTF8):
                    first = first[len(codecs.BOM_UTF8):]
                return first.startswith(b"#!") and (truncated or
                       re.search(rb"\b(?:pythonw?|pypy)[0-9.]*\b", first, re.I) is not None)
            script = stream.read(65537)
    except OSError:
        return True
    if len(script) > 65536:
        return True  # A bounded prefix cannot establish what the rest of a launcher executes.
    if script.startswith(b"#!"):
        return bool(re.search(rb"\b(?:pythonw?|pypy)[0-9.]*\b", script, re.I))
    return bool(re.search(rb"\b(?:from\s+[.\w]+\s+import\s|import\s+[.\w]+|__import__\s*\()", script))


def location(value):
    try:
        file, row, column = value.rsplit(":", 2)
        row, column = int(row), int(column)
        if not file or min(row, column) < 1:
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("expected file:line:column with one-based positions")
    return file, row, column


def untracked_executable(path):
    if sys.platform != "win32":
        return os.access(path, os.X_OK)
    # Windows X_OK only tests existence. Native executable and script suffixes
    # (including configured PATHEXT entries) determine direct launchability.
    extensions = {".exe", ".com", ".bat", ".cmd", ".ps1"}
    extensions.update(item.strip().casefold() for item in os.environ.get("PATHEXT", "").split(";") if item.strip())
    return path.suffix.casefold() in extensions


def decoded_examples(raw):
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return raw.decode("utf-32")
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def module_names(paths):
    return {part for path in paths for part in Path(path).with_suffix("").parts if part.isidentifier()}


class PythonRenameScope:
    def __init__(self, paths, primitives=None, callables=None):
        self.names = module_names(paths)
        self.primitives = primitives or {}
        self.callables = callables or {}


def static_expression(expr, values, functions):
    # A literal computation or call to a proven literal-returning local
    # function cannot observe the spelling of a module binding.
    nodes = list(ast.walk(expr))
    callees = {node.func for node in nodes if isinstance(node, ast.Call)}
    for node in nodes:
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in functions or node.keywords:
                return False
        elif isinstance(node, ast.Name):
            if node.id not in values and not (node.id in functions and node in callees):
                return False
        elif not isinstance(node, (ast.Constant, ast.Compare, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Load,
                                   ast.cmpop, ast.operator, ast.unaryop, ast.boolop)):
            return False
    return True


def static_module_declarations(tree):
    """Prove import-time statements consist of declarations or literal data."""
    postponed = any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
                    and any(alias.name == "annotations" for alias in node.names) for node in tree.body)
    values, functions, declared = set(), set(), set()
    declarations_started = False
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if declarations_started:
                return False
            continue
        if isinstance(node, ast.Pass):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        declarations_started = True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.decorator_list or getattr(node, "type_params", None):
                return False
            args = node.args
            defaults = [*args.defaults, *(value for value in args.kw_defaults if value is not None)]
            if any(not isinstance(value, ast.Constant) for value in defaults):
                return False
            params = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
            annotations = [arg.annotation for arg in params if arg] + [node.returns]
            if not postponed and any(value and not isinstance(value, (ast.Name, ast.Constant)) for value in annotations):
                return False
            if node.name in declared:
                return False
            declared.add(node.name)
            parameters = {arg.arg for arg in params if arg}
            body = node.body
            if (not isinstance(node, ast.AsyncFunctionDef) and len(body) == 1 and isinstance(body[0], ast.Return)
                    and body[0].value and static_expression(body[0].value, values | parameters, functions - parameters)):
                functions.add(node.name)
            continue
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if (isinstance(node.value, ast.Constant) and all(isinstance(target, ast.Name) for target in targets)
                    and (not isinstance(node, ast.AnnAssign) or postponed or isinstance(node.annotation, (ast.Name, ast.Constant)))):
                for target in targets:
                    if target.id in declared:
                        return False
                    declared.add(target.id)
                    values.add(target.id)
                continue
        if isinstance(node, ast.Assert) and static_expression(node.test, values, functions):
            if not node.msg or static_expression(node.msg, values, functions):
                continue
        return False
    return True


def static_body_dependencies(tree, module, factory_available):
    """Prove ordinary function bodies and return the imported functions they call."""
    functions = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    literals = {target.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant)
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(target, ast.Name)}
    builtins = {"abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len", "list", "max", "min",
                "range", "reversed", "round", "set", "sorted", "str", "sum", "tuple", "zip"}
    imports = {}
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                if local in imports or local in functions or local in literals:
                    return None
                builtins.discard(local)
                if isinstance(stmt, ast.Import):
                    imports[local] = alias.name if alias.asname else local
                else:
                    parent = module.split(".")[:-1]
                    if stmt.level > len(parent):
                        return None
                    prefix = parent[:len(parent) - stmt.level + 1] if stmt.level else []
                    imports[local] = ".".join(filter(None, [*prefix, stmt.module, alias.name]))
    builtins -= functions | literals
    required = set()
    syntax = (ast.Return, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr, ast.If, ast.For, ast.Pass, ast.Break,
              ast.Continue, ast.Assert, ast.Name, ast.Constant, ast.Call, ast.keyword, ast.Attribute, ast.Subscript,
              ast.Slice, ast.Index, ast.Compare, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.IfExp, ast.List, ast.Tuple,
              ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension,
              ast.JoinedStr, ast.FormattedValue, ast.expr_context, ast.cmpop, ast.operator, ast.unaryop, ast.boolop)
    for fn in tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nodes = [node for stmt in fn.body for node in ast.walk(stmt)]
        args = fn.args
        params = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
        local = {arg.arg for arg in params if arg} | {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        reads = set()
        for node in nodes:
            if not isinstance(node, syntax):
                return None
            if not isinstance(node, ast.Call):
                continue
            target = node.func
            if isinstance(target, ast.Name) and target.id in (functions | builtins) - local:
                reads.add(target)
                continue
            if isinstance(target, ast.Name) and target.id not in local and target.id in imports:
                qualified = imports[target.id]
                reads.add(target)
            elif (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                  and target.value.id not in local and target.value.id in imports):
                qualified = imports[target.value.id] + "." + target.attr
                reads.update((target, target.value))
            else:
                return None
            if qualified != "unittest.TestSuite" or not factory_available or node.args or node.keywords:
                required.add(qualified)
        for node in nodes:
            if isinstance(node, ast.Attribute) and node not in reads:
                return None
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in local | literals and node not in reads:
                return None
    return required


def static_function_bodies(path, trees, project):
    # Inspect the same snapshotted AST that produced the rename plan. Resolve
    # imports through Rope and require an unambiguous ordinary project module.
    # A stack and completed set bound shared dependencies to one visit each.
    factory_available = not any(Path(p).name == "unittest.py" or Path(p).parts[-2:] == ("unittest", "__init__.py") for p in trees)
    # A qualified write can replace even a correctly resolved function at runtime.
    written = {node.attr for tree in trees.values() if tree for node in ast.walk(tree)
               if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del))}
    from rope.base.libutils import modname
    identities = None
    pending, active, complete = [(path, False)], set(), set()
    while pending:
        current, leaving = pending.pop()
        if leaving:
            active.remove(current)
            complete.add(current)
            continue
        if current in complete:
            continue
        tree = trees.get(current)
        if current in active or tree is None or not static_module_declarations(tree):
            return False
        required = static_body_dependencies(tree, modname(project.get_file(current)), factory_available)
        if required is None:
            return False
        active.add(current)
        pending.append((current, True))
        for qualified in required:
            module, sep, member = qualified.rpartition(".")
            root = module.partition(".")[0]
            if (not sep or member in written or root in sys.builtin_module_names
                    or importlib.machinery.FrozenImporter.find_spec(root) is not None):
                return False
            resource = project.find_module(module)
            if not resource or resource.project is not project or resource.is_folder() or not trees.get(resource.path):
                return False
            target = resource.path
            if identities is None:
                # Root, src/ and nested packages use Rope's actual module identity.
                # Another checkout resource with the same import name can take
                # precedence when the project selects a different sys.path.
                identities = {}
                for source in trees:
                    name = modname(project.get_file(source))
                    identities.setdefault(name, set()).add(source)
            if identities.get(module) != {target}:
                return False
            parent = Path(target).parent
            package = module.rpartition(".")[0]
            while package:
                initializer_path = (parent / "__init__.py").as_posix()
                initializer = trees.get(initializer_path)
                if (not initializer or identities.get(package) != {initializer_path}
                        or not all(isinstance(node, ast.Pass) or isinstance(node, ast.Expr)
                                   and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                                   for node in initializer.body)):
                    return False
                parent = parent.parent
                package = package.rpartition(".")[0]
            if not any(isinstance(node, ast.FunctionDef) and node.name == member for node in trees[target].body):
                return False
            pending.append((target, False))
    return True


def primitive_exports(path, trees):
    tree = trees.get(path)
    if not tree or not static_module_declarations(tree) or not all(trees.values()):
        return {}
    relative = Path(path).with_suffix("")
    if not all(part.isidentifier() for part in relative.parts) or (relative / "__init__.py").as_posix() in trees:
        return {}  # A package can shadow a same-named module.
    if any(parent.with_suffix(".py").as_posix() in trees or (parent / "__init__.py").as_posix() not in trees
           for parent in relative.parents if parent != Path(".")):
        return {}
    qualified = ".".join(relative.parts)
    candidates = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                candidates[target.id] = target
    if not candidates:
        return {}
    # Any other binding, deletion or qualified write makes the literal proof
    # ambiguous. Includes global assignments made later from a function body.
    for source, other in trees.items():
        for node in ast.walk(other):
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
                candidates.pop(node.attr, None)
            if source != path:
                continue
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and node is not candidates.get(node.id):
                candidates.pop(node.id, None)
            elif isinstance(node, ast.alias):
                candidates.pop(node.asname or node.name.split(".")[0], None)
            elif isinstance(node, (ast.Nonlocal, ast.Global)):
                for name in node.names:
                    candidates.pop(name, None)
            else:
                candidates.pop(getattr(node, "name", None), None)
    return {qualified: sorted(candidates)} if candidates else {}


def harmless_value_calls(nodes):
    # Only unshadowed builtins that consume/display literal values qualify.
    names = {"print", "str", "repr", "ascii", "len", "bool"}
    for node in nodes:
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            names.discard(node.id)
        elif isinstance(node, ast.alias):
            if node.name == "*":
                return set()
            names.discard(node.asname or node.name.split(".")[0])
        else:
            names.discard(getattr(node, "name", None))
            names.discard(getattr(node, "arg", None))
    return {node for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in names and not node.keywords}


def module_string_flows(nodes, modules, safe_calls, defining=False):
    # An opaque callable can resolve a module name using any library. Follow
    # the value through assignments and compound expressions without executing
    # the program or naming third-party resolver APIs.
    calls = {node for node in nodes if isinstance(node, ast.Call) and node not in safe_calls}
    if not calls or not modules:
        return False
    uses, assignments = {}, {}
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    uses.setdefault(node.value, []).append(target.id)
                    assignments[target.id] = node.value if target.id not in assignments else None
                else:
                    # A name stored on an object can escape to another module.
                    calls.add(node)
                    uses.setdefault(node.value, []).append(node)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            uses.setdefault(node.id, []).append(node)
        if isinstance(node, (ast.expr, ast.keyword)):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.expr, ast.keyword)):
                    uses.setdefault(child, []).append(node)

    @lru_cache(None)
    def literal(node, depth):
        if depth > 24:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value if len(node.value) <= 512 else None
        if isinstance(node, ast.Name):
            return literal(assignments.get(node.id), depth + 1)
        if isinstance(node, ast.JoinedStr):
            parts = [literal(item.value if isinstance(item, ast.FormattedValue) and item.conversion == -1
                             and item.format_spec is None else item, depth + 1) for item in node.values]
            if all(part is not None for part in parts) and sum(map(len, parts)) <= 512:
                return "".join(parts)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = literal(node.left, depth + 1), literal(node.right, depth + 1)
            if left is not None and right is not None and len(left) + len(right) <= 512:
                return left + right
        return None

    pending = []
    for node in nodes:
        if defining and isinstance(node, ast.Name) and node.id in {"__name__", "__package__", "__spec__"}:
            pending.append(node)
        if isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr)):
            value = literal(node, 0)
            if (value and re.fullmatch(r"[.\w]+(?::[.\w]+)?", value)
                    and not modules.isdisjoint(re.split(r"[.:]", value))):
                pending.append(node)
    seen = set()
    while pending:
        item = pending.pop()
        if item in calls:
            return True
        if item not in seen:
            seen.add(item)
            pending.extend(uses.get(item, ()))
    return False


def python_namespace_use(nodes, scope, implicit=False, defining=False):
    # Imports can bind a whole module under an alias or just a named member.
    modules = scope.names
    namespaces = {name: name for name in modules} if implicit else {}
    members, primitives, sys_aliases, registries = set(), set(), set(), set()
    safe_calls = harmless_value_calls(nodes)
    if module_string_flows(nodes, modules, safe_calls, defining=defining):
        return True, True
    related = False
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            parent_related = isinstance(node, ast.ImportFrom) and not modules.isdisjoint((node.module or "").split("."))
            related |= parent_related
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                if isinstance(node, ast.Import) and alias.name == "sys":
                    sys_aliases.add(local)
                if isinstance(node, ast.ImportFrom) and node.module == "sys" and alias.name == "modules":
                    registries.add(local)
                if parent_related and alias.name == "*":
                    return True, True
                if not modules.isdisjoint(alias.name.split(".")):
                    if isinstance(node, ast.Import):
                        origin = alias.name if alias.asname else local
                    else:
                        origin = None if node.level else ".".join(filter(None, (node.module, alias.name)))
                    namespaces[local] = origin if namespaces.get(local, origin) == origin else None
                    related = True
                elif parent_related:
                    if not node.level and alias.name in scope.primitives.get(node.module, ()):
                        primitives.add(local)
                    else:
                        members.add(local)

    # Reading a specific public member is verifiable. Passing the module itself
    # to any function, matching, iterating or assigning it can expose all names.
    receivers = {id(node.value) for node in nodes if isinstance(node, ast.Attribute) and not node.attr.startswith("_")}
    direct_uses = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
    for node in nodes:
        if isinstance(node, ast.Compare):
            direct_uses.update(id(item) for item in (node.left, *node.comparators))
    safe_arguments = {id(arg) for call in safe_calls for arg in call.args}
    indexed = {id(node.value): node.slice for node in nodes if isinstance(node, ast.Subscript)}
    namespace_values = {}
    for node in reversed(nodes):
        if (isinstance(node, ast.Name) and node.id in registries or isinstance(node, ast.Attribute)
                and node.attr == "modules" and isinstance(node.value, ast.Name) and node.value.id in sys_aliases):
            key = indexed.get(id(node))
            key = key.value if isinstance(key, ast.Index) else key
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str) or not modules.isdisjoint(key.value.split(".")):
                return True, True
        member_access = isinstance(node, ast.Attribute) and id(node.value) in namespace_values
        if isinstance(node, ast.Name) and node.id in namespaces or member_access and node.attr in modules:
            if isinstance(node, ast.Name):
                origin = namespaces[node.id]
            else:
                parent = namespace_values[id(node.value)]
                origin = parent + "." + node.attr if parent else None
            namespace_values[id(node)] = origin
            related = True
            if id(node) not in receivers:
                return True, True
        elif member_access or isinstance(node, ast.Name) and (node.id in members or node.id in primitives):
            # A callback (including inspect.getmodule) can recover the defining
            # module from the imported object. A direct call or comparison doesn't
            # pass the object to another callable for introspection.
            literal = (node.attr in scope.primitives.get(namespace_values[id(node.value)], ()) if member_access
                       else node.id in primitives and node.id not in members)
            if id(node) not in direct_uses and not (literal and id(node) in safe_arguments):
                return True, True
    return related, False


def named_example_depends(tree, scope, output_lines):
    """Track which displayed values originate in an affected module, in prompt order."""
    reachable = set(scope.names)
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            parent = isinstance(stmt, ast.ImportFrom) and not scope.names.isdisjoint((stmt.module or "").split("."))
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                if (not scope.names.isdisjoint(alias.name.split(".")) or
                        parent and (stmt.level or alias.name not in scope.primitives.get(stmt.module, ()))):
                    reachable.add(local)
                else:
                    reachable.discard(local)
            continue

        def depends(expr):
            return expr is not None and any(isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                                            and node.id in reachable for node in ast.walk(expr))

        if stmt.lineno in output_lines and depends(stmt):
            return True
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            tainted = depends(stmt.value)
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for target in targets:
                if not tainted and isinstance(target, ast.Name):
                    reachable.discard(target.id)  # A later independent value replaces the previous result.
                elif tainted:
                    reachable.update(node.id for node in ast.walk(target) if isinstance(node, ast.Name))
        elif depends(stmt):
            # Branches and calls may write through an existing object. Preserve
            # the possible dependency until a subsequent unconditional rebind.
            reachable.update(node.id for node in ast.walk(stmt) if isinstance(node, ast.Name))
    return False


def exported_callable_escapes(nodes, exports):
    if not exports:
        return False
    called = {node.func for node in nodes if isinstance(node, ast.Call)}
    members, modules = set(), {}
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            changed = exports.get(node.module, ())
            members.update(alias.asname or alias.name for alias in node.names if alias.name in changed)
            if changed and any(alias.name == "*" for alias in node.names):
                return True
        elif isinstance(node, ast.Import):
            for alias in node.names:
                prefix = alias.name.split(".")[0]
                modules.setdefault(alias.asname or prefix, set()).add(alias.name if alias.asname else prefix)
    for node in nodes:
        if node in called:
            continue
        if isinstance(node, ast.Name) and node.id in members and isinstance(node.ctx, ast.Load):
            return True
        if isinstance(node, ast.Attribute):
            receiver, path = node.value, []
            while isinstance(receiver, ast.Attribute):
                path.append(receiver.attr)
                receiver = receiver.value
            if isinstance(receiver, ast.Name) and receiver.id in modules:
                for module in modules[receiver.id]:
                    origin = ".".join([module, *reversed(path)])
                    if node.attr in exports.get(origin, ()):
                        return True
    return False


def python_examples_use_names(tree, names, scope, collected=False, script=False, named_output=False):
    modules = scope.names
    # Aliases and globals survive across prompts in the same document.
    nodes = list(ast.walk(tree))
    related, escaped = python_namespace_use(nodes, scope, implicit=True)
    if escaped or exported_callable_escapes(nodes, scope.callables) or related and observes_python_frames(nodes):
        return True
    if related and named_output and named_example_depends(tree, scope, named_output):
        return True
    loaders = {"eval", "exec", "compile", "__import__", "import_module", "run_module", "run_path",
               "subprocess", "popen", "system", "Popen", "exec_module", "load_module", "EntryPoint"}
    identifier = literal = loader = literal_module = False
    for node in nodes:
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                literal |= bool(names.search(node.value))
                literal_module |= not modules.isdisjoint(re.findall(r"\w+", node.value))
            continue
        if isinstance(node, ast.Call):
            callee = getattr(node.func, "id", getattr(node.func, "attr", None))
            if callee in loaders and (not node.args or not isinstance(node.args[0], ast.Constant)):
                return True
        # Python stores identifiers in scalar and list AST fields. This covers
        # import aliases, keyword arguments, class pattern attributes and future
        # grammar nodes without treating comments or expected output as names.
        for field, value in ast.iter_fields(node):
            if field in ("type_comment", "kind"):
                continue
            for item in value if isinstance(value, list) else (value,):
                if isinstance(item, str):
                    words = item.split(".")
                    identifier |= any(names.fullmatch(word) for word in words)
                    loader |= not loaders.isdisjoint(words)
    if (related or collected) and (identifier or literal):
        return True
    return loader and (script or related or literal or literal_module)


def markdown_content(line, quote_limit=None):
    """Remove Markdown containers, keeping indentation inside quoted code."""
    quotes = 0
    while quote_limit is None or quotes < quote_limit:
        marker = re.match(r"^[ \t]*(?:(>(?!>>(?:\s|$)))[ \t]?|(?:[-+*]|\d{1,9}[.)])[ \t]+)", line)
        if not marker:
            break
        if marker.group(1):
            quotes += 1
        line = line[marker.end():]
    return line, quotes


def markdown_output_lines(lines):
    expected = set()
    if any(line.lstrip().startswith(">>>") for line in lines):
        try:
            for example in doctest.DocTestParser().get_examples("\n".join(lines)):
                first = example.lineno + len(example.source.splitlines())
                for row in range(first, min(len(lines), first + len(example.want.splitlines()))):
                    if lines[row].lstrip().startswith(("```", "~~~", "<")):
                        break  # Output cannot prove that a later code block is inert.
                    expected.add(row)
        except ValueError:
            pass
    return expected


def potential_python_access(tokens):
    # A host may tokenize a newer Python expression without parsing its
    # enclosing statement. Preserve spelling and receiver for a possible call
    # or attribute access. These fragments are analyzed, never executed.
    chain, previous = [], None
    for i, token in enumerate(tokens):
        if token.type == tokenize.NAME and not keyword.iskeyword(token.string):
            if previous != ".":
                chain = []
            chain.append(token.string)
            following = tokens[i + 1].string if i + 1 < len(tokens) else None
            if following == "(" or previous == "." and following != ".":
                yield ".".join(chain) + ("()" if following == "(" else "")
        elif token.string != ".":
            chain = []
        previous = token.string


def markdown_statements(lines, imports_only=True):
    # Recover complete, independently valid logical statements. A tokenization
    # failure on one line must never hide another candidate further down.
    result, expected = [], markdown_output_lines(lines)
    remaining = 8 * (1024 + sum(len(line) + 1 for line in lines))
    for start, original in enumerate(lines):
        line = original.lstrip()
        if start in expected or not line or line.startswith(("#", ">>>", "...", "```", "~~~", "<")):
            continue
        is_import = re.match(r"^(?:from|import)\b", line)
        if not is_import and (imports_only or not re.search(r"[.(:=\[]", line)):
            continue
        end = start

        def readline():
            nonlocal end, remaining
            if end >= len(lines) or end - start >= 256:
                return ""
            part = lines[end].lstrip() + "\n"
            end += 1
            remaining -= len(part)
            if remaining < 0:
                raise ValueError("Possible Markdown code exceeds the scan budget; install markdown-it-py to resolve the document.")
            return part

        tokens = []
        try:
            for token in tokenize.generate_tokens(readline):
                if token.type == tokenize.NEWLINE:
                    break
                if token.type not in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT):
                    tokens.append(token)
            logical = "\n".join(item.lstrip() for item in lines[start:end])
            parsed = ast.parse(logical)
        except RecursionError as error:
            raise ValueError("A Markdown statement exceeds Python's analysis depth.") from error
        except (SyntaxError, tokenize.TokenError):
            if end - start == 256:
                raise ValueError("An incomplete Markdown statement exceeds the scan budget; install markdown-it-py to resolve the document.")
            if not imports_only:
                result.extend(potential_python_access(tokens))
            continue
        if is_import or not imports_only and any(isinstance(node, (ast.Call, ast.Attribute, ast.Subscript, ast.Import, ast.ImportFrom,
                                                                     ast.Assign, ast.AnnAssign, ast.Assert)) for node in ast.walk(parsed)):
            result.append(logical)
    return result


def fenced_python_source(lines):
    block = textwrap.dedent("\n".join(lines))
    if any(line.lstrip().startswith(">>>") for line in lines):
        try:
            ast.parse(block)
        except SyntaxError:
            try:
                examples = doctest.DocTestParser().get_examples(block)
            except ValueError:
                return block
            if examples:
                return "\n".join(item.source for item in examples if not item.options.get(doctest.SKIP))
    return block


def markdown_indented_blocks(lines):
    # A possible executable snippet can follow arbitrary Markdown, HTML or
    # another markup dialect. Examine every complete indented run independently
    # of the preceding prose. The Python analysis checks actual dependencies.
    start = None
    for end, line in enumerate([*lines, "end"]):
        expanded = line.expandtabs(4)
        if expanded.startswith("    ") and expanded.strip():
            if start is None:
                start = end
        elif expanded.strip() and start is not None:
            yield start, end, [item.expandtabs(4)[4:] for item in lines[start:end]]
            start = None


def potential_indented_examples(source):
    lines = [markdown_content(line)[0] for line in source.split("\n")]
    sections = list(markdown_indented_blocks(lines))
    if sections:
        try:
            program = ast.parse(source)
        except SyntaxError:
            pass
        else:
            # An extensionless or documented file can itself be valid Python.
            # Its suites have already been examined as a complete program; e.g.
            # an isolated case clause loses the subject of its match. Multiline
            # strings can still contain independently runnable examples.
            strings = [(node.lineno, node.end_lineno) for node in ast.walk(program)
                       if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.end_lineno > node.lineno]
            sections = [section for section in sections if any(start <= section[1] and end > section[0] for start, end in strings)]
    return [fenced_python_source(section) for _, _, section in sections]


def prose_with_indented_examples(source):
    # A constrained Markdown document made solely of invalid-as-code prose
    # and complete indented examples cannot also be an executable Python file.
    # For mixed input retain the independent Python program check.
    lines = [markdown_content(line)[0] for line in source.split("\n")]
    sections = list(markdown_indented_blocks(lines))
    if not sections:
        return False
    for first, end, _ in sections:
        lines[first:end] = [""] * (end - first)
    prose = [line.strip() for line in lines if line.strip()]
    return bool(prose) and all(
        re.fullmatch(r"[\w][\w '’,-]*[.!?]?", line) and len(line.split()) > 1
        and line.split()[0] not in set(keyword.kwlist) | {"type", "case", "match"}
        for line in prose
    )


def python_fence(info):
    label = info.strip().split(None, 1)[0].strip("{.}").casefold() if info.strip() else ""
    return label in ("", "py", "python", "python3", "pycon")


@lru_cache(maxsize=1)
def commonmark_parser(engine):
    return engine("commonmark")


def rendered_markdown_examples(source):
    try:
        from markdown_it import MarkdownIt
    except ImportError:
        return None
    # Token source maps exclude fenced documentation in other languages from
    # the independent scan for isolated Python imports in the surrounding text.
    lines = source.split("\n")
    blocks = []
    try:
        tokens = commonmark_parser(MarkdownIt).parse(source)
    except (ValueError, RecursionError):
        return None  # Inspect potential source runs if the renderer cannot finish.
    for token in tokens:
        if token.type not in ("fence", "code_block"):
            continue
        first, end = token.map
        lines[first:end] = [""] * (end - first)
        if token.type == "code_block" or python_fence(token.info):
            blocks.append(fenced_python_source(token.content.split("\n")))
    blocks.extend(markdown_statements([markdown_content(line)[0] for line in lines]))
    return "\n".join(blocks)


def markdown_python_examples(source, markers, commonmark=True):
    lines = [markdown_content(line)[0] for line in source.split("\n")]
    marker = re.compile(r"^\s*(?:`{3,}|~{3,})[ \t]*(.*)$")
    if markers is not None:
        # This caller only distinguishes markup from a plain Python program.
        if any(marker.match(lines[row - 1]) or lines[row - 1].lstrip().startswith(">>>") for row in markers if row <= len(lines)):
            return ""
        return None
    if commonmark:
        rendered = rendered_markdown_examples(source)
        if rendered is not None:
            return rendered

    # Without a parser no apparent fence or HTML comment can disqualify code
    # elsewhere. Examine logical statements across all boundaries, indented
    # runs, and the source following each possible Python fence independently.
    blocks = markdown_statements(lines, imports_only=False)
    blocks.extend(potential_indented_examples(source))
    start, info = None, ""
    for end, line in enumerate([*lines, "```"]):
        boundary = marker.match(line)
        if boundary is None:
            continue
        if start is not None and python_fence(info):
            body = lines[start:end]
            if info.strip() or any(re.match(r"^\s*(?:from|import|type|def|class|assert|if|match|async)\b", item) for item in body):
                blocks.append(fenced_python_source(body))
        start, info = end + 1, boundary.group(1)
    return "\n".join(blocks) or None


def lexical_python_caller(source, names, scope, declared=False):
    modules = scope.names
    # Older hosts tokenize newer grammar such as match and type aliases. Only
    # Python NAME tokens count; triple-quoted docs, comments and prose do not.
    statements, current, markers = [], [], set()
    partial = False
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.string in ("`", "~", ">", ">>") and not token.line[:token.start[1]].strip():
                markers.add(token.start[0])
            if token.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                if current:
                    statements.append(current)
                    current = []
            elif token.type not in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT):
                current.append(token)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        partial = True
        if current:
            statements.append(current)

    if not declared and markers and markdown_python_examples(source, markers) is not None:
        # The documentation pass checks these fences and prompts independently.
        return False
    identifiers, imports = set(), []
    formatted_name = False
    program = declared
    for statement in statements:
        words = [unicodedata.normalize("NFKC", t.string) for t in statement if t.type == tokenize.NAME]
        if not words or statement[0].string in (">>", ">"):
            continue
        spellings = [t.string for t in statement]
        # Colons and semicolons can introduce an import inside a simple suite.
        for i, token in enumerate(statement):
            if token.string not in ("from", "import") or i and spellings[i - 1] not in (":", ";"):
                continue
            end = next((j for j in range(i + 1, len(statement)) if spellings[j] == ";"), len(statement))
            text = tokenize.untokenize([(t.type, t.string) for t in statement[i:end]])
            try:
                imports.extend(ast.parse(text).body)
                program = True
            except SyntaxError:
                if any(names.fullmatch(word) or word in modules for word in words):
                    return True
        program |= statement[0].string in ("def", "class", "match", "case", "type", "if", "async", "assert")
        identifiers.update(words)
        formatted_name |= any(t.type == tokenize.STRING and re.match(r"(?i)^[rf]*f", t.string) and names.search(t.string)
                              for t in statement)
    if not program:
        return False
    if partial:
        return True  # The host tokenizer could not establish the rest of a possible program.
    if formatted_name or any(names.fullmatch(word) for word in identifiers):
        return True
    # In an unparsed program an imported namespace can flow through syntax
    # this host cannot inspect. A named sibling import exposes no such namespace.
    for node in imports:
        for alias in node.names:
            if not modules.isdisjoint(alias.name.split(".")) or (isinstance(node, ast.ImportFrom)
                    and not modules.isdisjoint((node.module or "").split(".")) and alias.name == "*"):
                return True
    return not identifiers.isdisjoint({"eval", "exec", "__import__", "import_module", "run_path", "run_module"})


def python_code_uses_names(source, names, modules, collected=False, script=False, declared=False, named_output=False):
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return lexical_python_caller(source, names, modules, declared=declared or collected)
    except RecursionError as error:
        raise ValueError("Python program exceeds the analysis depth") from error
    return python_examples_use_names(tree, names, modules, collected=collected, script=script, named_output=named_output)


def doctest_uses_names(text, names, modules, collected=False):
    if ">>>" not in text:
        return False
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        examples = doctest.DocTestParser().get_examples(text)
    except ValueError:
        prompts = "\n".join(line.lstrip()[3:] for line in text.splitlines() if line.lstrip().startswith((">>>", "...")))
        return collected or lexical_python_caller(prompts, names, modules, declared=True)
    lines, named_output = [], set()
    for item in examples:
        if not item.options.get(doctest.SKIP):
            first = len(lines) + 1
            lines.extend(item.source.split("\n"))
            if names.search(item.want):
                named_output.update(range(first, len(lines) + 1))
    return python_code_uses_names("\n".join(lines), names, modules, collected=collected, declared=True, named_output=named_output)


def plain_python_caller(raw, names, modules, markdown=False):
    # Python accepts any file extension and honors encoding cookies.
    if b"\x00" in raw:
        return False
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        source = raw.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
    except (LookupError, SyntaxError, UnicodeError):
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        if markdown and (source.lstrip().startswith("<") or prose_with_indented_examples(source)):
            # A less-than token cannot begin a Python module. Markup and its
            # executable examples are handled independently of the Python lexer.
            return False
        return lexical_python_caller(source, names, modules)
    except RecursionError as error:
        raise ValueError("Python program exceeds the analysis depth") from error
    return python_examples_use_names(tree, names, modules, script=True)


def text_input(path):
    return path.name in PLAIN_INPUT_NAMES or path.suffix.lower() in TEXT_EXAMPLES | IMAGE_SUFFIXES


def source_inventory(root, suffixes):
    paths, omitted, settings = set(), {}, set()
    def note(reason, path):
        examples = omitted.setdefault(reason, [])
        if len(examples) < 3:
            examples.append(path)

    sparse = policy.git_text(root, "config", "--bool", "core.sparseCheckout", required=False) == "true"
    if sparse:
        note("sparse checkout", "core.sparseCheckout")
    # Do not expand a sparse index just to build a partial preview.
    flags = ("--sparse",) if sparse else ()
    records = policy.git(root, "ls-files", "--cached", "--stage", "-t", *flags, "-z")
    tracked = set()
    python = ".py" in suffixes
    ignored = {"node_modules", ".venv", "__pycache__"}
    def outside_engine(relative, executable, in_index):
        file = root / relative
        if not in_index and ignored.intersection(Path(relative).parts):
            return
        if python and unverified_python_source(root, relative, executable):
            note("Python source outside Rope's verified formats", relative)
            return
        if not executable and (file.name in NODE_LOCKFILES or python and text_input(file)):
            settings.add(relative)
            return
        if file.name == "package.json" or (file.name == "tsconfig.json" and not python) or file.name == policy.POLICY_FILE or (
                python and file.name in PYTEST_CONFIG):
            settings.add(relative)
            return
        if not executable and text_input(file):
            return
        note("runtime input outside the verified source and configuration formats", relative)

    for entry in policy.split_paths(records):
        header, relative = entry.split("\t", 1)
        status, mode, _, stage = header.split()
        if status == "S" or mode == "040000":
            note("skip-worktree entry", relative)
        if mode == "160000":
            # The superproject index cannot enumerate consumers in the submodule.
            note("tracked submodule outside the verified source graph", relative)
        if Path(relative).suffix not in suffixes:
            if mode not in ("160000", "040000"):
                executable = mode == "100755" or (sys.platform != "win32" and os.access(root / relative, os.X_OK))
                outside_engine(relative, executable, True)
            continue
        if stage != "0":
            note("unmerged tracked source", relative)
        tracked.add(relative)

    # A staged removal is absent from ls-files. Recover its path and type from
    # the HEAD-to-index diff, including gitlinks which have no source suffix.
    deleted = policy.split_paths(policy.git(root, "diff", "--cached", "--raw", "--no-renames", "--diff-filter=D", "-z", "--"))
    for header, relative in zip(deleted[::2], deleted[1::2]):
        if (Path(relative).suffix in suffixes or header.startswith(":160000 ")
                or python and Path(relative).suffix.lower() in OTHER_PYTHON_EXTENSIONS):
            note("staged deletion from the tracked source graph", relative)
    others = policy.split_paths(policy.git(root, "ls-files", "--others", "--exclude-standard", "-z"))
    for relative in sorted(tracked.union(others)):
        file = root / relative
        if file.suffix not in suffixes:
            outside_engine(relative, untracked_executable(file), False)
            continue
        if (re.search(r"\.(?:config|setup)\.[cm]?[jt]sx?$", file.name, re.I)
                or python and file.name in {"setup.py", "noxfile.py", "fabfile.py", "dodo.py", "unittest.py", "pytest.py"}):
            note("executable project configuration requires manual review", relative)
        if ignored.intersection(Path(relative).parts):
            if relative in tracked:
                note("tracked source excluded by the symbol engine", relative)
        elif file.resolve() != file or file.is_file():
            paths.add(relative)  # Linked paths still count toward the inventory even though engines cannot edit them.
        elif relative in tracked:
            note("missing tracked source", relative)
    warnings = [reason + ": " + ", ".join(examples) for reason, examples in omitted.items()]
    return sorted(paths), warnings, sorted(settings)


def require_materialized_sources(warnings):
    if warnings:
        raise policy.WorkflowError("Only a preview is available for an incomplete tracked source graph. " + ". ".join(warnings))


def file_stamp(path):
    info = path.lstat()
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode, info.st_ctime_ns, info.st_dev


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
        text_cache = {}
        def source_text(file):
            if file.path not in text_cache:
                text_cache[file.path] = file.read()
            return text_cache[file.path]

        resource = project.get_file(request["file"])
        source = source_text(resource)
        offset = line_offset(source, request["line"], request["column"])
        rename = Rename(project, resource, offset)
        symbol = rename.old_name
        allowed = [project.get_file(p) for p in request["files"]]
        occurrences = find_occurrences(project, resource, offset, unsure=True, resources=allowed, in_hierarchy=rename.is_method())
        definition = find_definition(project, source, offset, resource=resource)
        references = []
        uncertain = False
        selected = False
        for item in occurrences:
            if item.unsure:
                uncertain = True
                continue
            start, end = item.region
            text = source_text(item.resource)
            if text[start:end] != symbol:
                if name and unicodedata.normalize("NFKC", text[start:end]) == symbol:
                    uncertain = True
                    continue
                raise policy.WorkflowError("Rope returned a reference that could not be validated.")
            if item.resource.path == request["file"] and start <= offset < end:
                selected = True
            is_definition = definition and item.resource == definition.resource and start == definition.offset
            references.append({"path": item.resource.path, "kind": "definition" if is_definition else "reference", "line": item.lineno,
                               "column": start - text.rfind("\n", 0, start)})
        if not selected:
            raise policy.WorkflowError("Place the cursor inside a resolved Python identifier.")
        warnings = ["Rope found dynamically unresolved references."] if uncertain else []
        if not definition or not definition.resource or definition.resource.path not in request["files"]:
            warnings.append("The symbol definition is outside editable project sources or could not be located.")
        if name and name != symbol:
            expected = {}
            for path, edits in grouped(references).items():
                expected[path] = replace_refs(source_text(project.get_file(path)), edits, symbol, name)
                try:
                    compile(expected[path], path, "exec", dont_inherit=True)
                except (ValueError, SyntaxError) as exc:
                    warnings.append(f"The renamed Python source does not compile in {path}: {exc}")
            try:
                planned = rename.get_changes(name, resources=allowed, in_hierarchy=rename.is_method())
            except exceptions.RopeError:
                warnings.append("Rope could not verify a complete rename plan; the patch shows resolved references only.")
            else:
                if any(not hasattr(change, "new_contents") for change in planned.changes):
                    warnings.append("Module and resource moves are outside the validated textual preview.")
                elif {change.resource.path: change.new_contents for change in planned.changes} != expected:
                    warnings.append("Rope requires edits beyond the references shown in the preview.")
        by_file = grouped(references)
        trees = {}
        for path in request["files"]:
            try:
                trees[path] = ast.parse(source_text(project.get_file(path)), filename=path)
            except SyntaxError:
                trees[path] = None
        defined = definition.resource.path if definition and definition.resource else None
        primitives = primitive_exports(defined, trees) if name else {}
        callable_names, exports, observers = reflection_component(trees, by_file, project) if name else ({}, {}, None)
        callable_attrs = {value for values in exports.values() for value in values}
        affected_modules = PythonRenameScope(by_file, primitives, exports)
        member = rename.is_method()
        class_occurrence = False
        alias_locations = []
        other_bindings = []
        direct_function = False
        for path in request["files"]:
            text = source_text(project.get_file(path))
            tree = trees[path]
            if tree is None:
                warnings.append(f"Cannot inspect symbol bindings in {path}.")
                continue
            rows = {ref["line"] for ref in by_file.get(path, [])}
            if name:
                resolved = {(ref["line"], ref["column"] - 1) for ref in by_file.get(path, [])}
                unicode_name = unverified = destination = False
                for token in tokenize.generate_tokens(io.StringIO(text).readline):
                    # Python <3.12 emits an entire f-string as one token, including its expressions.
                    formatted = (token.type == tokenize.STRING and "{" in token.string
                                 and bool(re.match(r"(?i)^[rf]*f", token.string)))
                    if formatted and symbol in token.string:
                        unverified = True
                    if not token.string.isascii() and (formatted or token.type in (tokenize.NAME, tokenize.ERRORTOKEN)):
                        unicode_name = True
                    if token.type == tokenize.NAME:
                        spelling = unicodedata.normalize("NFKC", token.string)
                        if spelling == symbol and token.start not in resolved:
                            unverified = True
                        if spelling == name:
                            destination = True
                if unicode_name:
                    warnings.append(f"A non-ASCII identifier in {path} needs manual verification of normalized references.")
                if unverified:
                    warnings.append(f"An identifier outside Rope's verified rename locations in {path} needs manual review.")
                if rows:
                    direct_imports = {id(node) for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))}
                    if any(id(node) not in direct_imports for node in ast.walk(tree)
                           if isinstance(node, (ast.Import, ast.ImportFrom))):
                        warnings.append(f"Conditional or local imports in {path} may bind a different implementation at runtime.")
                if destination and not rows:
                    other_bindings.append(path)
                if rows and Path(path).name == "__init__.py":
                    warnings.append(f"A package initializer in {path} may export or shadow Python submodules.")
                if defined == path:
                    if not static_module_declarations(tree):
                        warnings.append(f"Module initialization in {path} can observe the renamed namespace; inspect the preview.")
                    elif not static_function_bodies(path, trees, project):
                        warnings.append(f"Cannot verify that function bodies in {path} are independent of the renamed namespace; inspect the preview.")
                    if is_test(path) or Path(path).name.startswith("test") or Path(path).name == "conftest.py":
                        warnings.append(f"Definitions in a test module ({path}) may be discovered as runner hooks.")
                    direct_function = any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                                          and node.name == symbol and node.lineno == definition.lineno
                                          and not node.decorator_list for node in tree.body)
                unsupported = python_apply_boundary(tree, symbol, name, affected_modules, rows,
                                                    callable_names.get(path), callable_attrs, observers, path, defining=defined == path)
                if unsupported:
                    warnings.append(f"{unsupported} in {path}; inspect the preview.")
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    if any(node.lineno <= row <= node.end_lineno for row in rows):
                        class_occurrence = True
                    if (definition and definition.resource and path == definition.resource.path
                            and node.lineno < definition.lineno <= node.end_lineno):
                        member = True
                if isinstance(node, ast.ImportFrom):
                    if name and any(alias.name == "*" for alias in node.names):
                        warnings.append(f"Wildcard import at {path}:{node.lineno} may change the public Python bindings.")
                    for alias in node.names:
                        if alias.name == symbol and alias.asname and alias.asname != symbol:
                            alias_locations.append({"path": path, "line": node.lineno, "alias": alias.asname})
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Name):
                    if node.value.id == symbol and node.value.lineno in rows:
                        bindings = node.targets if isinstance(node, ast.Assign) else [node.target]
                        alias_locations.extend({"path": path, "line": node.lineno, "alias": target.id}
                                               for target in bindings if isinstance(target, ast.Name) and target.id != symbol)
            line = dynamic_python_access(tree, symbol, bool(rows), impact=not name)
            if line:
                warnings.append(f"Runtime name lookup at {path}:{line} needs manual review.")
        if other_bindings:
            warnings.append("The destination identifier already occurs outside the edited files in " + ", ".join(other_bindings)
                            + "; existing Python consumers need manual review.")
        if name and (not direct_function or any(not ordinary_python_name(n) for n in (symbol, name))):
            warnings.append("Automatic Python rename requires an ordinary undecorated module-level function; "
                            "classes, members, parameters and convention-based names require manual review.")
        for alias in alias_locations:
            warnings.append(f"Possible consumers through alias {alias['alias']} at {alias['path']}:{alias['line']} "
                            "are outside Rope's verified rename locations.")
        if name and class_occurrence and any(n.startswith("__") and not n.endswith("__") for n in (symbol, name)):
            warnings.append("Python class name mangling changes this binding's runtime contract.")
        if name and any(n.startswith("__") and n.endswith("__") for n in (symbol, name)):
            warnings.append("Python special names can be invoked implicitly by the runtime.")
        if member:
            for path in other_bindings:
                warnings.append(f"The proposed member name already occurs in {path}; a hierarchy collision cannot be ruled out.")
        configuration, collection_context = {}, None
        if name:
            policy_warnings, configuration, collection_context = pytest_rename_configuration(root, by_file, set(request["files"]), symbol, name, affected_modules)
            warnings.extend(policy_warnings)
        return {"engine": "rope", "version": rope.VERSION, "symbol": symbol, "references": references,
                "incomplete": bool(warnings), "warnings": warnings, "unresolved_aliases": alias_locations, "primitive_exports": primitives, "callable_exports": exports,
                "configuration_inputs": configuration, "pytest_collection_context": collection_context}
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
        node = shutil.which("node")
        if not node:
            raise policy.WorkflowError("Could not run the symbol engine: Node.js is missing from PATH.")
        command = [node, str(Path(__file__).with_name("orquesta_typescript.cjs"))]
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
    # Rope reports universal-newline positions; keep the physical separators.
    lines = re.split(r"(\r\n|[\r\n])", before)
    for ref in sorted(references, key=lambda item: (item["line"], item["column"]), reverse=True):
        row, start = 2 * (ref["line"] - 1), ref["column"] - 1
        if not 0 <= row < len(lines) or start < 0 or lines[row][start:start + len(symbol)] != symbol:
            raise policy.WorkflowError("A reference changed during analysis. Run the command again.")
        replacement = ref.get("prefix", "") + new_name + ref.get("suffix", "")
        lines[row] = lines[row][:start] + replacement + lines[row][start + len(symbol):]
    return "".join(lines)


def replace_typescript_refs(before, references, symbol, new_name, expected):
    # The compiler's spans count UTF-16 code units in this exact SourceFile.
    raw = before.encode("utf-16-le")
    if hashlib.sha256(raw).hexdigest() != expected:
        raise policy.WorkflowError("TypeScript source changed since language analysis. Run the command again.")
    spelling = symbol.encode("utf-16-le")
    chunks, previous = [], 0
    for ref in sorted(references, key=lambda item: item["start_utf16"]):
        start = ref["start_utf16"] * 2
        end = start + ref["length_utf16"] * 2
        if start < previous or end > len(raw) or raw[start:end] != spelling:
            raise policy.WorkflowError("TypeScript returned overlapping or invalid source spans.")
        replacement = ref.get("prefix", "") + new_name + ref.get("suffix", "")
        chunks.extend((raw[previous:start], replacement.encode("utf-16-le")))
        previous = end
    chunks.append(raw[previous:])
    return b"".join(chunks).decode("utf-16-le")


def unified(path, before, after):
    old_path = json.dumps("a/" + path, ensure_ascii=False)
    new_path = json.dumps("b/" + path, ensure_ascii=False)
    # Git patches delimit physical lines with LF. A lone CR or Unicode line
    # separator belongs to the content, even when the compiler sees another line.
    def patch_lines(text):
        lines = text.split("\n")
        return [line + "\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])
    parts = difflib.unified_diff(patch_lines(before), patch_lines(after),
                                 fromfile=old_path, tofile=new_path)
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in parts)


def is_test(path):
    name = Path(path).name
    return name.startswith("test_") or name.endswith("_test.py") or any(s in name for s in (".spec.", ".test.")) or (
        any(p in ("test", "tests", "__tests__") for p in Path(path).parts[:-1]))


def ordinary_python_name(name):
    runner_hooks = {"load_tests", "setup", "teardown", "setUp", "tearDown", "setUpClass", "tearDownClass",
                    "setUpModule", "tearDownModule", "asyncSetUp", "asyncTearDown"}
    return (bool(re.fullmatch(r"[a-z][A-Za-z0-9_]*", name)) and name not in vars(builtins) and name not in runner_hooks
            and not name.startswith(("test", "pytest", "setup_", "teardown_")))


PYTEST_CONFIG = ("pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", "pytest.toml", ".pytest.toml")


def python_tool_settings(path, data):
    """Read collection options and package entry points from the same stamped input."""
    if path.suffix != ".toml":
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(data.decode("utf-8-sig"))
        section = "tool:pytest" if path.name == "setup.cfg" else "pytest"
        options = dict(parser[section]) if parser.has_section(section) else {}
        entries = dict(parser["options.entry_points"]) if parser.has_section("options.entry_points") else {}
        if set(parser.sections()) - {section, "metadata", "options.entry_points"}:
            raise ValueError("unverified project tool configuration")
        return options, entries, False
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise ValueError("TOML parser unavailable")
    config = tomllib.loads(data.decode("utf-8-sig"))
    entry_points, dynamic = [], False
    if path.name == "pyproject.toml":
        if config.keys() - {"project", "tool"}:
            raise ValueError("unverified project tool configuration")
        project = config.get("project", {})
        config = config.get("tool", {})
        if config.keys() - {"pytest", "poetry", "flit"}:
            raise ValueError("unverified project tool configuration")
        groups = {"scripts", "gui-scripts", "entry-points"}
        entry_points.extend(project.get(group, {}) for group in groups)
        dynamic = bool(groups.intersection(project.get("dynamic", [])))
        for backend in ("poetry", "flit"):
            options = config.get(backend, {})
            if options.keys() - {"scripts", "plugins", "entrypoints", "name", "version", "description", "authors"}:
                raise ValueError("unverified backend configuration")
            entry_points.extend((options.get("scripts", {}), options.get("plugins", {}), options.get("entrypoints", {})))
    elif config.keys() - {"pytest"}:
        raise ValueError("unverified project tool configuration")
    table = config.get("pytest", {})
    if not isinstance(table, dict):
        raise ValueError("invalid pytest table")
    if path.name == "pyproject.toml" and "ini_options" in table:
        ini = table["ini_options"]
        native = {key: value for key, value in table.items() if key != "ini_options"}
        if not isinstance(ini, dict) or native and ini:
            raise ValueError("invalid or mixed native and INI pytest options")
        if not native:
            options = {key: value if isinstance(value, list) else str(value) for key, value in ini.items()}
            return options, entry_points, dynamic
        table = native
    # Native pytest TOML preserves type information. Argument and path lists
    # are arrays, unlike their string equivalents in ini_options.
    for key in ("addopts", "testpaths"):
        if key in table and (not isinstance(table[key], list) or not all(isinstance(item, str) for item in table[key])):
            raise ValueError(f"invalid native pytest {key}")
    return table, entry_points, dynamic


def rename_policies(root):
    return [policy.read_policy(root, required=False), policy.read_policy(root, policy.base_commit(root), required=False)]


def pytest_context(root):
    # Explicit -c can point outside a source's ancestors. Include ignored project
    # configurations as well as tracked ones and re-enumerate inside the transaction.
    files = []
    def unreadable(error):
        raise error
    for count, (folder, directories, names) in enumerate(os.walk(root, onerror=unreadable)):
        if count >= 10000 or len(files) > 2000:
            raise ValueError("project configuration exceeds the verified scan")
        if "pyvenv.cfg" in names and Path(folder) != root:
            directories.clear()
            continue
        directories[:] = [d for d in directories if d not in {".git", ".venv", "node_modules", "__pycache__", ".tox", ".nox"}]
        for directory in directories:
            if (Path(folder) / directory).is_symlink():
                raise ValueError("linked directory outside the verified scan")
        files.extend((Path(folder) / n).relative_to(root).as_posix() for n in names
                     if n in (*PYTEST_CONFIG, "conftest.py") or n.lower().startswith("test") and n.lower().endswith(".txt"))
    policies = rename_policies(root)
    environment = [os.environ.get(key, "") for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")]
    digest = hashlib.sha256(json.dumps([sorted(files), policies, environment], sort_keys=True).encode()).hexdigest()
    return files, policies, digest


def plain_pytest_args(args, cwd=None, root=None):
    for arg in args:
        if arg in ("-q", "-v", "-x", "--disable-warnings", "--strict-markers", "--strict-config"):
            continue
        if cwd is None or arg.startswith(("-", "@")):
            return False
        if "::" in arg:
            return False  # A pytest node ID selects a named object outside the source graph.
        target = (cwd / arg).resolve()
        if (target != root and root not in target.parents) or not (target.is_dir() or target.suffix == ".py" and target.is_file()):
            return False
    return True


def plain_unittest_args(args, cwd, root):
    # unittest converts even existing file paths into dotted object selectors.
    # Only default or explicit discovery has no positional object entry point.
    safe_flags = {"-q", "-v", "-b", "-f"}
    if args[:1] != ["discover"]:
        return all(arg in safe_flags for arg in args)
    options = iter(args[1:])
    for flag in options:
        if flag in safe_flags:
            continue
        value = next(options, "")
        if flag == "-p" and value.endswith(".py") and not any(separator in value for separator in ("/", "\\")):
            continue
        directory = (cwd / value).resolve()
        if flag not in ("-s", "-t") or not value or not directory.is_dir() or (directory != root and root not in directory.parents):
            return False
    return True


def verified_collection_command(root, entry):
    command = entry["command"]
    if command == ["git", "diff", "--check", "--no-ext-diff"]:
        return True
    cwd = (root / entry.get("cwd", ".")).resolve()
    if cwd != root and root not in cwd.parents:
        return False
    if command[0] == "pytest":
        args = command[1:]
    elif command[:2] in (["python", "-m"], ["python3", "-m"]) and len(command) > 2:
        if command[2] == "unittest":
            return plain_unittest_args(command[3:], cwd, root)
        if command[2] != "pytest":
            return False
        args = command[3:]
    else:
        return False
    return plain_pytest_args(args, cwd, root)


def pytest_rename_configuration(root, changed, sources, symbol, new_name, modules):
    warnings, inputs = [], {}
    names = re.compile(r"(?<!\w)(?:" + re.escape(symbol) + "|" + re.escape(new_name) + r")(?!\w)")
    try:
        candidates, policies, context = pytest_context(root)
        if os.environ.get("PYTEST_PLUGINS") or not plain_pytest_args(shlex.split(os.environ.get("PYTEST_ADDOPTS", ""))):
            warnings.append("Environment overrides may customize pytest collection; inspect the preview.")
        for configured in policies:
            for check in configured.get("checks", []) + configured.get("benchmarks", []):
                if any(names.search(arg) for arg in check["command"]) or not verified_collection_command(root, check):
                    warnings.append(f"Cannot verify pytest collection or named entry points in policy command {check['id']}; inspect the preview.")
    except (OSError, ValueError, policy.WorkflowError) as error:
        return [f"Cannot verify project pytest collection settings: {error}"], {}, None
    directories = {folder for p in changed for folder in Path(p).parents}
    paths = {directory / name for directory in directories for name in (*PYTEST_CONFIG, "conftest.py")}
    paths.update(Path(candidate) for candidate in candidates)
    for relative in sorted(paths):
        name = relative.name
        if name == "conftest.py" and relative.as_posix() in sources:
            continue  # Its hook definitions and source stamp are checked by the language scan.
        path = root / relative
        try:
            if path.resolve() != path or path.exists() and not path.is_file():
                raise ValueError("irregular configuration")
            if relative.suffix.lower() == ".txt" and path.stat().st_size > 1024 * 1024:
                warnings.append(f"Cannot verify doctest examples in {relative}; inspect the preview.")
                continue
            data = path.read_bytes()
            inputs[str(path)] = hashlib.sha256(data).hexdigest()
            if relative.suffix.lower() == ".txt":
                if doctest_uses_names(decoded_examples(data), names, modules, collected=True):
                    warnings.append(f"Python doctest examples in {relative} are outside Rope's verified references.")
                continue
            if name == "conftest.py":
                raise ValueError("plugin outside the verified sources")
            options, entry_points, dynamic = python_tool_settings(path, data)
            if dynamic or names.search(json.dumps(entry_points, ensure_ascii=False)):
                warnings.append(f"Python package entry points in {relative} need manual review.")
            known_options = {"addopts", "testpaths", "minversion", "python_functions", "python_files", "python_classes", "required_plugins"}
            if options.keys() - known_options:
                warnings.append(f"Unverified pytest collection settings in {relative}; inspect the preview.")
            flags = options.get("addopts", [])
            if isinstance(flags, str):
                flags = shlex.split(flags)
            if ({"python_functions", "python_files", "python_classes", "required_plugins"} & options.keys()
                    or not plain_pytest_args(flags)):
                warnings.append(f"Custom pytest collection settings in {relative} require manual review.")
        except FileNotFoundError:
            inputs[str(path)] = None
        except (OSError, UnicodeError, ValueError, AttributeError, TypeError, configparser.Error):
            warnings.append(f"Cannot verify pytest collection settings in {relative}; inspect the preview.")
    return list(dict.fromkeys(warnings)), inputs, context


def direct_node_check(command, cwd, root, files):
    if cwd != root and root not in cwd.parents:
        return False
    if command == ["tsc", "--noEmit"]:
        return (cwd / "tsconfig.json").is_file()
    if command[:2] != ["node", "--test"] or not command[2:]:
        return False
    for arg in command[2:]:
        if not re.fullmatch(r"(?:\./)?[A-Za-z0-9_][A-Za-z0-9_./-]*", arg) or ".." in Path(arg).parts:
            return False
        path = (cwd / arg).resolve()
        if root not in path.parents or path.relative_to(root).as_posix() not in files:
            return False
    return True


def dependency_lock(name, data):
    # These formats describe package resolution, while executable npm commands
    # live in the separate manifest and still go through direct_node_check.
    if name in {"package-lock.json", "npm-shrinkwrap.json"}:
        value = json.loads(data)
        return (isinstance(value, dict) and type(value.get("lockfileVersion")) is int
                and value["lockfileVersion"] in {1, 2, 3}
                and not value.keys() - {"name", "version", "lockfileVersion", "requires", "packages", "dependencies"}
                and isinstance(value.get("packages", {} if value["lockfileVersion"] == 1 else None), dict)
                and isinstance(value.get("dependencies", {}), dict))
    if name == "pnpm-lock.yaml":
        return re.match(r"""\AlockfileVersion:\s*['"]?\d+(?:\.\d+)?['"]?[ \t]*\r?(?:\n|$)""", data) is not None
    return (data.startswith("#") and not data.startswith("#!") and ("# yarn lockfile v1" in data[:1024]
            or re.search(r"(?m)^__metadata:\s*\n[ \t]+version:[ \t]+\d+", data[:2048]) is not None))


def runtime_settings(root, settings, files, names, python, configuration, parsed_configs, modules):
    warnings, scripts = [], {}
    for relative in settings:
        path = root / relative
        try:
            size_limit = (32 if path.name in NODE_LOCKFILES else 1) * 1024 * 1024
            if path.resolve() != path or not path.is_file():
                raise ValueError
            if python and path.suffix.lower() in IMAGE_SUFFIXES:
                # Python rejects NUL bytes in executable input, regardless of its suffix.
                # The full source stamp is still checked around publication.
                with path.open("rb") as stream:
                    if b"\x00" in stream.read(4096):
                        continue
            if path.stat().st_size > size_limit:
                raise ValueError
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if str(path) in configuration and configuration[str(path)] != digest:
                language = "Python" if python else "TypeScript"
                warnings.append(f"{language} configuration changed during language analysis: {relative}. Run the command again.")
                continue
            configuration[str(path)] = digest
            if path.name == "tsconfig.json":
                if parsed_configs.get(str(path)) != digest:
                    raise ValueError("configuration outside the verified TypeScript project")
                continue
            if python and text_input(path):
                if plain_python_caller(raw, names, modules, markdown=path.suffix.lower() in TEXT_EXAMPLES):
                    warnings.append(f"Python program in {relative} may use the renamed symbol outside Rope's verified references.")
                if path.suffix.lower() in TEXT_EXAMPLES:
                    text = decoded_examples(raw).replace("\r\n", "\n").replace("\r", "\n")
                    # A document's text encoding and Markdown grammar are
                    # independent of Python's tokenizer, cookies and string rules.
                    markdown = path.suffix.lower() == ".md"
                    rendered = rendered_markdown_examples(text) if markdown else None
                    try:
                        fenced = rendered if rendered is not None else markdown_python_examples(text, None, commonmark=False)
                    except ValueError:
                        message = f"Could not verify every potential Python example in {relative}; inspect the preview."
                        if markdown and rendered is None:
                            message += " Install markdown-it-py in Orquesta's Python to resolve ambiguous Markdown boundaries."
                        warnings.append(message)
                        continue
                    if fenced and python_code_uses_names(fenced, names, modules, declared=True):
                        message = f"Python code examples in {relative} are outside Rope's verified references."
                        if markdown and rendered is None:
                            message += " Install markdown-it-py in Orquesta's Python to resolve ambiguous Markdown boundaries."
                        warnings.append(message)
                    prompts = "\n".join(markdown_content(line)[0] for line in text.split("\n"))
                    if doctest_uses_names(prompts, names, modules):
                        warnings.append(f"Python doctest examples in {relative} are outside Rope's verified references.")
                continue
            data = raw.decode("utf-8-sig")
            if path.name in NODE_LOCKFILES:
                if not dependency_lock(path.name, data):
                    raise ValueError("unknown dependency lock format")
                continue
            if path.suffix == ".json":
                value = json.loads(data)
                if not isinstance(value, dict):
                    raise ValueError
                data = json.dumps(value, ensure_ascii=False)
            if names.search(data):
                warnings.append(f"A symbol name is present in runtime configuration {relative}; inspect the preview.")
            if path.name == "package.json":
                metadata = {"name", "version", "private", "type", "description", "license", "author", "contributors",
                            "repository", "homepage", "bugs", "keywords", "engines", "packageManager", "dependencies",
                            "devDependencies", "peerDependencies", "optionalDependencies", "scripts"}
                commands = value.get("scripts", {})
                if value.keys() - metadata or not isinstance(commands, dict):
                    raise ValueError
                for script, command in commands.items():
                    if not isinstance(command, str) or not direct_node_check(command.split(" "), path.parent, root, files):
                        raise ValueError
                scripts[path.parent] = commands
        except (OSError, UnicodeError, ValueError):
            warnings.append(f"Unverified runtime configuration or executable commands in {relative}; inspect the preview.")
    if python:
        return warnings, None
    policies = rename_policies(root)
    for configured in policies:
        for entry in configured.get("checks", []) + configured.get("benchmarks", []):
            command = entry["command"]
            cwd = (root / entry.get("cwd", ".")).resolve()
            script = (command[2] if len(command) == 3 and command[:2] == ["npm", "run"] else
                      "test" if command == ["npm", "test"] else None)
            if (any(names.search(arg) for arg in command) or
                    not (command == ["git", "diff", "--check", "--no-ext-diff"] or
                         direct_node_check(command, cwd, root, files) or script in scripts.get(cwd, {}))):
                warnings.append(f"Unverified runtime policy command {entry['id']}; inspect the preview.")
    return warnings, hashlib.sha256(json.dumps(policies, sort_keys=True).encode()).hexdigest()


def pytest_collection_hook(name):
    return isinstance(name, str) and (name.startswith(("pytest_collect", "pytest_pycollect")) or name in {
        "pytest_ignore_collect", "pytest_itemcollected", "pytest_make_collect_report", "pytest_generate_tests",
        "pytest_deselected", "pytest_configure", "pytest_addhooks", "pytest_plugins", "pytest_plugin_registered",
    })


class NamespaceObservers:
    """Track the builtin namespace observers through project imports and reexports."""

    namespace_queries = frozenset(("dir", "vars", "locals", "globals"))
    dynamic_builtins = frozenset(("eval", "exec", "compile", "getattr", "setattr", "delattr",
                                 "hasattr", "__import__", "__dict__", "__getattribute__"))
    names = namespace_queries | dynamic_builtins

    def __init__(self, identities):
        self.identities = identities
        self.modules = {"builtins", "importlib"}
        for identity in identities.values():
            parts = identity.split(".")
            self.modules.update(".".join(parts[:i]) for i in range(1, len(parts) + 1))
        self.members = {("builtins", name): {"builtins." + name} for name in self.names}
        self.members["importlib", "import_module"] = {"importlib.import_module"}
        self.functions = set().union(*self.members.values())
        self.dynamic = self.functions - {"builtins." + name for name in self.namespace_queries}
        for module in self.modules:
            parent, _, name = module.rpartition(".")
            if parent:
                self.members.setdefault((parent, name), set()).add(module)
        self.imports = {}

    def register(self, path, node, base, alias):
        destination = (self.identities[path], alias.asname or alias.name.split(".")[0])
        if isinstance(node, ast.ImportFrom):
            self.imports.setdefault((base, alias.name), set()).add(destination)
            if base in self.modules and alias.name == "__builtins__":
                self.members.setdefault(destination, set()).add("builtins")
            module = ".".join(filter(None, (base, alias.name)))
        else:
            module = alias.name if alias.asname else alias.name.split(".")[0]
        if module in self.modules:
            self.members.setdefault(destination, set()).add(module)

    def finish(self):
        pending = list(self.members)
        while pending:
            source = pending.pop()
            for destination in self.imports.get(source, ()):
                values = self.members.setdefault(destination, set())
                additions = self.members[source] - values
                if additions:
                    values.update(additions)
                    pending.append(destination)
        # A module holding an observer can also escape as a first-class value.
        parents = {}
        for (module, _), values in self.members.items():
            for value in values:
                parents.setdefault(value, set()).add(module)
        def carriers(functions):
            found = set()
            pending = list(functions)
            while pending:
                additions = parents.get(pending.pop(), set()) - found
                found.update(additions)
                pending.extend(additions)
            return found
        self.carriers = carriers(self.functions)
        self.dynamic_carriers = carriers(self.dynamic)

    def resolve(self, path, node):
        attrs = []
        while isinstance(node, ast.Attribute):
            attrs.append(node.attr)
            node = node.value
        if not isinstance(node, ast.Name):
            return set()
        values = set(self.members.get((self.identities[path], node.id), ()))
        if node.id in self.names:
            values.add("builtins." + node.id)
        if node.id == "__builtins__":
            values.add("builtins")
        for attribute in reversed(attrs):
            implicit = {"builtins"} if attribute == "__builtins__" and self.modules.intersection(values) else set()
            values = implicit | {member for value in values for member in self.members.get((value, attribute), ())}
        return values


def uses_dynamic_namespace(tree, symbol, rows, defining, observers, path, reachable):
    owners, changed, edited_values = {}, {tree} if defining else set(), set()
    sorted_rows = sorted(rows)
    pending = [(tree, tree)]
    while pending:
        node, owner = pending.pop()
        owners[node] = owner
        if (isinstance(node, ast.ImportFrom) and any(alias.name == symbol and alias.asname in (None, symbol) for alias in node.names)
                and contains_reference(node, sorted_rows)):
            changed.add(owner)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and contains_reference(node, sorted_rows):
            edited_values.add(owner)
        # A definition's signature and decorators evaluate in the enclosing
        # scope. Only its body has its own locals dictionary.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            body = {node.body} if isinstance(node, ast.Lambda) else set(node.body)
            pending.extend((child, node if child in body else owner) for child in ast.iter_child_nodes(node))
        else:
            pending.extend((child, owner) for child in ast.iter_child_nodes(node))
    # An escaped first-class observer could be called in any affected scope.
    called = {node.func for node in owners if isinstance(node, ast.Call)}
    qualified = {node.value for node in owners if isinstance(node, ast.Attribute)}
    # Dynamic execution can load the project from an assembled string even
    # when the ordinary import graph has no edge back to an edited source.
    escaped_functions = observers.functions if reachable else observers.dynamic
    escaped_modules = observers.carriers if reachable else observers.dynamic_carriers
    for node, owner in owners.items():
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and node not in called:
            targets = observers.resolve(path, node)
            if targets & escaped_functions:
                return True
            if node not in qualified and targets & escaped_modules:
                return True
        if isinstance(node, ast.Call):
            kinds = observers.resolve(path, node.func)
            if kinds & observers.dynamic:
                return True
            if any(not isinstance(arg, ast.Starred) for arg in node.args) or any(kw.arg is not None for kw in node.keywords):
                continue
            if "builtins.globals" in kinds and (tree in changed or tree in edited_values):
                return True
            if owner in changed and kinds.intersection({"builtins.dir", "builtins.vars", "builtins.locals"}):
                return True
            if owner in edited_values and kinds.intersection({"builtins.locals", "builtins.vars"}):
                return True
    return False


def contains_reference(node, rows):
    first = bisect_left(rows, node.lineno)
    return first < len(rows) and rows[first] <= node.end_lineno


def reflection_component(trees, edited, project):
    """Callers may inspect a dependency or pass their own frame to a helper."""
    from rope.base.libutils import modname
    identities = {path: modname(project.get_file(path)) for path in trees}
    observers = NamespaceObservers(identities)
    locations, edges = {}, {path: set() for path in trees}
    imported, exported = {}, {path: set() for path in trees}
    for path, module in identities.items():
        locations.setdefault(module, set()).add(path)
    for path, tree in trees.items():
        if tree is None:
            continue
        rows = sorted(ref["line"] for ref in edited.get(path, ()))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and contains_reference(node, rows):
                exported[path].add(node.name)
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            base = ""
            if isinstance(node, ast.ImportFrom):
                parts = identities[path].split(".")
                if not path.endswith("/__init__.py"):
                    parts.pop()
                parents = parts[:len(parts) - node.level + 1] if node.level and node.level <= len(parts) else []
                base = ".".join(filter(None, [*parents, node.module]))
            for alias in node.names:
                observers.register(path, node, base, alias)
                if isinstance(node, ast.ImportFrom):
                    for origin in locations.get(base, ()):
                        imported.setdefault((origin, alias.name), []).append((path, alias.asname or alias.name))
                module = ".".join(filter(None, (base, alias.name)))
                while module:
                    for other in locations.get(module, ()):
                        edges[path].add(other)
                        edges[other].add(path)
                    module = module.rpartition(".")[0]
    reached, pending = set(edited), list(edited)
    while pending:
        current = pending.pop()
        new = edges[current] - reached
        reached.update(new)
        pending.extend(new)
    # A "from" import also reexports the very same function under a new name,
    # with no ast.Name load in the exporting module. Follow each binding once.
    pending = [(path, name) for path in reached for name in exported[path]]
    while pending:
        current = pending.pop()
        for path, alias in imported.get(current, ()):
            if alias not in exported[path]:
                exported[path].add(alias)
                pending.append((path, alias))
    names = {}
    for path in reached:
        if exported[path]:
            names.setdefault(identities[path], set()).update(exported[path])
    observers.finish()
    return {path: exported[path] for path in reached}, {key: sorted(values) for key, values in names.items()}, observers


def python_binding_names(node):
    if isinstance(node, ast.alias):
        return (node.asname or node.name.split(".")[0],)
    if isinstance(node, ast.arg):
        return (node.arg,)
    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        return (node.id,)
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return node.names
    # Includes exception handlers, function/class declarations and match captures.
    return tuple(value for value in (getattr(node, "name", None), getattr(node, "rest", None)) if isinstance(value, str))


def observes_changed_code(tree, nodes, rows, changed, attributes):
    # Code objects expose instructions, constants and binding names. A function
    # containing an edited occurrence (including an enclosed scope) may be
    # invoked directly; handing it to arbitrary code can reveal that change.
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    direct = {node.func for node in nodes if isinstance(node, ast.Call)}
    stable, bindings, top_level = set(), {}, set(tree.body)
    rows = sorted(rows)
    for node in nodes:
        if isinstance(node, (*definitions, ast.Lambda)):
            affected = contains_reference(node, rows)
            if isinstance(node, ast.Lambda):
                if affected and node not in direct:
                    return True
            else:
                if affected and node.decorator_list:
                    return True
                if not affected and node in top_level and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.decorator_list:
                    stable.add(node.name)
        for name in python_binding_names(node):
            bindings[name] = bindings.get(name, 0) + 1
    stable = {name for name in stable if bindings[name] == 1}
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in changed and node not in direct:
            return True
        if not isinstance(node, ast.Attribute):
            continue
        if node.attr in attributes and node not in direct:
            return True
        if node.attr in {"__globals__", "__closure__"}:
            return True  # Even a stable function can expose the changed module dictionary.
        if node.attr == "__code__" or node.attr.startswith("co_"):
            receiver = node.value
            if node.attr.startswith("co_") and isinstance(receiver, ast.Attribute) and receiver.attr == "__code__":
                receiver = receiver.value
            if not (isinstance(receiver, ast.Name) and receiver.id in stable):
                return True
    return False


def independent_exception_formatter(nodes, modules, functions):
    # Capture-free formatting of a literal builtin exception has no connection
    # to a traceback. Positive proof excludes custom constructors and formatters.
    format_reads, value_reads, bindings = set(), set(), {}
    constructors = {"ValueError", "TypeError", "RuntimeError", "KeyError", "LookupError", "IndexError", "Exception"}
    for node in nodes:
        for name in python_binding_names(node):
            bindings[name] = bindings.get(name, 0) + 1
    constructors.difference_update(bindings)

    def literal_exception(expr):
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id in constructors
                and not expr.keywords and all(isinstance(arg, ast.Constant) for arg in expr.args)):
            return expr.func.id
        return None

    values = {}
    for node in nodes:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if bindings[name] == 1 and literal_exception(node.value):
                values[name] = node.value.func.id
    used_values = set()
    for node in nodes:
        if not isinstance(node, ast.Call) or node.keywords or len(node.args) not in (1, 2):
            continue
        target, exception = node.func, node.args[-1]
        if isinstance(target, ast.Attribute) and target.attr == "format_exception_only" and isinstance(target.value, ast.Name):
            formatter = target.value if target.value.id in modules else None
        else:
            formatter = target if isinstance(target, ast.Name) and target.id in functions else None
        if formatter is None:
            continue
        kind = values.get(exception.id) if isinstance(exception, ast.Name) else literal_exception(exception)
        if not kind:
            continue
        if len(node.args) == 2:
            first = node.args[0]
            if (isinstance(first, ast.Call) and isinstance(first.func, ast.Name) and first.func.id == "type" and "type" not in bindings
                    and not first.keywords and len(first.args) == 1 and isinstance(first.args[0], ast.Name)
                    and isinstance(exception, ast.Name) and first.args[0].id == exception.id):
                value_reads.add(first.args[0])
            elif not isinstance(first, ast.Name) or first.id != kind:
                continue
        format_reads.add(formatter)
        if isinstance(exception, ast.Name):
            value_reads.add(exception)
            used_values.add(exception.id)
    if not format_reads:
        return False  # A bare import can reexport an unverified formatter.
    watched = modules | functions
    return all((node.id not in watched or node in format_reads) and (node.id not in used_values or node in value_reads)
               for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load))


def observes_python_frames(nodes):
    # Traceback helpers can carry a caller's source, names and local variables
    # across project modules. A reexport or callback retains that capability.
    frame_sources = {
        "sys": {"_getframe", "_current_frames", "_current_exceptions", "settrace", "setprofile"},
        "inspect": {"currentframe", "stack", "trace", "getouterframes", "getinnerframes"},
    }
    frame_imports = {alias.asname or alias.name: frame_sources[alias.name] for node in nodes if isinstance(node, ast.Import)
                     for alias in node.names if alias.name in frame_sources}
    traceback_modules, formatters = set(), set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "traceback":
                    traceback_modules.add(alias.asname or alias.name)
                elif "traceback" in alias.name.split("."):
                    return True
        if isinstance(node, ast.ImportFrom):
            if not node.level and node.module in frame_sources and any(alias.name in frame_sources[node.module] for alias in node.names):
                return True
            if node.module == "traceback" and not node.level:
                if any(alias.name != "format_exception_only" for alias in node.names):
                    return True
                formatters.update(alias.asname or alias.name for alias in node.names)
            elif "traceback" in (node.module or "").split(".") or any("traceback" in alias.name.split(".") for alias in node.names):
                return True
        if isinstance(node, ast.keyword) and node.arg == "capture_locals" and not (
                isinstance(node.value, ast.Constant) and node.value.value is False):
            return True
        if isinstance(node, ast.Attribute) and (
                node.attr in {"f_locals", "f_globals", "f_back", "f_code", "gi_frame", "ag_frame", "cr_frame", "tb_frame", "__traceback__"}
                or isinstance(node.value, ast.Name) and node.attr in frame_imports.get(node.value.id, ())):
            return True
    return bool(traceback_modules or formatters) and not independent_exception_formatter(nodes, traceback_modules, formatters)


def python_apply_boundary(tree, symbol, new_name, affected_modules, rows, changed_calls, callable_attrs, observers, path, defining=False):
    if uses_dynamic_namespace(tree, symbol, rows, defining, observers, path, reachable=changed_calls is not None):
        return "Runtime name lookup or code execution"
    nodes = list(ast.walk(tree))
    if changed_calls is not None and observes_python_frames(nodes):
        return "Runtime name lookup through a Python frame or traceback"
    callees = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
    modules = {alias.asname or alias.name.split(".")[0] for node in nodes if isinstance(node, ast.Import)
               for alias in node.names}
    dynamic = NamespaceObservers.dynamic_builtins | {"__all__", "__getattr__", "import_module"}
    name_in_text = re.compile(r"(?<!\w)" + re.escape(symbol) + r"(?!\w)")
    example_names = re.compile(r"(?<!\w)(?:" + re.escape(symbol) + "|" + re.escape(new_name) + r")(?!\w)")
    for node in nodes:
        if (pytest_collection_hook(getattr(node, "name", None)) or pytest_collection_hook(getattr(node, "asname", None))
                or isinstance(node, ast.Name) and pytest_collection_hook(node.id)
                or isinstance(node, ast.keyword) and node.arg == "specname" and isinstance(node.value, ast.Constant)
                and pytest_collection_hook(node.value.value)):
            return "Custom pytest collection hook or plugin"
        if ((isinstance(node, ast.ImportFrom) and node.module == "doctest")
                or isinstance(node, ast.Import) and any(alias.name == "doctest" for alias in node.names)
                or isinstance(node, ast.Constant) and isinstance(node.value, str) and doctest_uses_names(node.value, example_names, affected_modules, collected=True)):
            return "Python doctest loading or executable examples"
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and name_in_text.search(node.value):
            return "The symbol is also present in runtime string data"
        if isinstance(node, ast.Name):
            spelling = node.id
        elif isinstance(node, ast.Attribute):
            spelling = node.attr
        else:
            spelling = None
        if spelling in dynamic:
            return "Runtime name lookup or code execution"
        if spelling == symbol and (id(node) not in callees or isinstance(node, ast.Attribute)
                                    and (not isinstance(node.value, ast.Name) or node.value.id not in modules)):
            return "The selected spelling is used outside a direct function call"
        if isinstance(node, ast.keyword) and node.arg is None:
            return "Dynamically expanded keyword arguments"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in dynamic:
            return "Dynamic Python namespace"
    if changed_calls is not None and observes_changed_code(tree, nodes, rows, changed_calls, callable_attrs):
        return "Python callable metadata may expose an edited binding"
    _, escaped = python_namespace_use(nodes, affected_modules, defining=defining)
    if escaped:
        return "The affected Python module namespace or an imported member escapes direct use"
    return None


def dynamic_python_access(tree, symbol, affected, impact=False):
    """Flag runtime lookups which the static engine cannot bind to an identifier."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        name = node.func.id
        if affected and (name in ("eval", "exec") or impact and name in ("globals", "locals", "vars")):
            return node.lineno
        if name in ("getattr", "setattr", "delattr", "hasattr") and len(node.args) > 1:
            key = node.args[1]
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                if key.value == symbol:
                    return node.lineno
            else:
                return node.lineno
    return None


@lru_cache(maxsize=1)
def darwin_metadata_api():
    c = ctypes
    lib = c.CDLL(None, use_errno=True)
    for name, result, args in (
        ("listxattr", c.c_ssize_t, [c.c_char_p, c.c_void_p, c.c_size_t, c.c_int]),
        ("getxattr", c.c_ssize_t, [c.c_char_p, c.c_char_p, c.c_void_p, c.c_size_t, c.c_uint32, c.c_int]),
        ("acl_get_file", c.c_void_p, [c.c_char_p, c.c_int]),
        ("acl_to_text", c.c_void_p, [c.c_void_p, c.POINTER(c.c_ssize_t)]),
        ("acl_free", c.c_int, [c.c_void_p]),
        ("copyfile", c.c_int, [c.c_char_p, c.c_char_p, c.c_void_p, c.c_uint32]),
    ):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    return lib


def darwin_attributes(path):
    lib, encoded = darwin_metadata_api(), os.fsencode(path)
    def read_attribute(name=None):
        def read(buffer, size):
            if name is None:
                return lib.listxattr(encoded, buffer, size, 0)
            return lib.getxattr(encoded, name, buffer, size, 0, 0)
        size = read(None, 0)
        if size < 0:
            raise OSError(ctypes.get_errno(), "Cannot inspect extended attributes", str(path))
        buffer = ctypes.create_string_buffer(size)
        if read(buffer, size) != size:
            raise policy.WorkflowError(f"Extended attributes changed while inspecting {path}.")
        return buffer.raw

    attrs = {key.hex(): hashlib.sha256(read_attribute(key)).hexdigest()
             for key in read_attribute().split(b"\0") if key}
    acl = lib.acl_get_file(encoded, 0x100)  # ACL_TYPE_EXTENDED
    if acl:
        try:
            length = ctypes.c_ssize_t()
            text = lib.acl_to_text(acl, ctypes.byref(length))
            if not text:
                raise OSError(ctypes.get_errno(), "Cannot read ACL", str(path))
            try:
                attrs["acl"] = hashlib.sha256(ctypes.string_at(text, length.value)).hexdigest()
            finally:
                lib.acl_free(text)
        finally:
            lib.acl_free(acl)
    elif ctypes.get_errno() != errno.ENOENT:
        raise OSError(ctypes.get_errno(), "Cannot inspect ACL", str(path))
    return attrs


def windows_security(path):
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    needed = wintypes.DWORD()
    # Compare owner, group and DACL. Refuse named data streams, which callers might edit independently.
    advapi.GetFileSecurityW(str(path), 7, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_string_buffer(needed.value)
    if not advapi.GetFileSecurityW(str(path), 7, buffer, needed.value, ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    class Stream(ctypes.Structure):
        _fields_ = [("size", ctypes.c_longlong), ("name", wintypes.WCHAR * 296)]
    data = Stream()
    kernel.FindFirstStreamW.restype = wintypes.HANDLE
    handle = kernel.FindFirstStreamW(str(path), 0, ctypes.byref(data), 0)
    if handle == ctypes.c_void_p(-1).value:
        if ctypes.get_last_error() != 38:  # ERROR_HANDLE_EOF
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        try:
            while True:
                if data.name != "::$DATA":
                    raise policy.WorkflowError(f"Rename needs manual review for named data streams on {path}.")
                if not kernel.FindNextStreamW(wintypes.HANDLE(handle), ctypes.byref(data)):
                    if ctypes.get_last_error() != 38:
                        raise ctypes.WinError(ctypes.get_last_error())
                    break
        finally:
            kernel.FindClose(wintypes.HANDLE(handle))
    return hashlib.sha256(buffer.raw).hexdigest()


def metadata_state(path):
    info = path.stat()
    if sys.platform == "darwin":
        attrs = darwin_attributes(path)
    elif os.name == "nt":
        attrs = windows_security(path)
    elif sys.platform.startswith("linux") and hasattr(os, "listxattr"):
        attrs = {k: hashlib.sha256(os.getxattr(path, k)).hexdigest() for k in os.listxattr(path)}
    else:
        raise policy.WorkflowError("Rename needs manual review because source metadata cannot be verified on this platform.")
    values = [info.st_uid, info.st_gid, getattr(info, "st_flags", 0), getattr(info, "st_file_attributes", 0), attrs]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def write_blob(source, path, content, mode):
    if os.name == "nt":
        if not ctypes.windll.kernel32.CopyFileW(str(source), str(path), True):
            raise ctypes.WinError()
    with path.open("r+b" if os.name == "nt" else "xb") as stream:
        stream.write(content)
        stream.truncate()
        stream.flush()
        os.fsync(stream.fileno())
    path.chmod(mode)
    if sys.platform == "darwin":
        if darwin_metadata_api().copyfile(os.fsencode(source), os.fsencode(path), None, 5):  # ACL | XATTR
            raise OSError(ctypes.get_errno(), "Cannot copy source ACL or extended attributes", str(source))
    elif sys.platform.startswith("linux") and hasattr(os, "listxattr"):
        for attr in os.listxattr(source):
            os.setxattr(path, attr, os.getxattr(source, attr))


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


def matches(path, digest, mode, metadata=None):
    return (not path.is_symlink() and path.is_file() and stat.S_IMODE(path.stat().st_mode) == mode
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest and (metadata is None or metadata_state(path) == metadata))


def present(path):
    return os.path.lexists(path)


def link_exclusive(source, target):
    # A regular rename/replace could discard a save made between our check and publication.
    # link() atomically fails if an editor has already populated the destination.
    if source.is_symlink():
        os.symlink(os.readlink(source), target)
    else:
        os.link(source, target)


def publish_source(target, original, prepared, published, before, mode, metadata):
    # Capture the *actual* inode atomically, then check its content and permissions.
    os.rename(target, original)
    if not matches(original, hashlib.sha256(before).hexdigest(), mode, metadata):
        raise policy.WorkflowError(f"A target changed before replacement: {target.name}")
    link_exclusive(prepared, target)
    published.touch()


def recover_target(target, original, candidate, displaced, published, replacement, mode, metadata):
    if not present(original):
        return True  # This target was never moved.
    metadata = metadata or metadata_state(original)
    if present(displaced) and not matches(displaced, replacement, mode, metadata):
        if not present(target):
            link_exclusive(displaced, target)
        return False
    if present(target) and not target.is_symlink() and not original.is_symlink() and target.samefile(original):
        return True  # A prior recovery completed this target.
    if present(target):
        if present(displaced) or not matches(target, replacement, mode, metadata) or not target.samefile(candidate):
            return False
        # Recheck what we actually removed. A concurrent save at this point survives in Git.
        os.rename(target, displaced)
        if not matches(displaced, replacement, mode, metadata):
            if not present(target):
                link_exclusive(displaced, target)
            return False
    elif published.exists() and not present(displaced):
        return False  # A user removed the published target.
    link_exclusive(original, target)
    return True


def new_archive(root):
    parent = policy.git_path(root, "--git-common-dir") / "orquesta"
    if parent.resolve() != parent:
        raise policy.WorkflowError("Rename requires a regular private Git recovery directory.")
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="rename-", dir=parent))


def recover(root, journal):
    transaction = json.loads(journal.read_text(encoding="utf-8"))
    if not isinstance(transaction, dict) or transaction.get("version") not in (2, 3):
        raise policy.WorkflowError(f"Earlier rename recovery needs manual inspection. Original copies are in {journal}.")
    directory = transaction["directory"]
    if not isinstance(directory, str) or not re.fullmatch(r"rename-[A-Za-z0-9_-]+", directory):
        raise policy.WorkflowError(f"Invalid rename recovery directory in {journal}.")
    parent = policy.git_path(root, "--git-common-dir") / "orquesta" if transaction["version"] == 3 else journal.parent
    storage = parent / directory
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
                                      storage / f"{i}.published", record["replacement"], record["mode"], record.get("metadata"))
        except (OSError, policy.WorkflowError):
            restored = False
        if not restored:
            preserved.append(record["path"])
    if preserved:
        raise policy.WorkflowError("Concurrent edits preserved in " + ", ".join(preserved)
                                   + f". Inspect private recovery copies in {storage} and journal {journal}.")
    if transaction["version"] == 2:
        archive = storage
        if storage.parent != policy.git_path(root, "--git-common-dir") / "orquesta":
            # A legacy linked-worktree journal is deleted by git worktree remove.
            # Preserve opened inodes in the common Git directory before releasing it.
            archive = new_archive(root)
            for i in range(len(transaction["targets"])):
                for suffix in (".before", ".new", ".rollback"):
                    file = storage / f"{i}{suffix}"
                    if present(file):
                        link_exclusive(file, archive / file.name)
        policy.write_json(archive / "manifest.json", {**transaction, "directory": archive.name, "worktree": str(root)})
    # Restored or temporarily published files may still have open writers.
    journal.unlink()


def verify_configuration(inputs):
    for path, expected in inputs.items():
        file = Path(path)
        if expected is None:
            changed = file.is_file()
        else:
            try:
                changed = hashlib.sha256(file.read_bytes()).hexdigest() != expected
            except (FileNotFoundError, NotADirectoryError):
                changed = True
        if changed:
            if file.suffix.lower() in TEXT_EXAMPLES:
                raise policy.WorkflowError(f"Python doctest input changed: {path}. Run the command again.")
            if file.name in (*PYTEST_CONFIG, "conftest.py"):
                raise policy.WorkflowError(f"Python pytest collection configuration changed: {path}. Run the command again.")
            raise policy.WorkflowError(f"TypeScript configuration changed or a runtime source changed: {path}. Run the command again.")


def verify_sources(root, suffixes, expected, collection_context=None):
    paths, omissions, settings = source_inventory(root, suffixes)
    require_materialized_sources(omissions)
    if collection_context is not None:
        try:
            if ".py" in suffixes:
                _, _, current = pytest_context(root)
            else:
                current = hashlib.sha256(json.dumps(rename_policies(root), sort_keys=True).encode()).hexdigest()
        except (OSError, ValueError, policy.WorkflowError) as error:
            raise policy.WorkflowError("Runtime or pytest collection configuration changed. Run the command again.") from error
        if current != collection_context:
            raise policy.WorkflowError("Runtime or pytest collection configuration changed. Run the command again.")
    if sorted(paths + settings) != sorted(expected) or any(file_stamp(root / p) != stamp for p, stamp in expected.items()):
        raise policy.WorkflowError("Repository sources changed during analysis or publication. Run the command again.")


def write_changes(root, edits, journal, configuration=None, source_stamps=None, suffixes=None, collection_context=None, check_inputs=None):
    journal.parent.mkdir(parents=True, exist_ok=True)
    storage = new_archive(root)
    records = [{"path": path, "original": hashlib.sha256(before).hexdigest(),
                "replacement": hashlib.sha256(after).hexdigest(), "mode": mode}
               for path, before, after, mode in edits]
    transaction = {"version": 3, "directory": storage.name, "worktree": str(root), "git": git_state(root), "targets": records}
    started = False
    expected = dict(source_stamps) if source_stamps is not None else None
    try:
        for i, (path, _, after, mode) in enumerate(edits):
            if (root / path).stat().st_dev != storage.stat().st_dev:
                raise policy.WorkflowError("Rename requires project sources and their private Git recovery directory on the same filesystem.")
            source, candidate = root / path, storage / f"{i}.new"
            metadata = metadata_state(source)
            write_blob(source, candidate, after, mode)
            if metadata_state(candidate) != metadata:
                raise policy.WorkflowError(f"Rename could not preserve source metadata (owner, attributes or ACL) of {path}.")
            records[i]["metadata"] = metadata
        verify_configuration(configuration or {})
        if expected is not None:
            verify_sources(root, suffixes, expected, collection_context)
        if check_inputs:
            check_inputs()
        policy.write_json(storage / "manifest.json", transaction)
        policy.write_json(journal, transaction)
        started = True
        for i, (path, before, _, mode) in enumerate(edits):
            target = root / path
            if target.resolve() != target:
                raise policy.WorkflowError(f"A target changed before publication: {path}")
            publish_source(target, storage / f"{i}.before", storage / f"{i}.new",
                           storage / f"{i}.published", before, mode, records[i]["metadata"])
            if expected is not None:
                expected[path] = file_stamp(storage / f"{i}.new")
        # A pre-existing open descriptor may have changed the displaced inode during publication.
        for i, (path, before, after, mode) in enumerate(edits):
            if (not matches(storage / f"{i}.before", hashlib.sha256(before).hexdigest(), mode, records[i]["metadata"]) or
                    not matches(root / path, hashlib.sha256(after).hexdigest(), mode, records[i]["metadata"])):
                raise policy.WorkflowError(f"A target changed during publication: {path}")
        verify_configuration(configuration or {})
        if transaction["git"] != git_state(root):
            raise policy.WorkflowError("HEAD or the Git index changed during the rename.")
        if expected is not None:
            verify_sources(root, suffixes, expected, collection_context)
        if check_inputs:
            check_inputs()
            # Recheck the published inodes and Git state after walking all check inputs.
            if expected is not None:
                verify_sources(root, suffixes, expected, collection_context)
            if transaction["git"] != git_state(root):
                raise policy.WorkflowError("HEAD or the Git index changed during the rename.")
        journal.unlink()
    except BaseException:
        if journal.exists():
            recover(root, journal)
        elif not started:
            shutil.rmtree(storage)
        raise
    # The displaced inodes remain linked here. A writer can finish even after
    # this process exits or the linked worktree is removed.
    return storage


class RenamePreviewError(policy.WorkflowError):
    def __init__(self, report, error):
        super().__init__(str(error))
        report["verification"] = {"status": "fail", "detail": str(error)}
        if isinstance(error, orquesta_rename_verify.CheckFailure):
            report["verification"]["checks"] = error.checks
        self.report = report


def analyze(command, args):
    root = policy.repo_root()
    given, line, column = args.location
    target = Path(os.path.abspath(given))
    if target != target.resolve() or root not in target.parents:
        raise policy.WorkflowError("Choose a regular repository file without symlinks.")
    file = target.relative_to(root).as_posix()
    python = target.suffix == ".py"
    suffixes = {".py", ".pyi"} if python else JS_EXTENSIONS
    new_name = getattr(args, "to", None)
    if command == "rename" and not new_name:
        raise policy.WorkflowError("Choose a nonempty identifier.")
    apply = getattr(args, "apply", False)
    check = apply or getattr(args, "check", False) is True
    if apply:
        guard_worktree(root)
        git_dir = policy.git_path(root, "--git-dir")
        journal = git_dir / "orquesta" / "rename-transaction.json"
        lock = git_dir / "orquesta-rename.lock"
        if journal.exists():
            with rename_lock(lock):
                if journal.exists():
                    recover(root, journal)
    paths, omissions, settings = source_inventory(root, suffixes)
    if check:
        require_materialized_sources(omissions)
    if file not in paths:
        raise policy.WorkflowError("Choose a Git-visible Python or TypeScript/JavaScript source file.")
    linked = {p for p in paths if (root / p).resolve() != root / p}
    regular = [p for p in paths if p not in linked]
    if any(not (root / p).is_file() or (root / p).resolve() != root / p for p in settings):
        omissions.append("Missing or linked runtime configuration in the checkout")
        if check:
            require_materialized_sources(omissions)
    stamps = {p: file_stamp(root / p) for p in regular + settings} if check else {}
    report = engine_report(root, {"file": file, "line": line, "column": column,
                                  "to": new_name, "files": [p for p in regular if not p.endswith(".pyi")],
                                  "impact": command == "impact"}, python)
    if omissions:
        report["incomplete"] = True
        report["warnings"].extend("Incomplete tracked source graph: " + warning for warning in omissions)
    if linked:
        report["incomplete"] = True
        report["warnings"].append("Linked sources or type stubs are outside the verified program: " + ", ".join(sorted(linked)))
    configuration = report.pop("configuration_inputs", {})
    primitives = report.pop("primitive_exports", {})
    exports = report.pop("callable_exports", {})
    edit_snapshots = report.pop("edit_snapshots", {})
    parsed_configs = {str(Path(path)): digest for path, digest in report.pop("parsed_configs", {}).items()}
    collection_context = report.pop("pytest_collection_context", None)
    symbol = report["symbol"]
    refs = sorted(report["references"], key=lambda r: (r["path"], r["line"], r["column"]))
    if not refs or not set(r["path"] for r in refs) <= set(paths):
        raise policy.WorkflowError("No complete, editable references were found at this position.")
    by_file = grouped(refs)
    scope = "Static references in Git-visible project sources. Test files are direct references only."
    if command == "rename":
        scope += (" Apply covers ordinary undecorated module functions with direct calls and imports. Module initialization and helper bodies must use verified static operations. Package exports, test definitions and runner hooks require manual review." if python else
                  " Apply covers ordinary module functions and primitive constants, with static named imports or reexports.")
        scope += " Automatic application requires verified test commands and project configurations. Generated files, external callers and runtime registrations require separate review."
    report.update(references=refs, tests=sorted(p for p in by_file if is_test(p)), scope=scope, status="analyzed")
    if command == "impact":
        return report
    if new_name == symbol:
        raise policy.WorkflowError("The new name is identical to the current symbol.")
    names = re.compile(r"(?<![\w$])(?:" + re.escape(symbol) + "|" + re.escape(new_name) + r")(?![\w$])")
    # The language analysis also stamped local configuration that Git ignores.
    settings = set(settings)
    extra_names = set(PYTEST_CONFIG) if python else {"package.json", "tsconfig.json"}
    for entry, digest in configuration.items():
        path = Path(entry)
        if (digest and path.name in extra_names and root in path.parents
                and "node_modules" not in path.relative_to(root).parts):
            settings.add(path.relative_to(root).as_posix())
    try:
        runtime_warnings, policy_context = runtime_settings(root, sorted(settings), set(regular), names, python, configuration, parsed_configs, PythonRenameScope(by_file, primitives, exports))
    except (OSError, ValueError, policy.WorkflowError) as error:
        runtime_warnings, policy_context = [f"Cannot verify runtime configuration: {error}"], None
    if runtime_warnings:
        report["incomplete"] = True
        report["warnings"].extend(warning for warning in runtime_warnings if warning not in report["warnings"])
    if not python:
        collection_context = policy_context
    if python:
        namespace_paths = [p for p in paths if new_name in
                           {unicodedata.normalize("NFKC", part) for part in Path(p).with_suffix("").parts}]
        if namespace_paths:
            report["incomplete"] = True
            report["warnings"].append("The destination is also a Python module or package name in " + ", ".join(namespace_paths))
    patches = []
    edits = []
    old_literal = re.compile(r"""(["'`])""" + re.escape(symbol) + r"\1")
    collision = re.compile(r"(?<![\w$])" + re.escape(new_name) + r"(?![\w$])")
    residuals = []
    other_mentions = []
    old_word = re.compile(r"(?<![\w$])" + re.escape(symbol) + r"(?![\w$])")
    for p in regular:
        if python and p.endswith(".pyi"):
            # Rope edits .py sources only. A sibling stub or a separate stub
            # package can publish the same name independently of that source.
            try:
                with tokenize.open(str(root / p)) as stream:
                    stub = unicodedata.normalize("NFKC", stream.read())
            except (LookupError, OSError, SyntaxError, UnicodeError):
                stub = None
            if (stub is None or Path(p).with_suffix(".py").as_posix() in by_file
                    or old_word.search(stub) or re.search(r"\bimport\s+\*", stub)):
                report["incomplete"] = True
                report["warnings"].append(f"Python type stub {p} may publish the renamed API independently.")
            continue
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
            if report["engine"] == "typescript":
                after = replace_typescript_refs(text, by_file[p], symbol, new_name, edit_snapshots.get(p))
            else:
                after = replace_refs(text, by_file[p], symbol, new_name)
            bom = "\ufeff" if data.startswith(codecs.BOM_UTF8) else ""
            patches.append(unified(p, bom + text, bom + after))
            if check:
                edits.append((p, data, (bom + after).encode("utf-8"), stamps[p][3] & 0o7777))
        resolved = {(ref["line"], ref["column"]) for ref in by_file.get(p, [])}
        line_break = r"\r\n|[\r\n]" if python else r"\r\n|[\r\n\u2028\u2029]"
        for i, source in enumerate(re.split(line_break, text), 1):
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
    if check:
        try:
            if report["incomplete"]:
                raise policy.WorkflowError("Rename needs manual review: " + " ".join(report["warnings"]))
            verify_configuration(configuration)
            verify_sources(root, suffixes, stamps, collection_context)
            report["verification"], check_inputs = orquesta_rename_verify.rehearse(root, edits, configuration)
            if not apply:
                check_inputs()
                verify_configuration(configuration)
                verify_sources(root, suffixes, stamps, collection_context)
        except (policy.WorkflowError, OSError, subprocess.TimeoutExpired) as error:
            raise RenamePreviewError(report, error) from error
    if apply:
        with rename_lock(lock):
            if journal.exists():
                raise policy.WorkflowError("A previous rename needs recovery. Run the command again.")
            report["recovery_directory"] = str(write_changes(root, edits, journal, configuration, stamps, suffixes, collection_context, check_inputs))
        report["status"] = "applied"
    return report


def main(command, argv):
    parser = argparse.ArgumentParser(prog="orquesta " + command)
    parser.add_argument("location", type=location, help="file:line:column (one-based Unicode character positions)")
    parser.add_argument("--json", action="store_true", help="emit machine-readable evidence")
    if command == "rename":
        parser.add_argument("--to", required=True, metavar="NAME")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--check", action="store_true", help="run project checks on the patch in a private copy")
        mode.add_argument("--apply", action="store_true", help="check the patch in a private copy, then apply in the task worktree")
    args = parser.parse_args(argv)
    try:
        result = analyze(command, args)
    except RenamePreviewError as exc:
        result = exc.report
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
                print(f"Original files retained in {result['recovery_directory']} (see manifest.json).")
            if result.get("verification", {}).get("status") == "pass":
                for check in result["verification"]["checks"]:
                    print(f"Passed in private checkout: {check['id']} ({check['seconds']} s)")
    if result.get("verification", {}).get("status") == "fail":
        print(f"orquesta {command}: {result['verification']['detail']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__" and sys.argv[1:] == ["--rope"]:
    try:
        print(json.dumps(rope_report(Path.cwd(), json.load(sys.stdin))))
    except (policy.WorkflowError, OSError, UnicodeError, ValueError) as error:
        sys.exit(str(error))
