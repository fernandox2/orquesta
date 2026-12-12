"""Identify the native review package used by a measurement, including its executable libraries."""
import ast
import hashlib
import json
import subprocess
from pathlib import Path


def included(name):
    path = Path(name)
    return ("__pycache__" not in path.parts and path.suffix not in (".pyc", ".pyo") and path.name != ".DS_Store"
            and (path.parts[0] in ("bin", "lib") or name in (
                "plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json")))


def manifest_digest(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def git_blob(data, revision):
    obj = f"blob {len(data)}\0".encode() + data
    return hashlib.new("sha1" if len(revision) == 40 else "sha256", obj).hexdigest()


def identify(directory, provider):
    directory = Path(directory)
    files = {}
    for folder in ("bin", "lib", ".claude-plugin", ".codex-plugin"):
        for path in (directory / folder).rglob("*"):
            name = path.relative_to(directory).as_posix()
            if path.is_symlink() and included(name):
                raise ValueError(f"Cannot certify a linked package member: {name}")
            if path.is_file() and included(name):
                if directory.resolve() not in path.resolve().parents:
                    raise ValueError(f"Cannot certify a linked package member: {name}")
                files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    root_manifest = directory / "plugin.json"
    if root_manifest.is_symlink():
        raise ValueError("Cannot certify a linked plugin manifest")
    if root_manifest.is_file():
        files["plugin.json"] = hashlib.sha256(root_manifest.read_bytes()).hexdigest()
    manifest_name = f".{provider}-plugin/plugin.json"
    if not {manifest_name, "lib/orquesta_main.py", "lib/orquesta_provider.py", "bin/orquesta"} <= files.keys():
        raise ValueError(f"Incomplete {provider} native package")
    manifest = json.loads((directory / manifest_name).read_bytes())
    if not isinstance(manifest.get("version"), str) or not manifest["version"]:
        raise ValueError("Package manifest has no version")
    return {"scheme": 1, "provider": provider, "name": manifest["name"], "version": manifest["version"],
            "files": files, "sha256": manifest_digest(files)}


def expected_blobs(repo, revision, provider):
    if len(revision) not in (40, 64) or any(char not in "0123456789abcdef" for char in revision):
        raise ValueError("Campaign does not record an exact Git revision")
    command = ["git", "-C", str(repo)]
    rows = subprocess.check_output([*command, "ls-tree", "-r", "-z", revision, "--", "plugin", "codex-plugin"], timeout=15)
    blobs = {}
    for row in rows.decode().split("\0"):
        if row:
            metadata, name = row.split("\t", 1)
            blobs[name] = metadata.split()[2]
    if provider == "claude":
        return {name[7:]: (oid, name) for name, oid in blobs.items() if name.startswith("plugin/") and included(name[7:])}
    # Read the exact historical Codex build recipe without executing it.
    source = subprocess.check_output([*command, "show", f"{revision}:scripts/build_codex.py"], timeout=15)
    libraries = next((ast.literal_eval(node.value) for node in ast.parse(source).body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "COMMON_LIBRARIES" for target in node.targets)), None)
    if not isinstance(libraries, (tuple, list)) or not all(isinstance(name, str) for name in libraries):
        raise ValueError("Historical Codex build has no known shared-library list")
    expected = {name[13:]: (oid, name) for name, oid in blobs.items() if name.startswith("codex-plugin/")
                and name != "codex-plugin/plugin.json" and included(name[13:])}
    for name in ["bin/orquesta", "bin/orquesta.cmd", *["lib/" + lib for lib in libraries]]:
        expected[name] = (blobs["plugin/" + name], "plugin/" + name)
    return expected


def bind_package(provenance, directory, provider, repo, at_collection=False):
    package = identify(directory, provider)
    recorded = provenance.get("runtime_package")
    if recorded and recorded.get("sha256") != package["sha256"]:
        raise ValueError("Archived package differs from the digest recorded at collection")
    if recorded and recorded.get("verification") == "changed-during-run":
        return
    package["verification"] = "unverified-collection" if at_collection else "unverified-archive"
    revision = provenance.get("revision") or ""
    launcher = provenance.get("launcher_sha256")
    if launcher not in (package["files"].get("bin/orquesta"), package["files"].get("bin/orquesta.cmd")) or not launcher:
        package["reason"] = "launcher-mismatch"
    else:
        try:
            expected = expected_blobs(repo, revision, provider)
            different = set(package["files"]) ^ set(expected)
            for name in package["files"].keys() & expected.keys():
                contents = (directory / name).read_bytes()
                oid, source_name = expected[name]
                if git_blob(contents, revision) == oid:
                    continue
                # Explicit checkout line endings are part of the frozen runtime's byte digest.
                # Git stores their canonical LF form as the source blob.
                lf = contents.replace(b"\r\n", b"\n")
                if b"\r\n" in contents and lf.replace(b"\n", b"\r\n") == contents and git_blob(lf, revision) == oid:
                    attribute = subprocess.check_output(["git", "-C", str(repo), "check-attr", "--source", revision,
                                                        "-z", "eol", "--", source_name], timeout=15)
                    if attribute.split(b"\0")[-2] == b"crlf":
                        continue
                different.add(name)
            if not different:
                package.update(verification="verified-at-collection" if at_collection else "verified-frozen-revision",
                               revision=revision)
            else:
                package["reason"] = "package-differs-from-recorded-revision"
                package["mismatched_files"] = sorted(different)
        except (ValueError, KeyError, OSError, subprocess.SubprocessError):
            package["reason"] = "cannot-reconstruct-recorded-revision"
    provenance["runtime_package"] = package


def verified(provenance, provider):
    package = provenance.get("runtime_package") or {}
    files = package.get("files")
    if not isinstance(files, dict) or not files or package.get("scheme") != 1 or not package.get("version"):
        return False
    state = package.get("verification")
    revision = provenance.get("revision") or ""
    return (package.get("provider") == provider and f".{provider}-plugin/plugin.json" in files
            and {"bin/orquesta", "lib/orquesta_main.py", "lib/orquesta_provider.py"} <= files.keys()
            and manifest_digest(files) == package.get("sha256")
            and state in ("verified-at-collection", "verified-frozen-revision")
            and len(revision) in (40, 64) and all(char in "0123456789abcdef" for char in revision)
            and package.get("revision") == revision)
