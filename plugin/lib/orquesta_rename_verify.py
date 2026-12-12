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


def _commands(root, paths):
    name = policy.POLICY_FILE
    base = policy.base_commit(root)
    committed = policy.git(root, "show", f"{base}:{name}", required=False)
    working = root / name
    local = policy.local_policy_path(root)
    if committed is not None or working.exists():
        if working.is_symlink() or not working.is_file() or working.read_bytes() != committed:
            raise policy.WorkflowError(f"The working check policy {name} must match the trusted Git base to verify a rename.")
        data, source = policy.parse_policy(committed, name), "base"
    elif local.exists():
        data, source = policy.parse_policy(local.read_bytes(), str(local)), "local"
    else:
        data, source = {"checks": policy.detect_checks(root)}, "detected"
    commands = policy.selected(data.get("checks", []), paths, policy.risk_for(paths, data, "logic"))
    uncovered = sorted(path for path in paths if not any(policy.in_scope(path, entry["paths"]) for entry in commands))
    if uncovered:
        raise policy.WorkflowError("No project check covers " + ", ".join(uncovered) + ". Configure the checks with orquesta prepare.")
    for entry in commands:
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
        if approved is None or not manifest.is_file() or manifest.read_bytes() != approved:
            raise policy.WorkflowError("The package scripts for isolated checks must match the trusted Git base.")
    return commands, source


def _environment(root, home):
    # Share the developer's installed toolchain, while giving ordinary project
    # checks their own Git configuration, package caches and working directory.
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
                                           "LANG", "LC_ALL", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
           if key in os.environ}
    paths = []
    for entry in os.get_exec_path(env):
        directory = Path(entry)
        if directory.is_absolute() and directory.resolve() != root and root not in directory.resolve().parents:
            paths.append(entry)
    env.update(PATH=os.pathsep.join(paths), HOME=str(home), USERPROFILE=str(home),
               TMPDIR=str(home), TMP=str(home), TEMP=str(home), CI="1",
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


def _dependency_dirs(root, visible, commands):
    # npm scripts and workspace packages must resolve their installed packages
    # from the private checkout. Avoid fetching dependencies during a rename.
    if all(entry["command"] == ["git", "diff", "--check", "--no-ext-diff"] for entry in commands):
        return []
    packages = {Path(name).parent for name in visible if Path(name).name == "package.json"}
    if any(Path(entry["command"][0]).stem in ("node", "npm", "pnpm", "yarn", "bun", "tsc") for entry in commands):
        packages.update(Path(entry.get("cwd", ".")) for entry in commands)
    return sorted(p / "node_modules" for p in packages if (root / p / "node_modules").exists())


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
        if base.resolve() != base:
            raise policy.WorkflowError(f"Cannot privately reproduce linked node_modules: {directory}")
        target = destination / directory if destination is not None else None
        if target is not None:
            target.mkdir(parents=True, exist_ok=True)
        inventory[directory] = _copy_tree(base, target, root)
    if destination is not None:
        for directory, files in inventory.items():
            for name, (kind, _) in files.items():
                if kind == "link" and not (destination / directory / name).exists():
                    raise policy.WorkflowError(f"Dependency link cannot resolve in the private checkout: {directory / name}")
    return inventory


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
    return (str(venv.resolve()), str(interpreter.resolve()), _digest(config),
            _copy_tree(packages, target, packages, python_packages=True))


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
    commands, source = _commands(root, paths)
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
    directories = _dependency_dirs(root, names, commands)
    with tempfile.TemporaryDirectory(prefix="orquesta-rename-checks-") as temporary:
        private = Path(temporary).resolve()
        if private == root or root in private.parents:
            raise policy.WorkflowError("Rename verification needs a temporary directory outside the live worktree.")
        checkout, home = private / "project", private / "home"
        checkout.mkdir()
        home.mkdir()
        env = _environment(root, home)
        algorithm = ["--object-format=sha256"] if len(head) == 64 else []
        _git(checkout, env, "init", "-q", "--template=", *algorithm)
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
        python_env = _python_env(root, commands, checkout, env)
        candidate = dict(versions)
        for name, before, after, mode in edits:
            file = checkout / name
            if file.read_bytes() != before:
                raise policy.WorkflowError(f"Stale rename input: {name}")
            file.chmod(mode | stat.S_IWUSR)
            file.write_bytes(after)
            file.chmod(mode)
            candidate[name] = (mode, hashlib.sha256(after).hexdigest())
        results = []
        for entry in commands:
            check = entry
            if python_env and entry["command"][0] == "pytest":
                check = {**entry, "command": ["python", "-m", *entry["command"]]}
            if entry["command"][0] == "tsc":
                directory = (checkout / entry.get("cwd", ".")).resolve()
                while directory == checkout or checkout in directory.parents:
                    compiler = directory / "node_modules/typescript/bin/tsc"
                    if compiler.is_file():
                        check = {**entry, "command": ["node", str(compiler), *entry["command"][1:]]}
                        break
                    directory = directory.parent
            code, output, seconds = policy.run_check(checkout, check, include_stderr=True, environment=env)
            zero_tests = re.search(r"(?:^Ran 0 tests? in |^(?:#|ℹ) tests 0\s*$|^No test files found)", output, re.M | re.I)
            result = {"id": entry["id"], "status": "pass", "seconds": seconds, "exit_code": code}
            results.append(result)
            if code != 0 or zero_tests:
                reason = "no tests ran" if zero_tests and code == 0 else (f"exit {code}" if code is not None else "unavailable")
                result["status"] = "fail"
                raise CheckFailure(f"Rename check {entry['id']} {reason} in the private checkout.\n{output.strip()[-1500:]}", results)
            if any(_version(checkout, name) != expected for name, expected in candidate.items()):
                result["status"] = "fail"
                raise CheckFailure(f"Rename check {entry['id']} modified a candidate input.", results)

    def still_current():
        if (_git_state(root) != (head, staged, index) or _visible(root) != visible
                or _commands(root, paths) != (commands, source)
                or any(_version(root, name) != value for name, value in unchanged.items())
                or _dependency_dirs(root, names, commands) != directories
                or _dependencies(root, directories) != deps
                or _python_env(root, commands) != python_env):
            raise policy.WorkflowError("Project inputs changed after the isolated rename checks. Run the command again.")

    return {"status": "pass", "scope": "candidate", "policy_source": source, "head": head,
            "candidate_sha256": hashlib.sha256(json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest(),
            "checks": results}, still_current
