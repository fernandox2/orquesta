import ast
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from orquesta_platform import native_path, popen_group, terminate_tree, which

POLICY_FILE = ".orquesta.json"
SCHEMA_URL = "https://raw.githubusercontent.com/fernandox2/orquesta/main/schema/orquesta.schema.json"
RISKS = ("mechanical", "logic", "critical")
DOC_EXTENSIONS = {".md", ".rst", ".adoc"}
CRITICAL_PATHS = ("**/migrations/**", "**/auth/**", "**/.github/workflows/**")
CACHE_SECONDS = 3600
FAILURE_TAIL = 2000
RESERVED_IDS = {"git-diff", "change", "check-coverage", "performance-coverage", "snapshot", "independent-review"}


class WorkflowError(Exception):
    pass


def git(root, *args, required=True):
    try:
        result = subprocess.run(
            ["git", "-C", os.fspath(root), *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise WorkflowError(f"Git could not run: {error}") from error
    if result.returncode:
        if not required:
            return None
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise WorkflowError(f"Git {args[0]} failed: {detail or result.returncode}")
    return result.stdout


def git_text(root, *args, required=True):
    result = git(root, *args, required=required)
    return os.fsdecode(result).rstrip("\r\n") if result is not None else None


def repo_root(cwd="."):
    return Path(native_path(git_text(cwd, "rev-parse", "--show-toplevel"))).resolve()


def base_commit(root, ref=None):
    if ref is not None:
        return git_text(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    for candidate in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main",
                      "refs/heads/main", "refs/heads/master", "@{upstream}"):
        upstream = git_text(root, "rev-parse", "--verify", candidate, required=False)
        if upstream:
            return git_text(root, "merge-base", "HEAD", upstream)
    return git_text(root, "rev-parse", "HEAD")


def git_path(root, directory):
    return Path(native_path(git_text(root, "rev-parse", "--path-format=absolute", directory))).resolve()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp = tempfile.mkstemp(prefix=".orquesta-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=True, allow_nan=False)
            stream.write("\n")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def strings(value):
    return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item for item in value)


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def matches(path, pattern):
    return fnmatch.fnmatchcase(path, pattern) or (
        pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:])
    )


def in_scope(path, patterns):
    return any(matches(path, pattern) for pattern in patterns)


POLICY_KEYS = ("$schema", "version", "isolation", "checks", "benchmarks", "critical_paths",
               "mechanical_paths", "performance_paths", "time_margin", "review_threshold")
REVIEW_THRESHOLD = {"files": 2, "lines": 30}
ENTRY_KEYS = ("id", "command", "paths", "cwd", "timeout", "minimum_risk")
CHECK_KEYS = (*ENTRY_KEYS, "fast_feedback")
BENCHMARK_KEYS = (*ENTRY_KEYS, "max_ratio")


def validate_policy(policy):
    if not isinstance(policy, dict) or type(policy.get("version")) is not int or policy["version"] != 1:
        raise WorkflowError(f"{POLICY_FILE} must declare version 1")
    if "$schema" in policy and not isinstance(policy["$schema"], str):
        raise WorkflowError("$schema must be a string")
    if "isolation" in policy and policy["isolation"] != "worktree":
        raise WorkflowError('isolation must be "worktree" when set')
    identifiers = set(RESERVED_IDS)
    for field in ("checks", "benchmarks"):
        entries = policy.get(field, [])
        if not isinstance(entries, list):
            raise WorkflowError(f"{field} must be a list")
        for entry in entries:
            name = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or name in identifiers:
                raise WorkflowError("Each check and benchmark needs a unique id")
            identifiers.add(name)
            if not strings(entry.get("command")) or not strings(entry.get("paths")):
                raise WorkflowError(f"{name} needs a command array and at least one path pattern")
            timeout = entry.get("timeout", 300)
            location = entry.get("cwd", ".")
            if type(timeout) is not int or timeout <= 0 or not isinstance(location, str):
                raise WorkflowError(f"{name} needs a positive timeout and a relative cwd")
            if Path(location).is_absolute() or ".." in Path(location).parts:
                raise WorkflowError(f"{name} must run inside the repository")
            if entry.get("minimum_risk", "mechanical") not in RISKS:
                raise WorkflowError(f"{name} has an invalid minimum risk")
            if "fast_feedback" in entry and (field != "checks" or entry["fast_feedback"] not in ("vitest", "pytest", "unittest")):
                raise WorkflowError(f"{name} fast_feedback must name a supported test runner (vitest, pytest or unittest)")
            if field == "benchmarks":
                ratio = entry.get("max_ratio")
                if not number(ratio) or ratio <= 0:
                    raise WorkflowError(f"{name} needs a positive max_ratio")
    for field in ("critical_paths", "mechanical_paths", "performance_paths"):
        if field in policy and policy[field] != [] and not strings(policy[field]):
            raise WorkflowError(f"{field} must contain path patterns")
    margin = policy.get("time_margin", 0.10)
    if not number(margin) or not 0 <= margin <= 1:
        raise WorkflowError("time_margin must be between 0 and 1")
    threshold = policy.get("review_threshold", {})
    if not isinstance(threshold, dict) or set(threshold) - set(REVIEW_THRESHOLD) or not all(
            type(value) is int and value >= 0 for value in threshold.values()):
        raise WorkflowError("review_threshold accepts files and lines as integers of 0 or more")
    return policy


def local_policy_path(root):
    return git_path(root, "--git-common-dir") / "orquesta" / "policy.json"


def parse_policy(data, label):
    try:
        return validate_policy(json.loads(data))
    except (ValueError, UnicodeError) as error:
        raise WorkflowError(f"Invalid {label}: {error}") from error


def load_policy(root, base=None, required=True, allow_local=True):
    tracked = git(root, "show", f"{base}:{POLICY_FILE}", required=False) if base else None
    if tracked is not None:
        return parse_policy(tracked, POLICY_FILE), "base"
    try:
        return parse_policy((root / POLICY_FILE).read_bytes(), POLICY_FILE), "working-tree"
    except FileNotFoundError:
        pass
    if allow_local:
        try:
            path = local_policy_path(root)
        except WorkflowError:
            path = None
        try:
            if path:
                return parse_policy(path.read_bytes(), str(path)), "local"
        except FileNotFoundError:
            pass
    if not required:
        return {"version": 1, "checks": []}, "none"
    raise WorkflowError(
        f"Create {POLICY_FILE} with orquesta prepare, or keep it out of the repository with "
        "orquesta prepare --local, and confirm the required checks"
    )


def read_policy(root, base=None, required=True, allow_local=True):
    return load_policy(root, base, required, allow_local)[0]


def read_marker(path):
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeError):
        return None


def marker_scripts(path):
    try:
        scripts = json.loads(read_marker(path) or "{}").get("scripts")
    except (ValueError, AttributeError, RecursionError):
        return {}
    return scripts if isinstance(scripts, dict) else {}


def detect_checks(root):
    checks = []
    for marker, name, command in (
        ("go.mod", "go", ["go", "test", "./..."]),
        ("Cargo.toml", "rust", ["cargo", "test"]),
        ("gradlew", "gradle", ["gradlew.bat" if os.name == "nt" else "./gradlew", "test"]),
        ("pom.xml", "maven", ["mvn", "test"]),
    ):
        if (root / marker).is_file():
            checks.append({"id": name, "paths": ["**"], "command": command})
    if (root / "test").is_dir() and list((root / "test").glob("test_*.py")):
        checks.append({
            "id": "python", "paths": ["**"],
            "command": ["python", "-m", "unittest", "discover", "-s", "test"],
        })
    elif (root / "pyproject.toml").is_file() and (root / "tests").is_dir():
        checks.append({"id": "python", "paths": ["**"], "command": ["python", "-m", "pytest"]})
    scripts = marker_scripts(root / "package.json")
    manager = next((name for lock, name in (
        ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"),
    ) if (root / lock).is_file()), "npm")
    for name in ("test", "lint", "typecheck", "build"):
        script = scripts.get(name)
        if isinstance(script, str) and "no test specified" not in script:
            checks.append({"id": name, "paths": ["**"], "command": [manager, "run", name]})

    def add(name, *command):
        checks.append({"id": name, "paths": ["**"], "command": list(command)})

    if any(path.is_file() for pattern in ("*.sln", "*.csproj", "*.fsproj") for path in root.glob(pattern)):
        add("dotnet", "dotnet", "test")
    if (root / "deno.json").is_file() or (root / "deno.jsonc").is_file():
        add("deno", "deno", "test")
    if (root / "Gemfile").is_file():
        if (root / "spec").is_dir():
            add("rspec", "bundle", "exec", "rspec")
        elif (root / "Rakefile").is_file():
            add("ruby", "bundle", "exec", "rake", "test")
    if "test" in marker_scripts(root / "composer.json"):
        add("composer", "composer", "test")
    elif (root / "phpunit.xml").is_file() or (root / "phpunit.xml.dist").is_file():
        add("phpunit", "vendor/bin/phpunit")
    if not checks:
        makefile = next((root / name for name in ("GNUmakefile", "makefile", "Makefile")
                         if (root / name).is_file()), None)
        if makefile and re.search(r"(?m)^(?:[^\s#:=][^#:=\n]*[ \t])?test(?:[ \t][^#:=\n]*)?::?(?![:=])",
                                  read_marker(makefile) or ""):
            add("make", "make", "test")
    return checks


def prepare(root, local=False):
    path = local_policy_path(root) if local else root / POLICY_FILE

    def existing():
        if local:
            raise WorkflowError(f"{path} already exists. Edit it, or delete it to start over")
        read_policy(root, allow_local=False)
        return path, False

    if path.exists():
        return existing()
    policy = validate_policy({
        "$schema": SCHEMA_URL,
        "version": 1,
        "checks": detect_checks(root),
        "critical_paths": list(CRITICAL_PATHS),
        "mechanical_paths": [],
        "performance_paths": [],
        "benchmarks": [],
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as stream:
            json.dump(policy, stream, indent=2)
            stream.write("\n")
    except FileExistsError:
        return existing()
    return path, True


def split_paths(raw):
    return [os.fsdecode(path) for path in raw.split(b"\0") if path]


def entries(root, base):
    changed = git(root, "diff", "--name-only", "-z", "--no-renames", "--ignore-submodules=none", base, "--")
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted(set(split_paths(changed)) | set(split_paths(untracked))), split_paths(untracked)


def index_modes(root):
    result = {}
    for entry in split_paths(git(root, "ls-files", "--stage", "-z")):
        header, path = entry.split("\t", 1)
        mode, _, stage = header.split(" ")
        if stage != "0":
            raise WorkflowError("Resolve Git conflicts before verifying the change")
        result[path] = mode
    return result


def file_entry(root, path, mode, filemode):
    file = root / path
    if file.is_symlink():
        return "120000", hashlib.sha256(os.fsencode(os.readlink(file))).hexdigest()
    if not file.exists():
        return "deleted", ""
    if mode == "160000" and file.is_dir():
        if not (file / ".git").exists():
            raise WorkflowError(f"Initialize submodule {path} before verifying its changes")
        head = git_text(file, "rev-parse", "HEAD")
        dirty = git(file, "status", "--short", "--untracked-files=normal", "-z")
        if dirty:
            raise WorkflowError(f"Commit or discard the pending changes in submodule {path} before verifying")
        return mode, head
    if file.is_dir():
        return "deleted", ""
    if not file.is_file():
        raise WorkflowError(f"Unsupported file type in change: {path}")
    if mode == "120000":
        # Git for Windows can materialize a tracked symlink as a file.
        return mode, hashlib.sha256(file.read_bytes()).hexdigest()
    executable = bool(file.stat().st_mode & stat.S_IXUSR) if filemode else mode == "100755"
    return ("100755" if executable else "100644"), None


def hash_files(root, paths):
    digests = {}
    batch = []
    size = 0
    for path in paths:
        length = len(os.fsencode(path)) + 8
        if batch and size + length > 12000:
            digests.update(zip(batch, git_text(root, "hash-object", "--", *batch).splitlines()))
            batch = []
            size = 0
        batch.append(path)
        size += length
    if batch:
        digests.update(zip(batch, git_text(root, "hash-object", "--", *batch).splitlines()))
    return digests


def snapshot(root, base, policy):
    paths, untracked = entries(root, base)
    modes = index_modes(root) if paths else {}
    filemode = git_text(root, "config", "--bool", "core.filemode", required=False) != "false"
    entries_ = [(path, *file_entry(root, path, modes.get(path), filemode)) for path in paths]
    hashes = hash_files(root, (path for path, _, digest in entries_ if digest is None))
    contents = [(path, mode, hashes[path] if digest is None else digest) for path, mode, digest in entries_]
    fingerprint = hashlib.sha256(json.dumps([base, policy, contents], sort_keys=True).encode()).hexdigest()
    return {"base": base, "fingerprint": fingerprint, "paths": paths, "untracked": untracked}


def new_file_lines(file):
    if file.is_symlink():
        return 1
    if not file.is_file():
        return None
    data = file.read_bytes()
    if b"\0" in data[:8000]:
        return None
    return data.count(b"\n") + bool(data and not data.endswith(b"\n"))


def change_summary(root, current):
    rows = {}
    options = ("-z", "--no-renames", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
               current["base"], "--")
    raw = split_paths(git(root, "diff", "--raw", *options))
    submodules = {path for header, path in zip(raw[::2], raw[1::2]) if "160000" in header[1:].split()[:2]}
    for entry in split_paths(git(root, "diff", "--numstat", *options)):
        added, removed, path = entry.split("\t", 2)
        # A submodule shows as one changed line whatever it brings in, so it counts like a binary file.
        opaque = added == "-" or path in submodules
        rows[path] = (None, None) if opaque else (int(added), int(removed))
    for path in current["untracked"]:
        added, removed = rows.get(path, (0, 0))
        lines = new_file_lines(root / path)
        rows[path] = (None, None) if added is None or lines is None else (added + lines, removed)
    files = [{"path": path, "insertions": added, "deletions": removed}
             for path, (added, removed) in sorted(rows.items())]
    return {"files": files, "insertions": sum(row["insertions"] or 0 for row in files),
            "deletions": sum(row["deletions"] or 0 for row in files)}


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def change_lines(changes, limit=20, width=20):
    files = changes["files"]
    lines = []
    for row in files[:limit]:
        added, removed = row["insertions"], row["deletions"]
        if added is None:
            lines.append(f" {row['path']} | Bin")
            continue
        scale = min(1, width / max(added + removed, 1))
        bar = "+" * math.ceil(added * scale) + "-" * math.ceil(removed * scale)
        lines.append(f" {row['path']} | {added + removed} {bar}".rstrip())
    if len(files) > limit:
        lines.append(f" {plural(len(files) - limit, 'more file')}")
    lines.append(f" {plural(len(files), 'file')} changed, {plural(changes['insertions'], 'insertion')}(+), "
                 f"{plural(changes['deletions'], 'deletion')}(-)")
    return lines


def small_change(changes, policy):
    limits = {**REVIEW_THRESHOLD, **policy.get("review_threshold", {})}
    files = changes["files"]
    lines = changes["insertions"] + changes["deletions"]
    if (not files or len(files) > limits["files"] or lines > limits["lines"]
            or any(row["insertions"] is None for row in files)):
        return None
    return f"small change: {plural(len(files), 'file')}, {plural(lines, 'line')}"


def verification_state_matches(root, data, current, head):
    effective = read_policy(root, current["base"])
    return (effective == data and snapshot(root, current["base"], effective) == current
            and git_text(root, "rev-parse", "HEAD") == head)


def risk_for(paths, policy, minimum="mechanical"):
    risk = RISKS.index(minimum)
    for path in paths:
        if path == POLICY_FILE or in_scope(path, (*CRITICAL_PATHS, *policy.get("critical_paths", []),
                                                  *policy.get("performance_paths", []))):
            return "critical"
        if Path(path).suffix.lower() not in DOC_EXTENSIONS and not in_scope(path, policy.get("mechanical_paths", [])):
            risk = max(risk, RISKS.index("logic"))
    return RISKS[risk]


def selected(entries_, paths, risk):
    return [
        entry for entry in entries_ if any(in_scope(path, entry["paths"]) for path in paths)
        and RISKS.index(risk) >= RISKS.index(entry.get("minimum_risk", "mechanical"))
    ]


def _isolated_check(command, cwd, environment, timeout):
    """Terminate the check's process group on timeout or interruption.

    POSIX retains the group after its leader exits. On Windows taskkill /T
    follows live parent links and can only reach workers still in that tree.
    """
    with popen_group(command, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace") as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except BaseException:
            terminate_tree(process, grace_seconds=0)
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def run_check(root, entry, deadline=None, include_stderr=False, environment=None):
    cwd = (root / entry.get("cwd", ".")).resolve()
    start = time.monotonic()
    if cwd != root and root not in cwd.parents:
        return None, "working directory is outside the repository", 0
    program, *args = entry["command"]
    if Path(program).parent != Path(".") or program.startswith(("./", ".\\")):
        executable = str(cwd / program)
    elif environment is not None:
        executable = shutil.which(program, path=environment["PATH"])
    else:
        executable = which(program)
        if not executable and program in ("python", "python3"):
            executable = sys.executable
    if not executable:
        return None, f"{program} is missing", 0
    timeout = entry.get("timeout", 300)
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            return None, "task budget exhausted", 0
    try:
        command = [executable, *args]
        if environment is None:
            result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=timeout, encoding="utf-8", errors="replace")
        else:
            result = _isolated_check(command, cwd, environment, timeout)
        output = (result.stdout + "\n" + result.stderr) if include_stderr or result.returncode else result.stdout
        if result.returncode < 0:
            message = f"Process terminated by signal {-result.returncode}"
            output = f"{output.rstrip()}\n{message}" if output.strip() else message
        return result.returncode, output, round(time.monotonic() - start, 3)
    except subprocess.TimeoutExpired:
        return None, "check timed out", round(time.monotonic() - start, 3)
    except OSError as error:
        return None, str(error), round(time.monotonic() - start, 3)


def explicit_test_file(entry):
    """A single named file, with no discovery, filters, custom loaders, or wrappers."""
    program, *args = entry["command"]
    if program in ("python", "python3", sys.executable):
        if args[:1] == ["-B"]:
            args = args[1:]
        if len(args) != 3 or args[:2] != ["-m", "unittest"] or not args[-1].endswith(".py"):
            return None
        module = Path(args[-1]).with_suffix("")
        if module.name == "__init__" or not all(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", part) for part in module.parts):
            return None
    elif program == "node":
        if len(args) != 2 or args[0] != "--test" or not args[-1].endswith((".ts", ".mts", ".cts", ".tsx")):
            return None
    else:
        return None
    target = Path(args[-1])
    if target.is_absolute() or ".." in target.parts or args[-1].startswith("-") or re.search(r"[?*\[\]{}]", args[-1]):
        return None
    return (Path(entry.get("cwd", ".")) / target).as_posix()


NODE_TEST_DECLARATION = re.compile(
    r"""test\((?:"([^"\\\r\n]+)"|'([^'\\\r\n]+)'),[ \t]*\(\)[ \t]*=>[ \t]*\{"""
)


def node_test_name(root, path):
    if not path or Path(path).suffix not in (".ts", ".mts", ".cts", ".tsx"):
        return None
    try:
        source = root / path
        if source.resolve() != source or not source.is_file():
            return None
        with source.open("rb") as stream:
            content = stream.read(65537)
        if len(content) > 65536:
            return None
        lines = content.decode("utf-8").splitlines()
    except (OSError, UnicodeError, RuntimeError):
        return None
    names = []
    for line in lines:
        match = NODE_TEST_DECLARATION.fullmatch(line.strip())
        if match:
            names.append(match[1] or match[2])
    if len(names) != 1:
        return None
    name = names[0]
    # Node also reports an unmatched/empty file as a successful subtest bearing its path.
    if (not name.isprintable() or len(name) > 256 or name.strip() != name or "#" in name
            or name.replace("\\", "/").rsplit("/", 1)[-1].casefold() == Path(path).name.casefold()):
        return None
    return name


def native_executable(executable):
    if not executable or not os.path.isabs(executable):
        return False
    try:
        with open(executable, "rb") as stream:
            header = stream.read(4)
    except OSError:
        return False
    return (header == b"\x7fELF" or header[:2] == b"MZ" or
            header.hex() in ("feedface", "cefaedfe", "feedfacf", "cffaedfe",
                             "cafebabe", "bebafeca", "cafebabf", "bfbafeca"))


def plain_node_runner():
    if any(value and (name in ("NODE_OPTIONS", "NODE_PATH") or name.startswith("NODE_TEST_"))
           for name, value in os.environ.items()):
        return False
    executable = which("node")
    if not native_executable(executable):
        return False
    try:
        run = subprocess.run([executable, "-p", "JSON.stringify([process.release.name,process.execPath])"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=2, check=True)
        runtime, actual = json.loads(run.stdout)
        return runtime == "node" and os.path.samefile(executable, actual)
    except (OSError, TypeError, ValueError, subprocess.SubprocessError):
        return False


def passed_single_test(path, output, expected_name=None, python_method_observed=False):
    if not path:
        return False
    if path.endswith(".py"):
        return bool(expected_name and python_method_observed and re.search(r"(?m)^Ran 1 test in ", output)
                    and re.search(r"(?m)^OK\s*\Z", output))
    if not expected_name or expected_name.replace("\\", "/").rsplit("/", 1)[-1].casefold() == Path(path).name.casefold():
        return False
    lines = output.splitlines()
    counts = re.findall(r"(?m)^(?:#|ℹ) (tests|suites|pass|fail|cancelled|skipped|todo) (\d+)[ \t]*$", output)
    expected = {"tests": "1", "suites": "0", "pass": "1", "fail": "0", "cancelled": "0", "skipped": "0", "todo": "0"}
    if len(counts) != len(expected) or dict(counts) != expected:
        return False
    if "TAP version 13" in lines:
        outcomes = [line for line in lines if re.match(r"^(?:ok|not ok) \d+", line)]
        named = (outcomes == [f"ok 1 - {expected_name}"]
                 and [line for line in lines if line.startswith("# Subtest: ")] == [f"# Subtest: {expected_name}"]
                 and [line for line in lines if line.startswith("1..")] == ["1..1"])
    else:
        outcomes = [line for line in lines if line.startswith(("✔ ", "✖ "))]
        named = (len(outcomes) == 1 and re.fullmatch(
            r"✔ " + re.escape(expected_name) + r" \(\d+(?:\.\d+)?ms\)", outcomes[0]) is not None)
    return named and plain_node_runner()


def python_test_method(root, entry, target):
    source = root / target
    cwd = (root / entry.get("cwd", ".")).resolve()
    if source.resolve() != source or cwd != root and root not in cwd.parents or cwd not in source.parents:
        return None
    relative = source.relative_to(cwd).with_suffix("")
    # Unittest imports a dotted module for its file argument. Namespace packages and
    # a sibling package of the same name can resolve to a different implementation.
    if (not all(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", part) for part in relative.parts)
            or source.with_suffix("").is_dir()):
        return None
    for parent in source.parents:
        if parent == cwd:
            break
        init = parent / "__init__.py"
        if not init.is_file() or init.is_symlink():
            return None
    try:
        with source.open("rb") as stream:
            contents = stream.read(65537)
        if len(contents) > 65536:
            return None
        tree = ast.parse(contents)
    except (OSError, SyntaxError, ValueError, RecursionError):
        return None
    tests = [(cls.name, method.name, method.lineno) for cls in tree.body if isinstance(cls, ast.ClassDef)
             for method in cls.body if isinstance(method, ast.FunctionDef) and method.name.startswith("test")]
    if len(tests) != 1:
        return None
    cls, method, line = tests[0]
    return ".".join(relative.parts), cls, method, line


# Use CPython's normal -m entry point, with the original arguments, cwd and import path.
# This is an optional second execution after the original command passes. Its result
# can certify a witness but can never pass, fail or replace the required check.
PYTHON_TEST_OBSERVER = r"""
def _orquesta_test():
    import json, os, runpy, sys
    root, executable, expected, module, cls, method, line, proof = SETTINGS
    cwd = os.getcwd()
    sys.path[0] = cwd
    sys.argv[0] = "-m"
    def same(path, other):
        try:
            return path and os.path.samefile(path, other)
        except (OSError, TypeError, ValueError):
            return False
    expected_code = None
    try:
        with open(expected, "rb") as source:
            compiled = compile(source.read(65537), expected, "exec", dont_inherit=True)
        for klass in compiled.co_consts:
            if getattr(klass, "co_name", None) == cls:
                for func in klass.co_consts:
                    if getattr(func, "co_name", None) == method and func.co_firstlineno == line:
                        expected_code = func
    except (OSError, SyntaxError, ValueError, RecursionError):
        pass
    active = None
    calls = {}
    def record_call(frame):
        code = frame.f_code
        path = os.path.realpath(code.co_filename)
        if not path.startswith(root + os.sep) or not path.endswith(".py") or len(calls) >= 16:
            return
        key = (os.path.relpath(path, root).replace(os.sep, "/"), code.co_name, code.co_firstlineno)
        if key in calls:
            return
        calls[key] = False
        # Only an actual top-level function defined in this module's checked-out source.
        module_file = getattr(frame.f_globals.get("__spec__"), "origin", None)
        if (not same(path, module_file) or not same(path, frame.f_globals.get("__file__"))
                or getattr(frame.f_globals.get(code.co_name), "__code__", None) is not code):
            return
        try:
            with open(path, "rb") as stream:
                source = stream.read(262145)
            if len(source) <= 262144:
                compiled = compile(source, code.co_filename, "exec", dont_inherit=True)
                calls[key] = any(item == code for item in compiled.co_consts)
        except (OSError, SyntaxError, ValueError, RecursionError):
            pass
    def observe(frame, event, result):
        nonlocal active
        if event == "return" and frame is active:
            sys.setprofile(None)
            try:
                with open(proof, "xb") as stream:
                    stream.write(json.dumps([k for k, verified in calls.items() if verified]).encode("ascii"))
            except OSError:
                pass
            return
        if active is not None and event == "call" and frame.f_back is active:
            record_call(frame)
        code = frame.f_code
        if event != "call" or code.co_name != method or code.co_firstlineno != line:
            return
        classes = type(frame.f_locals.get("self"))
        spec = frame.f_globals.get("__spec__")
        unittest = sys.modules.get("unittest")
        if (frame.f_globals.get("__name__") == module and classes.__module__ == module and classes.__qualname__ == cls
                and getattr(classes.__dict__.get(method), "__code__", None) is code and code == expected_code
                and same(code.co_filename, expected) and same(getattr(spec, "origin", None), expected)
                and same(frame.f_globals.get("__file__"), expected)
                and same(getattr(unittest, "__file__", None), os.path.join(os.path.dirname(os.__file__), "unittest", "__init__.py"))):
            active = frame
    if sys.implementation.name == "cpython" and sys.getprofile() is None and same(sys.executable, executable):
        sys.setprofile(observe)
    runpy._run_module_as_main("unittest")
_orquesta_test()
"""


def test_replay_timeout(entry):
    path = explicit_test_file(entry)
    runs = 2 if path and path.endswith(".py") else 1
    return runs * entry.get("timeout", 300)


def run_test_check(root, entry, deadline=None, observation_status=None):
    target = explicit_test_file(entry)
    # The project gate always runs verbatim, including on cache replay. An optional
    # observation has no authority over its exit status, diagnostics or cache.
    code, detail, seconds = run_check(root, entry, deadline, include_stderr=bool(target))
    if code != 0 or not target:
        return code, detail, seconds, None, None, []
    if not target.endswith(".py"):
        name = node_test_name(root, target)
        if passed_single_test(target, detail, name):
            return code, detail, seconds, target, name, []
        return code, detail, seconds, None, None, []
    program, *args = entry["command"]
    executable = (which(program) or sys.executable) if program in ("python", "python3") else program
    unsafe_env = any(os.environ.get(name) for name in
                     ("PYTHONPATH", "PYTHONHOME", "PYTHONSAFEPATH", "PYTHONINSPECT", "PYTHONSTARTUP"))
    method = python_test_method(root, entry, target) if not unsafe_env and native_executable(executable) else None
    if method:
        name = ".".join(method[:3])
        if re.search(r"(?m)^Ran 1 test in ", detail) and re.search(r"(?m)^OK\s*\Z", detail):
            try:
                with tempfile.TemporaryDirectory(prefix="orquesta-test-observation-") as folder:
                    observer = Path(folder) / "observe.py"
                    proof = Path(folder) / "returned"
                    settings = (str(root), executable, str(root / target), *method, str(proof))
                    observer.write_text("SETTINGS = " + ascii(settings) + "\n" + PYTHON_TEST_OBSERVER, encoding="utf-8")
                    command = [executable, *args[:args.index("-m")], str(observer), args[-1]]
                    if deadline is not None and deadline - time.monotonic() < entry.get("timeout", 300):
                        if observation_status is not None:
                            observation_status["test_observation"] = "insufficient-budget"
                        return code, detail, seconds, None, None, []
                    status, observed, extra = run_check(root, {**entry, "command": command}, deadline, include_stderr=True)
                    seconds = round(seconds + extra, 3)
                    if status != 0 and observation_status is not None:
                        if status is None:
                            reason = "timed-out" if observed == "check timed out" else "unavailable"
                            failure = {"status": reason}
                        elif status < 0:
                            failure = {"status": "signaled", "signal": -status}
                        else:
                            failure = {"status": "failed", "exit_code": status}
                        observation_status["observer_failure"] = failure
                    if status == 0 and proof.is_file() and proof.stat().st_size <= 16384:
                        calls = json.loads(proof.read_text("ascii"))
                        if isinstance(calls, list) and passed_single_test(target, observed, name, True):
                            return code, detail, seconds, target, name, calls
            except (OSError, UnicodeError, ValueError):
                pass
    return code, detail, seconds, None, None, []


def metric(root, entry, deadline, environment=None):
    options = {"environment": environment} if environment is not None else {}
    code, output, _ = run_check(root, entry, deadline, **options)
    if code == 0:
        try:
            value = float(output.strip())
            if number(value) and value > 0:
                return value
        except ValueError:
            pass
    raise WorkflowError(f"{entry['id']} must succeed and print one positive number")


def run_benchmarks(root, base, entries_, deadline, cache_file):
    if not entries_:
        return []
    with tempfile.TemporaryDirectory(prefix="orquesta-benchmark-") as temp:
        before = Path(temp).resolve() / "base"
        git(root, "worktree", "add", "--quiet", "--detach", str(before), base)
        try:
            results = []
            for entry in entries_:
                start = time.monotonic()
                try:
                    baseline, current = metric(before, entry, deadline), metric(root, entry, deadline)
                    ratio = current / baseline
                    result = {"before": baseline, "after": current, "ratio": ratio,
                              "max_ratio": entry["max_ratio"], "status": "pass" if ratio <= entry["max_ratio"] else "fail"}
                except WorkflowError as error:
                    result = {"status": "pending", "detail": str(error)}
                if result["status"] != "pass":
                    invalidate_generation(cache_file, "benchmark:" + entry["id"])
                results.append({"id": entry["id"], "seconds": round(time.monotonic() - start, 3), **result})
            return results
        finally:
            # Only this temporary worktree is owned by the verification process.
            git(root, "worktree", "remove", "--force", str(before))


def checks_cache_file(root):
    try:
        return git_path(root, "--git-dir") / "orquesta" / "checks.json"
    except WorkflowError:
        return None


def load_checks_cache(path):
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    stored = data.get("checks") if isinstance(data, dict) else None
    if not isinstance(stored, dict):
        return {}
    return {name: item for name, item in stored.items() if isinstance(item, dict)
            and isinstance(item.get("fingerprint"), str) and number(item.get("passed_at"))}


def generation_file(cache_file, name):
    key = hashlib.sha256(name.encode()).hexdigest()
    return cache_file.parent / "check-generations" / key


def invalidate_generation(cache_file, name):
    write_json(generation_file(cache_file, name), os.urandom(16).hex())


def review_generation_key(task, fingerprint):
    return f"review:{task}:{fingerprint}"


def extra_gate_keys(benchmarks, review_task, fingerprint):
    keys = {"git-diff": "gate:git-diff"}
    keys.update((entry["id"], "benchmark:" + entry["id"]) for entry in benchmarks)
    if review_task:
        keys["independent-review"] = review_generation_key(review_task, fingerprint)
    return keys


def check_generation(cache_file, name):
    try:
        token = json.loads(generation_file(cache_file, name).read_bytes())
    except FileNotFoundError:
        return None  # Matches entries created before generations were introduced.
    except (OSError, ValueError) as exc:
        raise WorkflowError(f"Cannot read cache generation for {name}: {exc}") from exc
    if not isinstance(token, str):
        raise WorkflowError(f"Invalid cache generation for {name}")
    return token


def invalidated_checks(root, generations):
    if not isinstance(generations, dict):
        raise WorkflowError("Missing required check verification state")
    if not generations:
        return []
    path = checks_cache_file(root)
    if path is None:
        raise WorkflowError("Cannot identify the verification state in this worktree")
    return [name for name, generation in generations.items() if check_generation(path, name) != generation]


def cached_pass(item, fingerprint, now, generation):
    return (bool(item) and item.get("original_command") is True
            and item["fingerprint"] == fingerprint and item.get("generation") == generation
            and 0 <= now - item["passed_at"] < CACHE_SECONDS)


def save_checks_cache(path, stored):
    now = time.time()
    fresh = {name: item for name, item in stored.items() if 0 <= now - item["passed_at"] < CACHE_SECONDS}
    try:
        write_json(path, {"version": 1, "checks": fresh})
    except OSError:
        pass


def invalidate_cached_check(root, name, fingerprint, cache=True):
    path = checks_cache_file(root)
    if path:
        # A concurrent verifier may still have the old cache in memory when it publishes another pass.
        invalidate_generation(path, name)
        if not cache:
            return
        stored = load_checks_cache(path)
        if stored.get(name, {}).get("fingerprint") == fingerprint:
            del stored[name]
            save_checks_cache(path, stored)


def check_change(root, current, policy, risk, review=None, deadline=None, require_review=True,
                 cache=False, failures=None, force_checks=False, review_task=None, observe_tests=False,
                 had_findings=False, open_findings=False):
    verified_head = git_text(root, "rev-parse", "HEAD")
    paths = current["paths"]
    planned = selected(policy.get("checks", []), paths, risk)
    benchmarks = selected(policy.get("benchmarks", []), paths, risk)
    cache_file = checks_cache_file(root)
    if cache_file is None:
        raise WorkflowError("Cannot identify the verification state in this worktree")
    extra = extra_gate_keys(benchmarks, review_task if risk != "mechanical" else None, current["fingerprint"])
    generations = {key: check_generation(cache_file, key) for key in extra.values()}
    small = (small_change(change_summary(root, current), policy)
             if risk == "logic" and not (had_findings or open_findings) else None)
    git_check = git(root, "diff", "--check", current["base"], "--", required=False) is not None
    if not git_check:
        invalidate_generation(cache_file, extra["git-diff"])
    results = [{"id": "git-diff", "status": "pass" if git_check else "fail", "seconds": 0}]
    if not paths:
        results.append({"id": "change", "status": "pending", "detail": "no changes against the base"})
    uncovered = [path for path in paths if Path(path).suffix.lower() not in DOC_EXTENSIONS
                 and not any(in_scope(path, entry["paths"]) for entry in planned)]
    if uncovered:
        results.append({"id": "check-coverage", "status": "pending", "paths": uncovered})
    unmeasured = [p for p in paths if in_scope(p, policy.get("performance_paths", []))
                  and not any(in_scope(p, entry["paths"]) for entry in benchmarks)]
    if unmeasured:
        results.append({"id": "performance-coverage", "status": "pending", "paths": unmeasured})
    # Generations identify subsequent failures even when the caller requires freshly run checks.
    stored = load_checks_cache(cache_file) if cache and planned else {}
    passed = {}
    for entry in planned:
        generation = check_generation(cache_file, entry["id"]) if cache_file else None
        generations[entry["id"]] = generation
        if not force_checks and cached_pass(stored.get(entry["id"]), current["fingerprint"], time.time(), generation):
            results.append({"id": entry["id"], "exit_code": 0, "seconds": 0, "status": "pass", "cached": True})
            continue
        test_file = name = None
        observation_status = {}
        if observe_tests:
            code, output, seconds, test_file, name, calls = run_test_check(root, entry, deadline, observation_status)
        else:
            code, output, seconds = run_check(root, entry, deadline)
        result = {"id": entry["id"], "exit_code": code, "seconds": seconds, **observation_status,
                  "status": "pending" if code is None else ("pass" if code == 0 else "fail")}
        if test_file:
            result.update(executed_test_file=test_file, executed_test_name=name, observed_calls=calls)
        if cache_file and code != 0:
            invalidate_cached_check(root, entry["id"], current["fingerprint"], cache=cache)
        if code is None:
            result["detail"] = output
        if code != 0 and output.strip():
            print(f"[{entry['id']}] {output.rstrip()}", file=sys.stderr)
        if result["status"] == "fail" and failures is not None:
            failures[entry["id"]] = output.rstrip()[-FAILURE_TAIL:]
        if (cache and cache_file and code == 0
                and snapshot(root, current["base"], policy)["fingerprint"] == current["fingerprint"]):
            passed[entry["id"]] = {"fingerprint": current["fingerprint"], "passed_at": time.time(),
                                   "generation": generation, "original_command": True}
        results.append(result)
    results.extend(run_benchmarks(root, current["base"], benchmarks, deadline, cache_file))
    if not verification_state_matches(root, policy, current, verified_head):
        results.append({"id": "snapshot", "status": "pending", "detail": "change was modified during verification"})
    elif passed:
        save_checks_cache(cache_file, {**stored, **passed})
    for item in results:
        key = extra.get(item["id"], item["id"])
        if key in generations and item["status"] == "pass" and check_generation(cache_file, key) != generations[key]:
            item.update(status="pending", detail="a newer failure invalidated the check during verification")
    report = {"version": 1, "risk": risk, "head": verified_head, "check_generations": generations,
              **current, "checks": results}
    if "independent-review" in extra:
        report["review_task"] = review_task
        if check_generation(cache_file, extra["independent-review"]) != generations[extra["independent-review"]]:
            report["checks"].append({"id": "snapshot", "status": "pending", "detail": "a newer review invalidated verification"})
    report = apply_review(report, review, require_review, small)
    if open_findings:
        for item in report["checks"]:
            if item["id"] == "independent-review" and item["status"] == "pending":
                item["detail"] = ("Independent review required: an earlier review in this worktree "
                                  "found blocking issues")
    return report


def apply_review(report, review, require_review=True, small=None):
    risk = report["risk"]
    report = {key: value for key, value in report.items() if key != "review"}
    results = [result for result in report["checks"] if result["id"] != "independent-review"]
    if risk != "mechanical" and require_review:
        valid = (isinstance(review, dict) and review.get("version") == 1
                 and review.get("fingerprint") == report["fingerprint"]
                 and review.get("base") == report["base"] and review.get("risk") == risk
                 and review.get("provider") in ("claude", "codex") and review.get("session")
                 and isinstance(review.get("blocking"), list))
        task = report.get("review_task")
        if valid and task and not review["blocking"]:
            generation = report["check_generations"][review_generation_key(task, report["fingerprint"])]
            if generation is not None:
                valid = review.get("task") == task and review.get("review_generation") == generation
        status = "pending" if not valid else ("fail" if review["blocking"] else "pass")
        blocked_before = task and report["check_generations"].get(
            review_generation_key(task, report["fingerprint"])) is not None
        if small and not valid and not blocked_before:
            report["review"] = {"required": False, "reason": small}
        else:
            results.append({"id": "independent-review", "status": status,
                            "reviewer": review.get("model") if valid else None,
                            "findings": len(review["blocking"]) if valid else None})
    state = "pass" if all(result["status"] == "pass" for result in results) else (
        "fail" if any(result["status"] == "fail" for result in results) else "pending"
    )
    return {**report, "status": state, "checks": results}
