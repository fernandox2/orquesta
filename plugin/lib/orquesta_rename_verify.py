"""Run project checks on the proposed rename in a private, disposable checkout."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile

import orquesta_feedback as feedback
import orquesta_policy as policy


class CheckFailure(policy.WorkflowError):
    def __init__(self, detail, checks):
        super().__init__(detail)
        self.checks = checks


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _visible(root):
    entries = policy.split_paths(policy.git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z"))
    venv = root / ".venv"
    if (venv / "pyvenv.cfg").is_file() and not policy.git(root, "ls-files", "--cached", "--", ".venv"):
        # On Git, a directory-only ignore rule does not match a symlink to a venv.
        # This dependency is reconstructed and fingerprinted separately.
        entries = [name for name in entries if name != ".venv" and not name.startswith(".venv/")]
    return sorted(set(entries))


def _version(root, name):
    path = root / name
    if path.resolve() != path:
        raise policy.WorkflowError(f"Rename checks cannot reproduce a linked project input: {name}")
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise policy.WorkflowError(f"Rename checks require a regular project file: {name}")
    return stat.S_IMODE(mode), _digest(path)


def _matches_json_blob(path, blob):
    if blob is None or not path.is_file() or path.is_symlink():
        return False
    # A Git text checkout can use CRLF even when the committed JSON uses LF.
    return path.read_bytes().replace(b"\r\n", b"\n") == blob.replace(b"\r\n", b"\n")


def _commands(root, paths):
    name = policy.POLICY_FILE
    base = policy.base_commit(root)
    committed = policy.git(root, "show", f"{base}:{name}", required=False)
    working = root / name
    local = policy.local_policy_path(root)
    if committed is not None or working.exists():
        if not _matches_json_blob(working, committed):
            raise policy.WorkflowError(f"The working check policy {name} must match the trusted Git base to verify a rename.")
        data, source = policy.parse_policy(committed, name), "base"
    elif local.exists():
        data, source = policy.parse_policy(local.read_bytes(), str(local)), "local"
    else:
        data, source = {"checks": policy.detect_checks(root)}, "detected"
    risk = policy.risk_for(paths, data, "logic")
    commands = policy.selected(data.get("checks", []), paths, risk)
    benchmarks = policy.selected(data.get("benchmarks", []), paths, risk)
    if source == "local":
        # Local checks can extend the public suite. A narrow or unrelated
        # local rule must not suppress a detected test on the renamed files.
        detected = policy.selected(policy.detect_checks(root), paths, risk)
        for check in detected:
            coverage = {p for p in paths if policy.in_scope(p, check["paths"])}
            if any(entry["command"] == check["command"] and entry.get("cwd", ".") == check.get("cwd", ".")
                   and all(policy.in_scope(p, entry["paths"]) for p in coverage) for entry in commands):
                continue
            check = dict(check)
            if any(entry["id"] == check["id"] for entry in commands + benchmarks):
                check["id"] = "detected:" + check["id"]
            commands.append(check)
            source = "local+detected"
    uncovered = sorted(path for path in paths if not any(policy.in_scope(path, entry["paths"]) for entry in commands))
    if uncovered:
        raise policy.WorkflowError("No project check covers " + ", ".join(uncovered) + ". Configure the checks with orquesta prepare.")
    unmeasured = sorted(p for p in paths if policy.in_scope(p, data.get("performance_paths", []))
                        and not any(policy.in_scope(p, entry["paths"]) for entry in benchmarks))
    if unmeasured:
        raise policy.WorkflowError("No project benchmark covers the performance-sensitive rename in " + ", ".join(unmeasured))
    for entry in commands + benchmarks:
        if Path(entry["command"][0]).stem not in ("npm", "yarn", "pnpm", "bun"):
            continue
        directory = (root / entry.get("cwd", ".")).resolve()
        if directory != root and root not in directory.parents:
            raise policy.WorkflowError("The package check directory is outside the project.")
        manifest = directory / "package.json"
        while root in directory.parents and not manifest.is_file():
            directory = directory.parent
            manifest = directory / "package.json"
        approved = policy.git(root, "show", f"{base}:{manifest.relative_to(root).as_posix()}", required=False)
        if not _matches_json_blob(manifest, approved):
            raise policy.WorkflowError("The package scripts for isolated checks must match the trusted Git base.")
    return commands, benchmarks, source, base


def _environment(root, home):
    # Share the developer's installed toolchain, while giving ordinary project
    # checks their own Git configuration, package caches and working directory.
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
                                           "LANG", "LC_ALL", "CI", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
           if key in os.environ}
    paths = []
    for entry in os.get_exec_path(env):
        directory = Path(entry)
        if directory.is_absolute() and directory.resolve() != root and root not in directory.resolve().parents:
            paths.append(entry)
    env.update(PATH=os.pathsep.join(paths), HOME=str(home), USERPROFILE=str(home),
               TMPDIR=str(home), TMP=str(home), TEMP=str(home),
               XDG_CACHE_HOME=str(home / "cache"), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               PIP_NO_INDEX="1", npm_config_offline="true", npm_config_cache=str(home / "npm"))
    return env


def _git(root, env, *args, raw=None):
    proc = subprocess.run(["git", "-C", str(root), *args], input=raw, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env, timeout=120)
    if proc.returncode:
        detail = proc.stderr.decode("utf-8", "replace").strip()[-500:]
        raise policy.WorkflowError(f"Cannot prepare the private Git checkout: {detail}")
    return proc.stdout


def _line_endings(root):
    return {key: value for key in ("core.autocrlf", "core.eol")
            if (value := policy.git_text(root, "config", "--get", key, required=False)) is not None}


def _init_checkout(checkout, env, revision, line_endings):
    algorithm = ["--object-format=sha256"] if len(revision) == 64 else []
    _git(checkout, env, "init", "-q", "--template=", *algorithm)
    for key, value in line_endings.items():
        _git(checkout, env, "config", "--local", "--", key, value)


def _dependency_dirs(root, visible, commands):
    # Node searches from each importing module, including tests in a directory
    # with no manifest. Snapshot each installation once, keeping nested package
    # copies inside their outer node_modules tree.
    if all(entry["command"] == ["git", "diff", "--check", "--no-ext-diff"] for entry in commands):
        return []
    directories = []
    def onerror(error):
        raise error
    for parent, children, files in os.walk(root, onerror=onerror):
        parent = Path(parent)
        # os.walk reports a broken symlink or regular file in files. Rehearsal
        # should reject such an installation rather than silently ignore it.
        if "node_modules" in children or "node_modules" in files:
            directories.append((parent / "node_modules").relative_to(root))
        children[:] = [child for child in children if child not in {".git", ".venv", "node_modules"}
                       and (os.name != "nt" or (parent / child).resolve() == parent / child)]
    return sorted(directories)


def _copy_tree(source, dest, boundary, python_packages=False):
    inventory = {}
    def onerror(error):
        raise error
    for parent, subdirs, files in os.walk(source, onerror=onerror):
        if python_packages and "__pycache__" in subdirs:
            subdirs.remove("__pycache__")
        for name in sorted(subdirs + files):
            path = Path(parent, name)
            relative = path.relative_to(source)
            output = dest / relative if dest is not None else None
            if path.is_symlink():
                link = os.readlink(path)
                if os.path.isabs(link) or boundary not in path.resolve().parents:
                    raise policy.WorkflowError(f"Cannot privately reproduce dependency link: {relative}")
                inventory[relative] = ("link", link)
                if output is not None:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    if not output.is_symlink():
                        output.symlink_to(link, target_is_directory=path.is_dir())
            elif path.is_dir():
                if os.name == "nt" and path.resolve() != path:
                    raise policy.WorkflowError(f"Cannot privately reproduce linked dependency directory: {relative}")
                if output is not None:
                    output.mkdir(parents=True, exist_ok=True)
            elif path.is_file():
                if python_packages and (path.suffix == ".egg-link" or path.name.startswith("__editable__")):
                    raise policy.WorkflowError("The project uses an editable Python installation. Install a regular distribution to verify the rename.")
                if python_packages and path.suffix == ".pth":
                    for line in path.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if not line or line.startswith("#"):
                            continue
                        if line.startswith(("import ", "import\t")):
                            if path.name not in ("_virtualenv.pth", "distutils-precedence.pth"):
                                raise policy.WorkflowError(f"Cannot reproduce the Python startup hook {relative}.")
                        elif Path(line).is_absolute() or boundary not in (path.parent / line).resolve().parents:
                            raise policy.WorkflowError(f"Cannot reproduce external Python path in {relative}.")
                inventory[relative] = (stat.S_IMODE(path.stat().st_mode), _digest(path))
                if output is not None:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, output)
                    if _digest(output) != inventory[relative][1]:
                        raise policy.WorkflowError(f"Dependency changed during copying: {relative}")
            else:
                raise policy.WorkflowError(f"Unsupported dependency file: {relative}")
    return inventory


def _dependencies(root, directories, destination=None):
    inventory = {}
    for directory in directories:
        base = root / directory
        if base.resolve() != base or not base.is_dir():
            raise policy.WorkflowError(f"Cannot privately reproduce linked or invalid node_modules: {directory}")
        target = destination / directory if destination is not None else None
        if target is not None:
            target.mkdir(parents=True, exist_ok=True)
        inventory[directory] = _copy_tree(base, target, root)
    if destination is not None:
        for directory, files in inventory.items():
            for name, (kind, _) in files.items():
                path = destination / directory / name
                if kind == "link" and (not path.exists() or destination not in path.resolve().parents):
                    raise policy.WorkflowError(f"Dependency link cannot resolve in the private checkout: {directory / name}")
    return inventory


def _pytest_launcher(launcher, interpreter, packages, bindir):
    """Rebind only an executable console script whose native interpreter is this venv."""
    error = policy.WorkflowError("Cannot reproduce the configured pytest console script or its interpreter.")
    if launcher.is_symlink() or not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise error
    content = launcher.read_bytes()
    mode = stat.S_IMODE(launcher.stat().st_mode)
    start = 0
    shell = content.startswith(b"#!/bin/sh\n")
    if os.name == "nt":
        # A ZIP-containing .exe need not be a console launcher. Match the PE
        # stub shipped by distlib before rebinding its embedded interpreter.
        from io import BytesIO
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                if archive.namelist() != ["__main__.py"]:
                    raise error
                end = archive.infolist()[0].header_offset
        except zipfile.BadZipFile as exc:
            raise error from exc
        start = content.rfind(b"#!", 0, end)
        stubs = [stub for folder in (packages / "pip/_vendor/distlib", packages / "distlib")
                 for stub in folder.glob("t*.exe")]
        if start < 0 or not any(stub.read_bytes() == content[:start] for stub in stubs):
            raise error
        header = content[start:end]
        match = re.fullmatch(rb'#!("[^"\r\n]+"|[^\s"]+)\r?\n', header)
    elif shell:
        # pip uses this exact sh/Python trampoline for long paths and spaces.
        match = re.match(rb"#!/bin/sh\n" + re.escape(b"'''exec' ") +
                         rb'("[^"$`\\\r\n]+"|[A-Za-z0-9_./:+-]+)' +
                         re.escape(b' "$0" "$@"\n' + b"' '''\n"), content)
    else:
        # Keep the kernel's optional interpreter flag. A shebang too long
        # to work consistently across POSIX systems stays in preview.
        match = re.match(rb'#!([^\s"]+)(?:[ \t]+-(?:B|E|I|O|OO|s|S|u))?\n', content)
        if match and match.end() > 127:
            raise error
    if not match:
        raise error
    original = Path(os.fsdecode(match.group(1).strip(b'"')))
    if (not original.is_absolute() or original.parent.resolve() != interpreter.parent.resolve()
            or not re.fullmatch(r"python(?:[0-9]+(?:\.[0-9]+)*)?(?:\.exe)?", original.name, re.I)
            or not original.is_file() or not os.access(original, os.X_OK) or not original.samefile(interpreter)):
        raise error
    if bindir is not None:
        private = bindir / original.name
        if not private.is_file() or not os.access(private, os.X_OK):
            raise error
        name = os.fsencode(private)
        if shell or os.name == "nt":
            if any(ch in name for ch in (b'"', b'\n', b'\r')) or shell and any(ch in name for ch in (b"$", b"`", b"\\")):
                raise error
            name = b'"' + name + b'"'
        elif any(ch in name for ch in (b" ", b"\t", b"\n", b"\r")) or match.end() + len(name) - len(match.group(1)) > 127:
            raise error
        copied = bindir / launcher.name
        copied.write_bytes(content[:start + match.start(1)] + name + content[start + match.end(1):])
        copied.chmod(mode)
    return (mode, hashlib.sha256(content).hexdigest(), str(original))


def _python_env(root, commands, checkout=None, env=None):
    venv = root / ".venv"
    if not any(Path(c["command"][0]).stem in ("python", "python3", "pytest") for c in commands):
        return None
    if not venv.exists():
        activated = os.environ.get("VIRTUAL_ENV")
        if not activated:
            return None
        venv = Path(activated).resolve()
    bin_dir = "Scripts" if os.name == "nt" else "bin"
    exe = "python.exe" if os.name == "nt" else "python"
    interpreter = venv / bin_dir / exe
    config = venv / "pyvenv.cfg"
    if not interpreter.is_file() or not config.is_file():
        raise policy.WorkflowError("Cannot reproduce the local .venv interpreter for the rename checks.")
    config_text = config.read_text(encoding="utf-8")
    if re.search(r"(?im)^include-system-site-packages\s*=\s*true", config_text):
        raise policy.WorkflowError("Use a self-contained Python environment to verify the rename.")
    roots = list(venv.glob("lib/python*/site-packages")) if os.name != "nt" else [venv / "Lib/site-packages"]
    if len(roots) != 1 or not roots[0].is_dir():
        raise policy.WorkflowError("Cannot locate the project's Python packages for the rename checks.")
    packages = roots[0].resolve()
    if venv.resolve() not in packages.parents or interpreter.parent.resolve() != venv.resolve() / bin_dir:
        raise policy.WorkflowError("Cannot reproduce Python packages or launchers located outside the selected environment.")
    target = None
    if checkout is not None:
        temporary = checkout / ".venv"
        result = subprocess.run([str(interpreter), "-I", "-S", "-m", "venv", "--without-pip", str(temporary)],
                                cwd=checkout, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
        if result.returncode:
            raise policy.WorkflowError("Could not create a private copy of the project's Python environment.")
        bindir = temporary / bin_dir
        target = temporary / roots[0].relative_to(venv)
        target.mkdir(parents=True, exist_ok=True)
        env["PATH"] = str(bindir) + os.pathsep + env["PATH"]
        env["VIRTUAL_ENV"] = str(temporary)
    launcher_state = None
    if any(entry["command"][0] == "pytest" for entry in commands):
        launcher = venv / bin_dir / ("pytest.exe" if os.name == "nt" else "pytest")
        launcher_state = _pytest_launcher(launcher, interpreter, packages, bindir if checkout is not None else None)
    return (str(venv.resolve()), str(interpreter.resolve()), _digest(config), launcher_state,
            _copy_tree(packages, target, packages, python_packages=True))


def _private_command(checkout, entry, env):
    program, *args = entry["command"]
    if program == "pytest" and "VIRTUAL_ENV" in env:
        bindir = Path(env["VIRTUAL_ENV"]) / ("Scripts" if os.name == "nt" else "bin")
        script = bindir / ("pytest.exe" if os.name == "nt" else "pytest")
        return {**entry, "command": [str(script), *args]}
    if program == "tsc":
        directory = (checkout / entry.get("cwd", ".")).resolve()
        while directory == checkout or checkout in directory.parents:
            compiler = directory / "node_modules/typescript/bin/tsc"
            if compiler.is_file():
                return {**entry, "command": ["node", str(compiler), *args]}
            directory = directory.parent
    return entry


def _command_for_checkout(root, checkout, entry, env):
    args = []
    for position, value in enumerate(entry["command"]):
        path = Path(value)
        if ".." in path.parts:
            path = (root / entry.get("cwd", ".") / path).resolve()
            if path != root and root not in path.parents:
                raise policy.WorkflowError(f"Check path escapes the project: {value}")
        if path.is_absolute():
            if path == root or root in path.parents:
                value = str(checkout / path.relative_to(root))
                if Path(value).resolve() != checkout and checkout not in Path(value).resolve().parents:
                    raise policy.WorkflowError(f"Check path escapes the private checkout: {path}")
            elif position:
                raise policy.WorkflowError(f"Cannot reproduce absolute check argument outside the project: {path}")
        args.append(value)
    return _private_command(checkout, {**entry, "command": args}, env)


def _missing_test_evidence(command, output):
    name = Path(command[0]).stem
    module = command[2] if len(command) > 2 and command[1] == "-m" else None
    if name == "pytest" or module in ("pytest", "unittest"):
        runner = "pytest" if name == "pytest" else module
        return not feedback.saw_passing_tests(runner, output, None)
    # Node emits TAP or its spec reporter. npm can also run node --test
    # through a declared package script without changing these summary lines.
    count = re.search(r"(?m)^(?:#|ℹ) tests (\d+)\s*$", output)
    if count or name == "node" and "--test" in command:
        return not re.search(r"(?m)^(?:#|ℹ) pass [1-9]\d*\s*$", output)
    return bool(re.search(r"(?im)^(?:Ran 0 tests? in |No test files found)", output))


def _benchmarks(root, checkout, home, base, entries, directories, candidate, env, results, line_endings):
    if not entries:
        return
    before, baseline_home = checkout.parent / "baseline", home.parent / "baseline-home"
    before.mkdir()
    baseline_home.mkdir()
    baseline_env = _environment(root, baseline_home)
    _init_checkout(before, baseline_env, base, line_endings)
    _git(before, baseline_env, "-c", "protocol.file.allow=always", "fetch", "-q", "--no-tags",
         "--no-write-fetch-head", "--", str(checkout), base)
    _git(before, baseline_env, "checkout", "-q", "--detach", base)
    # Use separate installed dependency copies for each arm only when their
    # declarations agree. The baseline must not silently use a different lock.
    declarations = {"package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml",
                    "yarn.lock", "bun.lock", "pyproject.toml", "uv.lock", "poetry.lock", "Pipfile", "Pipfile.lock"}
    baseline_files = policy.split_paths(_git(before, baseline_env, "ls-files", "--cached", "-z"))
    baseline = {name: _version(before, name) for name in baseline_files}
    for name in set(baseline) | set(candidate):
        if Path(name).name in declarations or Path(name).match("requirements*.txt"):
            if baseline.get(name) != candidate.get(name):
                raise policy.WorkflowError(f"Cannot reproduce the benchmark dependencies at the trusted base: {name}")
    _dependencies(root, directories, before)
    _python_env(root, entries, before, baseline_env)
    for entry in entries:
        start = time.monotonic()
        result = {"id": entry["id"], "status": "fail", "max_ratio": entry["max_ratio"]}
        results.append(result)
        try:
            original = policy.metric(before, _command_for_checkout(root, before, entry, baseline_env), None, environment=baseline_env)
            updated = policy.metric(checkout, _command_for_checkout(root, checkout, entry, env), None, environment=env)
        except policy.WorkflowError as error:
            raise CheckFailure(f"Cannot verify rename benchmark {entry['id']}: {error}", results) from error
        result.update(before=original, after=updated, ratio=updated / original, seconds=round(time.monotonic() - start, 3))
        if result["ratio"] > entry["max_ratio"]:
            raise CheckFailure(f"Rename benchmark {entry['id']} exceeded its allowed ratio.", results)
        if (any(_version(checkout, name) != value for name, value in candidate.items())
                or any(_version(before, name) != value for name, value in baseline.items())):
            raise CheckFailure(f"Rename benchmark {entry['id']} modified a measured input.", results)
        result["status"] = "pass"


def _git_state(root):
    head = policy.git_text(root, "rev-parse", "--verify", "HEAD")
    patch = policy.git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv",
                       "--binary", "--full-index", head, "--")
    return head, patch, policy.git(root, "ls-files", "--stage", "-z")


def rehearse(root, edits, configuration=None):
    """Return successful check evidence and a function that tests its freshness."""
    root = root.resolve()
    paths = {path for path, _, _, _ in edits}
    head, staged, index = _git_state(root)
    line_endings = _line_endings(root)
    commands, benchmarks, source, base = _commands(root, paths)
    required = commands + benchmarks
    visible = _visible(root)
    # Include ignored configuration that the language engine actually read,
    # such as nested pytest.ini. Private package copies handle node_modules.
    extra = set()
    for file, digest in (configuration or {}).items():
        path = Path(file)
        if digest is not None and root in path.parents:
            relative = path.relative_to(root)
            if not {".git", ".venv", "node_modules"}.intersection(relative.parts):
                extra.add(relative.as_posix())
    names = sorted(set(visible) | extra)
    if not paths <= set(names):
        raise policy.WorkflowError("The proposed patch no longer matches the project inputs.")
    versions = {name: _version(root, name) for name in names}
    unchanged = {name: value for name, value in versions.items() if name not in paths}
    directories = _dependency_dirs(root, names, required)
    with tempfile.TemporaryDirectory(prefix="orquesta-rename-checks-") as temporary:
        private = Path(temporary).resolve()
        if private == root or root in private.parents:
            raise policy.WorkflowError("Rename verification needs a temporary directory outside the live worktree.")
        checkout, home = private / "project", private / "home"
        checkout.mkdir()
        home.mkdir()
        env = _environment(root, home)
        _init_checkout(checkout, env, head, line_endings)
        _git(checkout, env, "-c", "protocol.file.allow=always", "fetch", "-q", "--no-tags", "--no-write-fetch-head", "--", str(root), head)
        _git(checkout, env, "update-ref", "--no-deref", "HEAD", head)
        _git(checkout, env, "read-tree", head)
        if staged:
            _git(checkout, env, "apply", "--cached", "--binary", "--whitespace=nowarn", "-", raw=staged)
        if _git(checkout, env, "ls-files", "--stage", "-z") != index:
            raise policy.WorkflowError("The current Git index could not be reproduced in the private checkout.")
        for name, version in versions.items():
            if version is not None:
                file = checkout / name
                file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / name, file)
                if _version(checkout, name) != version:
                    raise policy.WorkflowError(f"Project input changed while copying: {name}")
        deps = _dependencies(root, directories, checkout)
        python_env = _python_env(root, required, checkout, env)
        candidate = dict(versions)
        for name, before, after, mode in edits:
            file = checkout / name
            if file.read_bytes() != before:
                raise policy.WorkflowError(f"Stale rename input: {name}")
            file.chmod(mode | stat.S_IWUSR)
            file.write_bytes(after)
            file.chmod(mode)
            candidate[name] = (mode, hashlib.sha256(after).hexdigest())
        whitespace = {"id": "git-diff", "command": ["git", "diff", "--no-ext-diff", "--check", base, "--"]}
        code, detail, _ = policy.run_check(checkout, whitespace, include_stderr=True, environment=env)
        if code != 0:
            raise CheckFailure(f"Rename failed git diff --check against the trusted base.\n{detail.strip()[-1500:]}",
                               [{"id": "git-diff", "status": "fail", "exit_code": code}])
        results = []
        for entry in commands:
            check = _command_for_checkout(root, checkout, entry, env)
            code, output, seconds = policy.run_check(checkout, check, include_stderr=True, environment=env)
            empty = bool(re.search(r"(?im)^(?:Ran 0 tests? in |No test files found)", output))
            missing_pass = code == 0 and _missing_test_evidence(entry["command"], output)
            result = {"id": entry["id"], "status": "pass", "seconds": seconds, "exit_code": code}
            results.append(result)
            if code != 0 or missing_pass:
                if empty:
                    reason = "no tests ran"
                elif missing_pass:
                    reason = "did not confirm a passing test"
                else:
                    reason = f"exit {code}" if code is not None else "unavailable"
                result["status"] = "fail"
                raise CheckFailure(f"Rename check {entry['id']} {reason} in the private checkout.\n{output.strip()[-1500:]}", results)
            if any(_version(checkout, name) != expected for name, expected in candidate.items()):
                result["status"] = "fail"
                raise CheckFailure(f"Rename check {entry['id']} modified a candidate input.", results)

        _benchmarks(root, checkout, home, base, benchmarks, directories, candidate, env, results, line_endings)

    def still_current():
        # Hash large installations first. Check paths, HEAD and index last so
        # a commit or new caller during the dependency scan invalidates it.
        if (_dependencies(root, directories) != deps
                or _python_env(root, required) != python_env
                or any(_version(root, name) != value for name, value in unchanged.items())
                or _commands(root, paths) != (commands, benchmarks, source, base)
                or _dependency_dirs(root, names, required) != directories
                or _visible(root) != visible or _line_endings(root) != line_endings
                or _git_state(root) != (head, staged, index)):
            raise policy.WorkflowError("Project inputs changed after the isolated rename checks. Run the command again.")

    return {"status": "pass", "scope": "candidate", "policy_source": source, "head": head, "base": base, "git_diff": "pass",
            "candidate_sha256": hashlib.sha256(json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest(),
            "checks": results}, still_current
