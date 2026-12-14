"""File and project-check witnesses for a second independent review."""

import ast
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path, PureWindowsPath

import orquesta_policy as policy
from orquesta_usage import json_object, process_output

MAX_CLAIMS = 6
MAX_LINKS = 6
MAX_FILES = 64
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_CONTEXT_BYTES = 8192
MAX_TEST_BYTES = 64 * 1024
MAX_LOOKUP_BYTES = 256 * 1024
ROLES = ("source", "test", "consumer")
CLAIM_INSTRUCTIONS = (
    ' Optionally report up to six specific claims examined in a "claims" array. Each has a short "statement" '
    'and "dependencies": [{"role":"source|test|consumer","path":"relative/path","symbol":"name","line":1,"column":1}]. '
    'Link the actual files examined, including callers/tests where relevant. A claim or blocker may include '
    'a "check" (one supplied project check ID) and "input" (a concrete example as text). '
    'Blockers may also have dependencies. Cite only evidence available to you.'
)


def context_key(brief, data):
    encoded = json.dumps([brief, data], sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def short_text(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit


def valid_path(value):
    if not short_text(value, 512) or "\\" in value or "\0" in value or PureWindowsPath(value).drive:
        return False
    return not Path(value).is_absolute() and all(part not in ("", ".", "..", ".git") for part in value.split("/"))


def digest(root, path, allowed):
    if path not in allowed:
        return None
    file = root / path
    try:
        if file.resolve() != file or not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
            return None
        with file.open("rb") as stream:
            content = stream.read(MAX_FILE_BYTES + 1)
    except (OSError, RuntimeError):
        return None
    return hashlib.sha256(content).hexdigest() if len(content) <= MAX_FILE_BYTES else None


def file_digests(root, current, paths):
    names = {name for name in paths if valid_path(name)}
    if not names:
        return {}
    tracked = policy.git(root, "--literal-pathspecs", "ls-files", "--cached", "-z", "--", *sorted(names))
    allowed = set(policy.split_paths(tracked)) | set(current["untracked"])
    return {name: digest(root, name, allowed) for name in sorted(names)}


def claim(raw, kind):
    if not isinstance(raw, dict):
        return None
    statement = raw.get("message") if kind == "finding" else raw.get("statement")
    if not short_text(statement, 600):
        return None
    links = raw.get("dependencies", [])
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        return None
    if kind == "finding":
        links = [{"role": "source", "path": raw.get("path"), "line": raw.get("line")}, *links]
    result = {"kind": kind, "statement": statement, "dependencies": []}
    for link in links:
        if not isinstance(link, dict) or link.get("role") not in ROLES or not valid_path(link.get("path")):
            return None
        location = {"path": link["path"], "role": link["role"]}
        if short_text(link.get("symbol"), 128):
            location["symbol"] = link["symbol"]
        if type(link.get("line")) is int and link["line"] > 0:
            location["line"] = link["line"]
            if type(link.get("column")) is int and link["column"] > 0:
                location["column"] = link["column"]
        if location not in result["dependencies"]:
            if len(result["dependencies"]) >= MAX_LINKS:
                return None
            result["dependencies"].append(location)
    if not result["dependencies"]:
        return None
    for name, limit in (("check", 128), ("input", 256)):
        if short_text(raw.get(name), limit):
            result[name] = raw[name]
    return result


def observed_test(root, current, report, check, path, name, calls):
    if (not valid_path(path) or not short_text(name, 512) or policy.explicit_test_file(check) != path
            or not report or report.get("fingerprint") != current.get("fingerprint") or not report.get("head")):
        return None
    source = read_source(root, path, MAX_TEST_BYTES)
    if not source:
        return None
    if path.endswith(".py"):
        method = policy.python_test_method(root, check, path)
        verified = method and name == ".".join(method[:3]) and python_test_shape(source) is not None
    else:
        verified = name == policy.node_test_name(root, path) and typescript_test_shape(source) is not None
    if not verified:
        return None
    targets = verified_test_targets(root, check, path, source, calls)
    # Git can check out LF blobs as CRLF. Both supported runners treat these line endings alike.
    digest = hashlib.sha256(source.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    return {"path": path, "name": name, "command": list(check["command"]), "cwd": check.get("cwd", "."),
            "fingerprint": current["fingerprint"], "head": report["head"], "source_sha256": digest, "called_sources": targets}


def capture(root, current, data, brief, response, report, comparison=None):
    findings = response["blocking"][:MAX_CLAIMS]
    claims = response.get("claims", [])
    entries = [claim(item, "finding") for item in findings]
    if isinstance(claims, list):
        entries.extend(claim(item, "claim") for item in claims[:MAX_CLAIMS - len(findings)])
    entries = [item for item in entries if item]
    selected = {item["id"]: item for item in (report or {}).get("checks", [])}
    checks = {entry["id"]: entry for entry in data.get("checks", [])}
    executions = {}
    current_observations = (comparison or {}).get("test_executions", {})
    paths = current["paths"][:MAX_FILES]
    files = file_digests(root, current, paths + [link["path"] for item in entries for link in item["dependencies"]])
    for item in entries:
        check_id = item.get("check")
        if check_id not in selected or check_id not in checks:
            item.pop("check", None)
        elif check_id not in executions:
            # Provider claims can nominate a check, but only a local observation can certify it.
            row = selected[check_id]
            proof = current_observations.get(check_id)
            if proof is None and row.get("status") == "pass" and not row.get("cached"):
                proof = observed_test(root, current, report, checks[check_id],
                                      row.get("executed_test_file"), row.get("executed_test_name"), row.get("observed_calls", []))
            if proof is not None and any(link["role"] == "test" and link["path"] == proof["path"]
                                         for link in item["dependencies"]):
                executions[check_id] = proof
        for link in item["dependencies"]:
            link["sha256"] = files[link["path"]]
    return {"evidence_key": context_key(brief, data), "claims": entries, "test_executions": executions,
            "reviewed_files": {path: files.get(path) for path in paths},
            "files_truncated": len(current["paths"]) > MAX_FILES,
            "claims_truncated": (len(response["blocking"]) + (len(claims) if isinstance(claims, list) else 0)
                                 > len(entries))}


def compare(root, current, data, brief, previous, report, deadline=None):
    if (previous.get("version") != 1 or previous.get("risk") not in ("logic", "critical")
            or previous.get("provider") not in ("claude", "codex")
            or previous.get("base") != current["base"] or not previous.get("session")
            or previous.get("evidence_key") != context_key(brief, data)):
        return None
    old = previous.get("reviewed_files")
    raw_claims = previous.get("claims")
    if not isinstance(old, dict) or len(old) > MAX_FILES or not isinstance(raw_claims, list):
        return None
    claims = []
    for raw in raw_claims[:MAX_CLAIMS]:
        if not isinstance(raw, dict) or raw.get("kind") not in ("claim", "finding"):
            continue
        item = claim(raw, "claim")
        if not item or len(item["dependencies"]) != len(raw["dependencies"]):
            continue
        item["kind"] = raw["kind"]
        for link, saved in zip(item["dependencies"], raw["dependencies"]):
            link["previous"] = saved.get("sha256")
        claims.append(item)
    names = set(old) | set(current["paths"][:MAX_FILES])
    names.update(link["path"] for item in claims for link in item["dependencies"])
    now = file_digests(root, current, names)
    current_paths = set(current["paths"][:MAX_FILES])
    delta = sorted(set(old) ^ current_paths)
    unknown = []
    if previous.get("fingerprint") != current["fingerprint"]:
        for path in sorted(set(old) & current_paths):
            if old[path] != now.get(path):
                delta.append(path)
            elif not now.get(path):
                unknown.append(path)
    checks = {item["id"]: item for item in (report or {}).get("checks", [])}
    configured = {item["id"]: item for item in data.get("checks", [])}
    witnesses = {}
    executed_tests = {}
    executions = {}
    unverified_tests = {}
    observer_failures = {}
    for item in claims:
        for link in item["dependencies"]:
            saved = link.pop("previous")
            actual = now.get(link["path"])
            link["state"] = ("unavailable" if not actual or not saved else "unchanged" if actual == saved else "changed")
        states = {link["state"] for link in item["dependencies"]}
        item["state"] = ("invalidated" if "changed" in states else
                         "unavailable" if "unavailable" in states else "dependencies-match")
        name = item.get("check")
        if not name or name in witnesses or name not in configured:
            continue
        observed = checks.get(name, {})
        executed = None
        reported_name = None
        calls = []
        if observed.get("status") != "pass":
            witnesses[name] = observed.get("status", "not-selected")
        elif not observed.get("cached"):
            if observed.get("observer_failure"):
                observer_failures[name] = observed["observer_failure"]
            witnesses[name] = observed.get("test_observation", "passed")
            executed = observed.get("executed_test_file")
            reported_name = observed.get("executed_test_name")
            calls = observed.get("observed_calls", [])
        else:
            # The per-agent timeout is separate from project checks. With an
            # explicit total budget, leave an optional replay out if it cannot
            # run under its own complete policy timeout.
            if deadline is not None and deadline - time.monotonic() < policy.test_replay_timeout(configured[name]):
                witnesses[name] = "insufficient-budget"
                continue
            observation_status = {}
            code, detail, _, executed, reported_name, calls = policy.run_test_check(
                root, configured[name], deadline, observation_status)
            # None means Orquesta could not obtain a process result. A negative
            # return code is an observed OS signal on the required process.
            if code is not None and code != 0:
                policy.invalidate_cached_check(root, name, current["fingerprint"])
                raise policy.WorkflowError(f"Review witness {name} did not pass: {detail[-500:].strip()}")
            if not policy.verification_state_matches(root, data, current, report["head"]):
                raise policy.WorkflowError(f"Change was modified during replay of review witness {name}")
            if code is None:
                witnesses[name] = "replay-unavailable"
                continue
            if observation_status.get("observer_failure"):
                observer_failures[name] = observation_status["observer_failure"]
            witnesses[name] = observation_status.get("test_observation", "replayed")
        if not isinstance(executed, str) or not executed:
            continue
        proof = observed_test(root, current, report, configured[name], executed, reported_name, calls)
        if proof:
            executed_tests[name] = executed
            executions[name] = proof
        else:
            unverified_tests[name] = executed
    return {"previous_fingerprint": previous.get("fingerprint"), "previous_head": previous.get("head"),
            "previous_provider": previous["provider"],
            "changed_paths": sorted(delta), "unavailable_paths": unknown,
            "partial": bool(previous.get("files_truncated") or len(current["paths"]) > MAX_FILES),
            "claims": claims, "witness_checks": witnesses, "executed_test_files": executed_tests,
            "test_executions": executions,
            **({"observer_failures": observer_failures} if observer_failures else {}),
            **({"unverified_test_files": unverified_tests} if unverified_tests else {})}


def prompt(comparison):
    # Keep full evidence in the receipt even when only a subset fits in the next review.
    def encoded(value):
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"))

    shown = dict(comparison)
    shown.pop("test_executions", None)  # Full local command receipts stay in the machine-readable record.
    for field in ("changed_paths", "unavailable_paths", "claims"):
        shown[field] = list(comparison[field])
    while len(encoded(shown)) > MAX_CONTEXT_BYTES:
        shown["partial"] = True
        if shown["changed_paths"]:
            shown["changed_paths"].pop()
        elif shown["unavailable_paths"]:
            shown["unavailable_paths"].pop()
        elif shown["claims"]:
            shown["claims"].pop()
        else:
            break
    return encoded(shown)


def summary(comparison):
    paths = comparison["changed_paths"]
    changed = ", ".join(paths[:5]) or "none recorded"
    if len(paths) > 5:
        changed += f" (+{len(paths) - 5} more)"
    witnesses = ", ".join(f"{name} {state}" for name, state in comparison["witness_checks"].items()) or "none linked"
    affected = sum(claim["state"] != "dependencies-match" for claim in comparison["claims"])
    suffix = " (incomplete)" if comparison["partial"] or comparison["unavailable_paths"] else ""
    text = (f"Previous review ({comparison['previous_provider']}, {comparison['scope']}, {comparison['reason']})"
            f" · {affected}/{len(comparison['claims'])} claims with changed or unavailable evidence"
            f" · changed files: {changed}{suffix} · checks: {witnesses}")
    lookup = comparison.get("symbol_lookup")
    if lookup:
        if lookup["status"] == "observed":
            return text + f" · {lookup['reference_count']} static reference(s) in newly affected files"
        return text + " · static relation unknown"
    return text


DYNAMIC = re.compile(r"\b(?:eval|exec|getattr|globals|__import__|import_module|require|import)\s*\(|\bReflect\.")
IMPORT_OR_FIXTURE = re.compile(r"^\s*(?:from\s|import\s|export\s|@|(?:async\s+)?def\s+(?:setUp|tearDown))")


def read_source(root, path, limit=MAX_FILE_BYTES):
    if Path(path).suffix.lower() not in (".py", ".ts", ".tsx", ".mts", ".cts"):
        return None
    try:
        file = root / path
        if file.resolve() != file or not file.is_file() or file.stat().st_size > limit:
            return None
        with file.open("rb") as stream:
            content = stream.read(limit + 1)
        if len(content) > limit:
            return None
        source = content.decode("utf-8")
    except (OSError, RuntimeError, UnicodeError):
        return None
    return None if DYNAMIC.search(source) else source


def excerpt(lines, link):
    path = link["path"]
    line = link.get("line")
    if not line:
        symbol = link.get("symbol")
        if not symbol:
            return None
        locations = [i + 1 for i, text in enumerate(lines) if re.search(r"\b" + re.escape(symbol) + r"\b", text)]
        if len(locations) != 1:
            return None
        line = locations[0]
    if line > len(lines):
        return None
    if link.get("symbol") and not re.search(r"\b" + re.escape(link["symbol"]) + r"\b", lines[line - 1]):
        return None
    start = max(0, line - 3)
    snippet = "\n".join(lines[start:line + 2])
    if len(snippet) > 1000:
        return None
    return {"path": path, "line": start + 1, "text": snippet}


def test_file(path):
    name = Path(path).name.lower()
    return (name.endswith("_test.py") or name.startswith("test_") and name.endswith(".py")
            or re.search(r"\.(?:test|spec)\.(?:ts|tsx|mts|cts)$", name) is not None)


def new_symbol_links(root, comparison, time_left):
    """Annotate an expanded review with direct references in newly affected files."""
    known = {link["path"] for claim in comparison["claims"] for link in claim["dependencies"]}
    extra = {p for p in comparison["changed_paths"] if p not in known and Path(p).suffix in (".py", ".ts", ".tsx", ".mts", ".cts")}
    if not extra:
        return
    status = {"status": "unknown", "reason": "no-unchanged-symbol-location"}
    comparison["symbol_lookup"] = status
    deadline = time.monotonic() + min(2.0, time_left() / 10)
    by_path = {}
    for item in comparison["claims"]:
        for link in item["dependencies"]:
            if (link["role"] == "source" and link["state"] == "unchanged" and link.get("line")
                    and link.get("symbol") and link["symbol"].isidentifier()):
                by_path.setdefault(link["path"], []).append((item, link))
    for path, locations in by_path.items():
        if deadline - time.monotonic() < 0.1:
            status["reason"] = "time-budget"
            return
        content = read_source(root, path, MAX_LOOKUP_BYTES)
        if not content:
            continue
        lines = content.splitlines()
        for item, link in locations:
            if deadline - time.monotonic() < 0.1:
                status["reason"] = "time-budget"
                return
            source = excerpt(lines, link)
            if not source:
                continue
            index = link["line"] - source["line"]
            text = source["text"].splitlines()[index]
            sites = list(re.finditer(r"\b" + re.escape(link["symbol"]) + r"\b", text))
            if link.get("column"):
                sites = [site for site in sites if site.start() <= link["column"] - 1 < site.end()]
            if len(sites) != 1:
                continue
            # Keep the optional local lookup within the remaining review budget.
            timeout = deadline - time.monotonic()
            if timeout < 0.1:
                status["reason"] = "time-budget"
                return
            location = f"{link['path']}:{link['line']}:{sites[0].start() + 1}"
            args = [sys.executable, "-B", str(Path(__file__).with_name("orquesta_main.py")), "impact", location, "--json"]
            try:
                code, output, _ = process_output(args, root, "", timeout, {**os.environ, "ORQUESTA_EXPERIMENTAL": "1"})
            except OSError:
                code, output = 1, ""
            analysis = json_object(output) if code == 0 and len(output) <= 512 * 1024 else {}
            if (analysis.get("symbol") != link["symbol"] or analysis.get("engine") not in ("rope", "typescript")
                    or not isinstance(analysis.get("references"), list)):
                status["reason"] = "timeout" if code == 124 else "engine-unavailable-or-unresolved"
                return
            references = []
            for ref in analysis["references"]:
                if (isinstance(ref, dict) and ref.get("path") in extra and ref.get("kind") == "reference"
                        and type(ref.get("line")) is int and ref["line"] > 0
                        and type(ref.get("column")) is int and ref["column"] > 0):
                    references.append({"path": ref["path"], "line": ref["line"], "column": ref["column"],
                                       "role": "test" if ref["path"] in analysis.get("tests", []) else "consumer"})
            item["new_references"] = references[:MAX_LINKS]
            comparison["symbol_lookup"] = {
                "symbol": link["symbol"], "engine": analysis["engine"], "location": location,
                "status": "observed" if references else "unknown", "reference_count": len(references),
                "partial": bool(analysis.get("incomplete") or len(references) > MAX_LINKS),
            }
            return


def python_test_shape(source):
    """Keep all bytes except literal examples in a single, identifiable test."""
    if "\r" in source.replace("\r\n", "") or any(
        re.search(r"coding[=:][ \t]*[-\w.]+", line) for line in source.split("\n", 2)[:2]
    ):
        return None
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None
    tests = []
    imported = set()
    unittest_module = False
    for node in tree.body:
        if isinstance(node, ast.Import):
            if any(name.name != "unittest" or name.asname for name in node.names):
                return None
            unittest_module = True
        elif isinstance(node, ast.ImportFrom):
            bindings = {name.asname or name.name for name in node.names}
            if bindings & {"*", "load_tests", "unittest"} or any(name.startswith("__") for name in bindings):
                return None
            imported.update(bindings)
        elif (isinstance(node, ast.ClassDef) and unittest_module and not node.decorator_list
              and node.name not in ("load_tests", "unittest") and not node.name.startswith("__")
              and not node.keywords and len(node.bases) == 1
              and isinstance(node.bases[0], ast.Attribute) and node.bases[0].attr == "TestCase"
              and isinstance(node.bases[0].value, ast.Name) and node.bases[0].value.id == "unittest"):
            # A custom run, setup, or loader can count a test without invoking its body.
            if len(node.body) != 1:
                return None
            fn = node.body[0]
            if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("test") or fn.decorator_list:
                return None
            tests.append(fn)
        else:
            return None
    if len(tests) != 1:
        return None

    # AST columns are UTF-8 byte offsets. Preserve all other bytes, including
    # comments, decorators, fixture bodies and executable module statements.
    lines = [row.encode("utf-8") for row in source.split("\n")]
    replacements = []
    for statement in tests[0].body:
        # The runner's summary cannot distinguish an evaluated assert from one stripped by
        # an optimized interpreter, wrapper or environment. Require an ordinary method call.
        if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
                and isinstance(statement.value.func, ast.Attribute) and statement.value.func.attr == "assertEqual"
                and isinstance(statement.value.func.value, ast.Name) and statement.value.func.value.id == "self"
                and not statement.value.keywords and len(statement.value.args) == 2):
            return None
        actual, expected = statement.value.args
        if (not isinstance(actual, ast.Call) or not isinstance(actual.func, ast.Name)
                or actual.func.id not in imported or actual.keywords):
            return None
        for value in [*actual.args, expected]:
            if isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.USub):
                value = value.operand
            if (isinstance(value, ast.Constant) and type(value.value) in (str, int, float, bool)
                    and value.lineno == value.end_lineno):
                replacements.append((value.lineno - 1, value.col_offset, value.end_col_offset, type(value.value).__name__))
            else:
                return None
    for row, start, end, kind in reversed(replacements):
        lines[row] = lines[row][:start] + ("<" + kind + ">").encode() + lines[row][end:]
    return b"\n".join(lines) if replacements else None


# Accept a small, completely recognized node:test module when the project has
# no compiler installed. Unknown syntax anywhere in the file gets full review.
TS_IDENT = r"[A-Za-z_$][\w$]*"
TS_STRING = r"""(?:"[^"\\\r\n]*"|'[^'\\\r\n]*')"""
TS_LITERAL = rf"(?:-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?|true|false|{TS_STRING})"
TS_HELPER_IMPORT = re.compile(
    rf"""import[ \t]+\{{[ \t]*({TS_IDENT})(?:[ \t]+as[ \t]+({TS_IDENT}))?[ \t]*\}}[ \t]+from[ \t]+(["'])(\./[\w./-]+)\3;""",
    re.ASCII,
)
TS_ASSERTION = re.compile(
    rf"assert\.(?:equal|strictEqual)\([ \t]*({TS_IDENT})\([ \t]*({TS_LITERAL})?[ \t]*\),[ \t]*({TS_LITERAL})[ \t]*\);",
    re.ASCII,
)


def typescript_test_shape(source):
    helpers = set()
    test_import = assert_import = False
    phase = "imports"
    result = []
    count = 0
    for raw in source.split("\n"):
        line = raw.strip(" \t\r")
        if len(raw) > 1024:
            return None
        if not line:
            result.append(raw)
            continue
        if phase == "imports":
            helper = TS_HELPER_IMPORT.fullmatch(line)
            if re.fullmatch(r"""import[ \t]+\{[ \t]*test[ \t]*\}[ \t]+from[ \t]+(["'])node:test\1;""", line):
                test_import = True
            elif re.fullmatch(r"""import[ \t]+assert[ \t]+from[ \t]+(["'])node:assert/strict\1;""", line):
                assert_import = True
            elif helper and (helper[2] or helper[1]) not in ("test", "assert"):
                helpers.add(helper[2] or helper[1])
            elif test_import and assert_import and policy.NODE_TEST_DECLARATION.fullmatch(line):
                phase = "body"
            else:
                return None
        elif phase == "body" and line == "});":
            phase = "closed"
        elif phase == "body":
            assertion = TS_ASSERTION.fullmatch(line)
            if not assertion or assertion[1] not in helpers:
                return None
            offset = len(raw) - len(raw.lstrip(" \t\r"))
            for group in (3, 2):
                if assertion[group] is not None:
                    start, end = assertion.span(group)
                    raw = raw[:offset + start] + "<literal>" + raw[offset + end:]
            count += 1
        else:
            return None
        result.append(raw)
    return "\n".join(result) if count and phase == "closed" else None


def ts_import_path(test_path, specifier):
    # Node ESM loads an explicit relative file. Packages, extension mapping,
    # directory indexes, aliases and transpiler-managed imports remain unverified.
    if not re.fullmatch(r"\./(?:[A-Za-z_0-9-]+/)*[A-Za-z_0-9-]+\.(?:ts|mts)", specifier):
        return None
    return (Path(test_path).parent / specifier).as_posix()


def direct_python_definition(root, path, name, line):
    source = read_source(root, path)
    if not source:
        return False
    try:
        tree = ast.parse(source)
    except (ValueError, SyntaxError, RecursionError):
        return False
    # The supplementary run cannot prove the binding was the same during the
    # original command if module initialization conditionally replaces the export.
    found = False
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and not node.decorator_list:
            if node.name == name:
                if found or node.lineno != line:
                    return False
                found = True
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            if any(alias.asname or alias.name == "*" or alias.name.split(".")[0] == name for alias in node.names):
                return False
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
              and node.targets[0].id != name and isinstance(node.value, ast.Constant)):
            continue
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        else:
            return False
    return found and not any(isinstance(node, (ast.Global, ast.Nonlocal))
                             or isinstance(node, ast.Attribute) and node.attr in ("modules", "__dict__", "__setattr__")
                             or isinstance(node, ast.Name) and node.id in ("setattr", "delattr", "vars", "locals")
                             for node in ast.walk(tree))


def ts_export_line(root, path, symbol):
    source = read_source(root, path)
    # Support a direct named declaration, before executable module statements.
    # Duplicate mentions, identifier escapes and metaprogramming can rebind an ESM
    # live export. Unrecognized module forms need the complete review.
    if (not source or "\\" in source or any(ord(ch) > 127 for ch in source)
            or len(re.findall(r"(?<![\w$])" + re.escape(symbol) + r"(?![\w$])", source)) != 1):
        return None
    pattern = re.compile(r"export[ \t]+function[ \t]+" + re.escape(symbol) + r"[ \t]*\(")
    for line, text in enumerate(source.splitlines(), 1):
        text = text.strip()
        if pattern.match(text):
            return line
        if (text and not text.startswith("//") and not re.fullmatch(
                r"""import[ \t]+\{[ \t\w,]+\}[ \t]+from[ \t]+(["'])node:[\w/-]+\1;""", text)):
            break
    return None


def verified_test_targets(root, check, path, source, calls):
    # Call sites come only from the complete, previously recognized assertion
    # grammar. A matching spelling in another module cannot certify a claim.
    bindings = {}
    invoked = set()
    if path.endswith(".py"):
        tree = ast.parse(source)
        helpers = [node for node in tree.body if isinstance(node, ast.ImportFrom)]
        if len(helpers) != 1 or len(helpers[0].names) != 1:
            return []
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0 and node.module.isidentifier():
                for alias in node.names:
                    if not alias.asname:
                        bindings[alias.name] = (Path(check.get("cwd", ".")) / (node.module + ".py")).as_posix()
            elif isinstance(node, ast.ClassDef):
                for assertion in node.body[0].body:
                    invoked.add(assertion.value.args[0].func.id)
        observed = {(row[0], row[1]): row[2] for row in calls
                    if isinstance(row, list) and len(row) == 3 and valid_path(row[0])
                    and short_text(row[1], 128) and type(row[2]) is int and row[2] > 0}
        return [{"path": bindings[name], "symbol": name, "line": observed[bindings[name], name]}
                for name in sorted(invoked) if name in bindings and (bindings[name], name) in observed
                and direct_python_definition(root, bindings[name], name, observed[bindings[name], name])]
    helper = None
    for text in source.splitlines():
        match = TS_HELPER_IMPORT.fullmatch(text.strip())
        if match:
            if helper or match[2]:
                return []
            helper = match
        assertion = TS_ASSERTION.fullmatch(text.strip())
        if assertion:
            invoked.add(assertion[1])
    if not helper or invoked != {helper[1]}:
        return []
    target = ts_import_path(path, helper[4])
    line = ts_export_line(root, target, helper[1]) if target else None
    return [{"path": target, "symbol": helper[1], "line": line}] if line else []


def unambiguous_python_module(root, path):
    file = root / path
    directory = file.with_suffix("")
    if directory.exists() or directory.is_symlink():
        return False
    # Native and bytecode siblings can shadow a .py file under other launchers.
    try:
        return not any(candidate.suffix.lower() in (".pyc", ".pyd", ".so", ".dylib")
                       for candidate in directory.parent.glob(directory.name + ".*"))
    except OSError:
        return False


def python_consumer_binding(root, consumer, source, cwd, imp):
    caller = Path(consumer).parent
    module = Path(source)
    if not imp.module or not imp.module.isidentifier() or imp.module != module.stem:
        return False
    if not unambiguous_python_module(root, module):
        return False
    if imp.level == 0:
        # A bare import is absolute, even inside a package. Under a nested
        # check cwd, importing the consumer from the repo can select a homonym.
        return caller == module.parent == Path(cwd) == Path(".")
    if imp.level != 1 or caller == Path(".") or caller != module.parent:
        return False
    # Only a regular package with a stable local search path can establish
    # a sibling binding statically. Namespace packages and path hooks reopen the PR.
    for package in (caller, *caller.parents):
        if package == Path("."):
            break
        directory = root / package
        init = read_source(root, (package / "__init__.py").as_posix(), MAX_TEST_BYTES)
        if (not package.name.isidentifier() or directory.with_suffix(".py").exists() or init is None):
            return False
        try:
            nodes = ast.parse(init).body
        except (ValueError, SyntaxError, RecursionError):
            return False
        if nodes and not (len(nodes) == 1 and isinstance(nodes[0], ast.Expr)
                          and isinstance(nodes[0].value, ast.Constant) and isinstance(nodes[0].value.value, str)):
            return False
    return True


def verified_consumer(root, link, source, cwd):
    # Establish only a static direct call. A consumer need not be executed by the
    # test. Unknown binding scopes and dynamic, package or aliased imports get full review.
    path, symbol = link["path"], source["symbol"]
    text = read_source(root, path, MAX_TEST_BYTES)
    if not text or link.get("symbol") != symbol or path == source["path"]:
        return False
    if path.endswith(".py") and source["path"].endswith(".py"):
        try:
            tree = ast.parse(text)
        except (ValueError, SyntaxError, RecursionError):
            return False
        if len(tree.body) != 2:
            return False
        imp, statement = tree.body
        if (not isinstance(imp, ast.ImportFrom) or not python_consumer_binding(root, path, source["path"], cwd, imp)
                or len(imp.names) != 1 or imp.names[0].name != symbol or imp.names[0].asname):
            return False
        if (not isinstance(statement, ast.Assign) or len(statement.targets) != 1
                or not isinstance(statement.targets[0], ast.Name) or statement.targets[0].id == symbol):
            return False
        call = statement.value
        return (isinstance(call, ast.Call) and not call.keywords and all(isinstance(v, ast.Constant) for v in call.args)
                and isinstance(call.func, ast.Name) and call.func.id == symbol and link.get("line") == call.lineno)
    if Path(path).suffix not in (".mts", ".ts") or Path(source["path"]).suffix not in (".mts", ".ts"):
        return False
    lines = [(line, raw.strip()) for line, raw in enumerate(text.splitlines(), 1) if raw.strip()]
    if len(lines) != 2:
        return False
    imp = TS_HELPER_IMPORT.fullmatch(lines[0][1])
    invocation = re.fullmatch(rf"(?:export[ \t]+)?const[ \t]+({TS_IDENT})[ \t]*=[ \t]*"
                              + re.escape(symbol) + rf"\([ \t]*(?:{TS_LITERAL})?[ \t]*\);", lines[1][1])
    return bool(imp and not imp[2] and imp[1] == symbol and ts_import_path(path, imp[4]) == source["path"]
                and invocation and invocation[1] != symbol and link.get("line") == lines[1][0])


def validated_test_edit(root, path, commit, source):
    blob = f"{commit}:{path}"
    size = policy.git(root, "cat-file", "-s", blob, required=False)
    if not size or int(size) > MAX_TEST_BYTES:
        return False
    before = policy.git(root, "cat-file", "blob", blob, required=False)
    if not before:
        return False
    try:
        before = before.decode("utf-8")
    except UnicodeError:
        return False
    shape = python_test_shape if path.endswith(".py") else typescript_test_shape
    old = shape(before)
    return old is not None and old == shape(source)


def commit_fingerprint(root, base, commit, data):
    raw = policy.split_paths(policy.git(root, "diff", "--raw", "--no-abbrev", "-z", "--no-renames",
                                        "--no-ext-diff", "--no-textconv", base, commit, "--"))
    entries = []
    for header, path in zip(raw[::2], raw[1::2]):
        _, mode, _, blob, _ = header.split()
        if mode not in ("100644", "100755"):
            return None
        entries.append((path, mode, blob))
    return hashlib.sha256(json.dumps([base, data, sorted(entries)], sort_keys=True).encode()).hexdigest()


def delta_context(root, current, data, previous, comparison, report):
    """Narrow to known test edits only when the previous revision and the witnesses can be reproduced."""
    commit = previous.get("reviewed_commit")
    if (not isinstance(commit, str) or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", commit)
            or commit != previous.get("head")
            or policy.git(root, "merge-base", "--is-ancestor", commit, "HEAD", required=False) is None):
        return None, "previous-tree-unavailable"
    if commit_fingerprint(root, current["base"], commit, data) != previous.get("fingerprint"):
        return None, "previous-fingerprint-mismatch"
    if (previous.get("risk") != "logic" or previous.get("blocking") or previous.get("claims_truncated")
            or comparison["partial"] or comparison["unavailable_paths"] or not comparison["claims"]
            or not report or any(row["status"] != "pass" for row in report["checks"]
                                 if row["id"] != "independent-review")):
        return None, "incomplete-evidence"

    # Only test bodies already covered by a claim can be scoped. Runtime contracts,
    # consumer changes, imports, fixtures and previously unseen paths need the full PR.
    links = {}
    for item in comparison["claims"]:
        state = comparison["witness_checks"].get(item.get("check"))
        if state in ("insufficient-budget", "replay-unavailable"):
            return None, "witness-" + state
        if state not in ("passed", "replayed"):
            return None, "missing-witness"
        if {link["role"] for link in item["dependencies"]} != set(ROLES):
            return None, "unknown-dependencies"
        for link in item["dependencies"]:
            if link["state"] == "unavailable":
                return None, "dependency-unavailable"
            if link["state"] == "changed" and link["role"] != "test":
                return None, "contract-or-consumer-changed"
            links.setdefault(link["path"], []).append(link)
    if any(path not in links for path in previous["reviewed_files"]):
        return None, "unknown-dependencies"
    altered = comparison["changed_paths"]
    if any(not test_file(path) or path not in links or any(link["role"] != "test" for link in links[path])
           for path in altered):
        return None, "scope-expanded"
    if current["untracked"]:
        return None, "scope-expanded"
    base_policy, policy_source = policy.load_policy(root, current["base"])
    if policy_source != "base" or base_policy != data:
        return None, "unverified-test-command"
    executed = comparison["executed_test_files"]
    unverified = comparison.get("unverified_test_files", {})
    for item in comparison["claims"]:
        for link in item["dependencies"]:
            if link["role"] != "test" or executed.get(item["check"]) == link["path"]:
                continue
            if unverified.get(item["check"]) == link["path"]:
                return None, "dependency-surface-changed" if link["path"] in altered else "unverified-test-execution"
            return None, "unverified-test-command"
    original = previous.get("test_executions")
    if not isinstance(original, dict):
        return None, "unverified-seed-test"
    for check_id in {item["check"] for item in comparison["claims"]}:
        actual = comparison.get("test_executions", {}).get(check_id)
        if not isinstance(actual, dict):
            return None, "unverified-test-execution"
        seed = original.get(check_id)
        if not isinstance(seed, dict):
            return None, "unverified-seed-test"
        blob = f"{commit}:{actual['path']}"
        size = policy.git(root, "cat-file", "-s", blob, required=False)
        if not size or int(size) > MAX_TEST_BYTES:
            return None, "unverified-seed-test"
        content = policy.git(root, "cat-file", "blob", blob, required=False)
        if content is None:
            return None, "unverified-seed-test"
        expected = {**actual, "fingerprint": previous["fingerprint"], "head": commit,
                    "source_sha256": hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()}
        if seed != expected:
            return None, "unverified-seed-test"
    for item in comparison["claims"]:
        sources = [link for link in item["dependencies"] if link["role"] == "source"]
        if len(sources) != 1:
            return None, "unverified-source-witness"
        target = {key: sources[0].get(key) for key in ("path", "symbol", "line")}
        if target not in original[item["check"]]["called_sources"]:
            return None, "unverified-source-witness"
        cwd = original[item["check"]]["cwd"]
        if any(not verified_consumer(root, link, target, cwd) for link in item["dependencies"] if link["role"] == "consumer"):
            return None, "unverified-consumer"
    status = policy.split_paths(policy.git(root, "diff", "--name-status", "-z", "--no-renames", commit, "--"))
    if any(value != "M" for value in status[::2]) or set(status[1::2]) != set(altered):
        return None, "scope-expanded"
    if any(entry.startswith(":") and entry.split()[0][1:] != entry.split()[1]
           for entry in policy.split_paths(policy.git(root, "diff", "--raw", "-z", "--no-renames", commit, "--"))[::2]):
        return None, "file-mode-changed"
    patch = policy.git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color",
                       "--unified=3", commit, "--")
    if len(patch) > MAX_CONTEXT_BYTES or b"Binary files " in patch:
        return None, "large-or-binary-delta"
    try:
        patch = patch.decode("utf-8")
    except UnicodeError:
        return None, "non-text-delta"
    edits = [row[1:] for row in patch.splitlines() if row.startswith(("+", "-")) and not row.startswith(("---", "+++"))]
    if any(DYNAMIC.search(row) or IMPORT_OR_FIXTURE.match(row) for row in edits):
        return None, "dependency-surface-changed"

    excerpts = []
    for path, dependencies in links.items():
        source = read_source(root, path, MAX_TEST_BYTES if path in altered else MAX_FILE_BYTES)
        if not source:
            return None, "witness-context-unavailable"
        if path in altered and not validated_test_edit(root, path, commit, source):
            return None, "dependency-surface-changed"
        lines = source.splitlines()
        for link in dependencies:
            section = excerpt(lines, link)
            if not section:
                return None, "witness-context-unavailable"
            if link["state"] == "unchanged" and section not in excerpts:
                excerpts.append(section)
    sections = json.dumps(excerpts, ensure_ascii=True)
    if len(sections) > MAX_CONTEXT_BYTES:
        return None, "large-witness-context"
    checks = json.dumps(comparison["witness_checks"])
    return (f"Fingerprint: {current['fingerprint']}\nChecks: {checks}\n"
            f"Previous independently reviewed commit: {commit}\nCurrent excerpts from its unchanged witnesses:\n"
            f"{sections}\nChanges since that commit:\n{patch or '(no changed lines)'}"), "validated-delta"
