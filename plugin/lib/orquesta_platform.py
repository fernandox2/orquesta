import errno
import os
import re
import shutil
import signal
import subprocess
import sys
import time

IS_WINDOWS = os.name == "nt"

IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
IN_USE_WINERRORS = (ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION)
PROBE_RESTORE_RETRIES = 5
PROBE_RESTORE_DELAY = 0.2
TERMINATE_POLL_SECONDS = 0.05
USER_ENVIRONMENT_KEY = "Environment"
MSYS_DRIVE = re.compile(r"^/([A-Za-z])(?:/(.*))?$")


class WorktreeRestoreError(OSError):
    pass


def which(name):
    return shutil.which(name)


def native_path(path):
    if not IS_WINDOWS:
        return path
    text = os.fspath(path)
    if not text.startswith("/"):
        return text
    drive = MSYS_DRIVE.match(text)
    if drive:
        return "%s:/%s" % (drive.group(1).upper(), drive.group(2) or "")
    cygpath = which("cygpath")
    if cygpath:
        result = subprocess.run(
            [cygpath, "-m", text],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        converted = result.stdout.strip()
        if result.returncode == 0 and converted:
            return converted
    return text


def same_path(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def split_path_list(value):
    if not value:
        return []
    return [item for item in value.split(os.pathsep) if item]


def default_data_dir():
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "orquesta")
    return os.path.expanduser("~/.local/share/orquesta")


def pid_alive(pid):
    if pid <= 0:
        return False
    if IS_WINDOWS:
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OverflowError:
        return False
    return True


def _pid_alive_windows(pid):
    # os.kill(pid, 0) would terminate the process on Windows
    import ctypes
    from ctypes import wintypes

    if pid > 0xFFFFFFFF:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def popen_group(args, **kwargs):
    if IS_WINDOWS:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(args, **kwargs)


def popen_detached(args, **kwargs):
    for stream in ("stdin", "stdout", "stderr"):
        kwargs.setdefault(stream, subprocess.DEVNULL)
    if IS_WINDOWS:
        flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | flags
        return subprocess.Popen(args, **kwargs)
    return popen_group(args, **kwargs)


def terminate_tree(proc_or_pid, grace_seconds=5):
    proc = proc_or_pid if hasattr(proc_or_pid, "pid") else None
    pid = proc.pid if proc is not None else proc_or_pid
    if pid <= 0:
        return
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        _terminate_group(pid, proc, grace_seconds)
    if proc is not None:
        try:
            proc.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            pass


def _terminate_group(pid, proc, grace_seconds):
    _signal_tree(pid, signal.SIGTERM)
    deadline = time.monotonic() + grace_seconds
    while _tree_alive(pid, proc):
        if time.monotonic() >= deadline:
            _signal_tree(pid, signal.SIGKILL)
            return
        time.sleep(TERMINATE_POLL_SECONDS)


def _signal_tree(pid, number):
    # popen_group leaves the child leading its own group, so the group id is its pid.
    # A pid that leads no group is signaled alone: never signal a group we do not lead.
    for send in (os.killpg, os.kill):
        try:
            send(pid, number)
            return
        except (ProcessLookupError, PermissionError):
            continue


def _tree_alive(pid, proc):
    if proc is not None and proc.poll() is None:
        return True
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return proc is None and pid_alive(pid)
    except PermissionError:
        return True
    return True


def hangup_signal():
    return getattr(signal, "SIGHUP", None)


def link_dir(target, link):
    if IS_WINDOWS:
        # a symlink needs administrator rights or developer mode; a junction does not
        import _winapi

        absolute = os.path.join(os.path.dirname(os.path.abspath(link)), target)
        _winapi.CreateJunction(os.path.normpath(absolute), os.path.abspath(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def is_dir_link(path):
    if os.path.islink(path):
        return True
    if not IS_WINDOWS:
        return False
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        return isjunction(path)
    try:
        return os.lstat(path).st_reparse_tag == IO_REPARSE_TAG_MOUNT_POINT
    except (OSError, AttributeError):
        return False


def read_dir_link(path):
    target = os.readlink(path)
    if target.startswith("\\\\?\\UNC\\"):
        target = "\\\\" + target[len("\\\\?\\UNC\\"):]
    elif target.startswith("\\\\?\\") or target.startswith("\\??\\"):
        target = target[len("\\\\?\\"):]
    if not os.path.isabs(target):
        parent = os.path.realpath(os.path.dirname(os.path.abspath(path)))
        target = os.path.normpath(os.path.join(parent, target))
    return target


def remove_dir_link(path):
    if not is_dir_link(path):
        raise OSError(errno.EINVAL, "not a directory link", path)
    if IS_WINDOWS and not os.path.islink(path):
        os.rmdir(path)
    else:
        os.unlink(path)


def _proc_cwds():
    entries = []
    try:
        pids = os.listdir("/proc")
    except OSError:
        return None
    for pid in pids:
        if pid.isdecimal():
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                continue
            entries.append((int(pid), cwd))
    return entries or None


def _cwd_snapshot():
    try:
        result = subprocess.run(
            ["lsof", "-a", "-d", "cwd", "-Fpn"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
    except FileNotFoundError:
        return _proc_cwds() if sys.platform.startswith("linux") else None
    except OSError:
        return None
    entries = []
    current = None
    listed = False
    for raw in result.stdout.splitlines():
        line = os.fsdecode(raw)
        if line.startswith("p") and line[1:].isdigit():
            current = int(line[1:])
        elif line.startswith("n"):
            listed = True
            if current is not None:
                entries.append((current, line[1:]))
    return entries if listed else None


def processes_using_many(paths):
    if IS_WINDOWS:
        return None
    roots = {path: os.path.realpath(path) for path in paths}
    if not roots:
        return {}
    entries = _cwd_snapshot()
    if entries is None:
        return None
    return {
        path: [pid for pid, cwd in entries if cwd == root or cwd.startswith(root.rstrip(os.sep) + os.sep)]
        for path, root in roots.items()
    }


def processes_using(path):
    snapshot = processes_using_many([path])
    return None if snapshot is None else snapshot[path]


def in_use(path):
    if not IS_WINDOWS:
        pids = processes_using(path)
        return None if pids is None else bool(pids)
    return _rename_probe(path)


def _rename_probe(path):
    # Windows cannot list working directories, but it refuses to rename a directory that is in use
    source = os.path.abspath(path)
    probe = "%s.orquesta-probe-%d-%s" % (source, os.getpid(), os.urandom(4).hex())
    try:
        try:
            os.rename(source, probe)
        except FileNotFoundError:
            return False
        except OSError as error:
            if isinstance(error, PermissionError) or getattr(error, "winerror", None) in IN_USE_WINERRORS:
                return True
            raise
        _restore_probe(probe, source)
    except KeyboardInterrupt:
        if os.path.lexists(probe):
            try:
                _restore_probe(probe, source)
            except KeyboardInterrupt as interruption:
                if os.path.lexists(probe):
                    raise WorktreeRestoreError(f"could not rename {probe} back to {source}: interrupted") from interruption
                raise
        raise
    return False


def _restore_probe(probe, source):
    for attempt in range(PROBE_RESTORE_RETRIES + 1):
        try:
            os.rename(probe, source)
            return
        except OSError as error:
            failure = error
        if attempt < PROBE_RESTORE_RETRIES:
            time.sleep(PROBE_RESTORE_DELAY)
    raise WorktreeRestoreError(
        "could not rename %s back to %s after %d retries: %s" % (probe, source, PROBE_RESTORE_RETRIES, failure)
    ) from failure


def user_path_add(directory, *, dry_run=False):
    return _edit_user_path(directory, True, dry_run)


def user_path_remove(directory, *, dry_run=False):
    return _edit_user_path(directory, False, dry_run)


def _path_entry_key(entry):
    return entry.strip().strip('"').replace("/", "\\").rstrip("\\").lower()


def _edit_user_path(directory, add, dry_run):
    if not IS_WINDOWS:
        return False
    import winreg

    test_key = os.environ.get("ORQUESTA_TEST_REGISTRY_KEY")
    wanted = _path_entry_key(directory)
    access = winreg.KEY_READ if dry_run else winreg.KEY_READ | winreg.KEY_WRITE
    create = add and not dry_run
    open_key = winreg.CreateKeyEx if create else winreg.OpenKey
    try:
        key = open_key(winreg.HKEY_CURRENT_USER, test_key or USER_ENVIRONMENT_KEY, 0, access)
    except FileNotFoundError:
        if not create:
            return add
        raise
    with key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            return False
        entries = value.split(";") if value else []
        present = any(_path_entry_key(entry) == wanted for entry in entries if entry.strip())
        if add == present:
            return False
        if dry_run:
            return True
        if add:
            separator = ";" if value and not value.endswith(";") else ""
            updated = value + separator + os.path.normpath(directory)
        else:
            updated = ";".join(entry for entry in entries if not (entry.strip() and _path_entry_key(entry) == wanted))
        winreg.SetValueEx(key, "Path", 0, kind, updated)
    if not test_key:
        _broadcast_environment_change()
    return True


def _broadcast_environment_change():
    import ctypes
    from ctypes import wintypes

    hwnd_broadcast = 0xFFFF
    wm_settingchange = 0x001A
    smto_abortifhung = 0x0002
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    send = user32.SendMessageTimeoutW
    send.restype = wintypes.LPARAM
    send.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPCWSTR,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    result = ctypes.c_size_t()
    send(hwnd_broadcast, wm_settingchange, 0, "Environment", smto_abortifhung, 5000, ctypes.byref(result))


def exec_child(args, cwd=None, env=None):
    if IS_WINDOWS:
        return _call_child(args, cwd, env)
    if cwd:
        os.chdir(cwd)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.flush()
    if env is None:
        os.execvp(args[0], list(args))
    os.execvpe(args[0], list(args), env)


def _call_child(args, cwd, env):
    # Windows has no exec: Ctrl+C reaches the child too, and the parent must not die before it.
    ignored = False
    try:
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
        ignored = True
    except ValueError:
        previous = None
    try:
        return subprocess.call(list(args), cwd=cwd, env=env)
    finally:
        if ignored:
            signal.signal(signal.SIGINT, previous if previous is not None else signal.SIG_DFL)
