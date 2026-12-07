import errno
import ntpath
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
import types
import unittest
import uuid
from unittest import mock

from support import IS_WINDOWS, LIB, OrquestaTestCase, wait_until, write_file

from cmd_codex import git_bash

import orquesta_platform as plat

TREE_SCRIPT = """
import os, subprocess, sys, time
grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open(sys.argv[1] + ".tmp", "w") as handle:
    handle.write(str(grandchild.pid))
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(60)
"""
SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]
READY_THEN_SLEEP = [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(60)"]


class PathTests(OrquestaTestCase):
    def test_native_path_is_the_identity_on_posix(self):
        with mock.patch.object(plat, "IS_WINDOWS", False):
            for path in ("/c/Users/x", "/tmp/x", "relative", ""):
                self.assertEqual(plat.native_path(path), path)

    def test_native_path_converts_msys_drives_on_windows(self):
        cases = {
            "/c/Users/x": "C:/Users/x",
            "/C/Users/x": "C:/Users/x",
            "/d/a b/c": "D:/a b/c",
            "/c/Users/x/": "C:/Users/x/",
            "/d": "D:/",
            "/d/": "D:/",
        }
        with mock.patch.object(plat, "IS_WINDOWS", True):
            for path, expected in cases.items():
                with self.subTest(path=path):
                    self.assertEqual(plat.native_path(path), expected)

    def test_native_path_leaves_windows_and_relative_paths_alone(self):
        with mock.patch.object(plat, "IS_WINDOWS", True):
            for path in ("C:\\Users\\x", "C:/Users/x", "relative/path", "..\\x", ""):
                with self.subTest(path=path):
                    self.assertEqual(plat.native_path(path), path)

    def test_native_path_asks_cygpath_for_the_other_absolute_paths(self):
        completed = subprocess.CompletedProcess([], 0, stdout="C:/Users/x/Temp/x\n", stderr="")
        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(
            plat, "which", return_value="cygpath"
        ), mock.patch.object(plat.subprocess, "run", return_value=completed) as run:
            self.assertEqual(plat.native_path("/tmp/x"), "C:/Users/x/Temp/x")
        self.assertEqual(run.call_args[0][0], ["cygpath", "-m", "/tmp/x"])

    def test_native_path_keeps_the_path_without_cygpath_or_when_it_fails(self):
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="error")
        with mock.patch.object(plat, "IS_WINDOWS", True):
            with mock.patch.object(plat, "which", return_value=None):
                self.assertEqual(plat.native_path("/tmp/x"), "/tmp/x")
            with mock.patch.object(plat, "which", return_value="cygpath"), mock.patch.object(
                plat.subprocess, "run", return_value=failed
            ):
                self.assertEqual(plat.native_path("/tmp/x"), "/tmp/x")

    def test_same_path(self):
        directory = os.path.join(self.tmp, "dir")
        os.makedirs(directory)
        self.assertTrue(plat.same_path(directory, directory + os.sep))
        self.assertTrue(plat.same_path(directory, os.path.join(directory, "..", "dir")))
        self.assertFalse(plat.same_path(directory, self.tmp))
        link = os.path.join(self.tmp, "link")
        plat.link_dir(directory, link)
        self.assertTrue(plat.same_path(directory, link))
        plat.remove_dir_link(link)

    @unittest.skipUnless(IS_WINDOWS, "case-insensitive file systems only")
    def test_same_path_ignores_case_on_windows(self):
        self.assertTrue(plat.same_path(self.tmp, self.tmp.upper()))

    def test_split_path_list(self):
        self.assertEqual(plat.split_path_list(os.pathsep.join(["a", "", "b", ""])), ["a", "b"])
        self.assertEqual(plat.split_path_list(os.pathsep.join(["one"])), ["one"])
        self.assertEqual(plat.split_path_list(os.pathsep), [])
        self.assertEqual(plat.split_path_list(""), [])
        self.assertEqual(plat.split_path_list(None), [])

    def test_default_data_dir_on_posix(self):
        expected = os.path.join(self.home, ".local", "share", "orquesta")
        with self.patched_environ(), mock.patch.object(plat, "IS_WINDOWS", False):
            self.assertEqual(os.path.normpath(plat.default_data_dir()), os.path.normpath(expected))

    def test_default_data_dir_on_windows_uses_localappdata(self):
        expected = os.path.join(self.env["LOCALAPPDATA"], "orquesta")
        with self.patched_environ(), mock.patch.object(plat, "IS_WINDOWS", True):
            self.assertEqual(plat.default_data_dir(), expected)

    def test_default_data_dir_on_windows_without_localappdata(self):
        env = {k: v for k, v in self.env.items() if k != "LOCALAPPDATA"}
        expected = os.path.join(self.home, "AppData", "Local", "orquesta")
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(plat, "IS_WINDOWS", True):
            self.assertEqual(plat.default_data_dir(), expected)


class ProcessTests(OrquestaTestCase):
    def kill_orphan(self, pid):
        if plat.pid_alive(pid):
            plat.terminate_tree(pid, 1)

    def spawn_tree(self):
        pid_file = os.path.join(self.tmp, "grandchild.pid")
        proc = plat.popen_group([sys.executable, "-c", TREE_SCRIPT, pid_file])
        self.addCleanup(plat.terminate_tree, proc, 1)
        self.assertTrue(wait_until(lambda: os.path.exists(pid_file), timeout=20), "no grandchild started")
        with open(pid_file) as handle:
            grandchild = int(handle.read())
        if IS_WINDOWS:
            # taskkill /T follows parent links, which an orphaned grandchild no longer has
            self.addCleanup(self.kill_orphan, grandchild)
        return proc, grandchild

    def test_pid_alive_for_the_current_process(self):
        self.assertTrue(plat.pid_alive(os.getpid()))

    def test_pid_alive_is_false_for_a_child_that_finished(self):
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        self.assertFalse(plat.pid_alive(child.pid))

    def test_pid_alive_is_false_for_a_pid_that_does_not_exist(self):
        self.assertFalse(plat.pid_alive(2 ** 30))
        self.assertFalse(plat.pid_alive(2 ** 70))

    def test_pid_alive_is_false_for_pids_that_are_not_processes(self):
        self.assertFalse(plat.pid_alive(0))
        self.assertFalse(plat.pid_alive(-1))

    def test_pid_alive_on_posix_maps_the_kill_errors(self):
        with mock.patch.object(plat, "IS_WINDOWS", False):
            with mock.patch.object(plat.os, "kill", side_effect=ProcessLookupError):
                self.assertFalse(plat.pid_alive(1234))
            with mock.patch.object(plat.os, "kill", side_effect=PermissionError):
                self.assertTrue(plat.pid_alive(1234))
            with mock.patch.object(plat.os, "kill", return_value=None) as kill:
                self.assertTrue(plat.pid_alive(1234))
            kill.assert_called_once_with(1234, 0)

    @unittest.skipIf(IS_WINDOWS, "process groups are a POSIX concept")
    def test_popen_group_leads_its_own_group(self):
        proc = plat.popen_group(SLEEP)
        self.addCleanup(plat.terminate_tree, proc, 1)
        self.assertEqual(os.getpgid(proc.pid), proc.pid)
        self.assertNotEqual(os.getpgid(proc.pid), os.getpgrp())

    def test_popen_group_flags_on_windows(self):
        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(plat.subprocess, "Popen") as popen:
            plat.popen_group(["x"], creationflags=0x4, cwd="somewhere")
        kwargs = popen.call_args[1]
        self.assertEqual(kwargs["creationflags"], 0x4 | plat.CREATE_NEW_PROCESS_GROUP)
        self.assertEqual(kwargs["cwd"], "somewhere")
        self.assertNotIn("start_new_session", kwargs)

    def test_popen_group_flags_on_posix(self):
        with mock.patch.object(plat, "IS_WINDOWS", False), mock.patch.object(plat.subprocess, "Popen") as popen:
            plat.popen_group(["x"])
        self.assertTrue(popen.call_args[1]["start_new_session"])
        self.assertNotIn("creationflags", popen.call_args[1])

    def test_popen_detached_flags_on_windows(self):
        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(plat.subprocess, "Popen") as popen:
            plat.popen_detached(["x"], stdout=subprocess.PIPE)
        kwargs = popen.call_args[1]
        self.assertEqual(kwargs["creationflags"], plat.CREATE_NO_WINDOW | plat.CREATE_NEW_PROCESS_GROUP)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

    def test_popen_detached_flags_on_posix(self):
        with mock.patch.object(plat, "IS_WINDOWS", False), mock.patch.object(plat.subprocess, "Popen") as popen:
            plat.popen_detached(["x"])
        kwargs = popen.call_args[1]
        self.assertTrue(kwargs["start_new_session"])
        for stream in ("stdin", "stdout", "stderr"):
            self.assertEqual(kwargs[stream], subprocess.DEVNULL)

    def test_a_detached_child_outlives_its_parent_and_terminate_tree_stops_it_by_pid(self):
        code = (
            "import sys\n"
            "sys.path.insert(0, %r)\n"
            "import orquesta_platform\n"
            "child = orquesta_platform.popen_detached([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "print(child.pid)\n" % LIB
        )
        parent = subprocess.run([sys.executable, "-c", code], capture_output=True, env=self.env, timeout=30)
        self.assertEqual(parent.returncode, 0, parent.stderr)
        pid = int(parent.stdout)
        self.addCleanup(plat.terminate_tree, pid, 1)
        self.assertTrue(plat.pid_alive(pid))
        plat.terminate_tree(pid, grace_seconds=5)
        self.assertTrue(wait_until(lambda: not plat.pid_alive(pid), timeout=10))

    def test_terminate_tree_kills_the_child_and_its_grandchild(self):
        proc, grandchild = self.spawn_tree()
        self.assertTrue(plat.pid_alive(proc.pid))
        self.assertTrue(plat.pid_alive(grandchild))
        plat.terminate_tree(proc, grace_seconds=5)
        self.assertIsNotNone(proc.returncode)
        self.assertTrue(wait_until(lambda: not plat.pid_alive(grandchild), timeout=10))

    def test_terminate_tree_tolerates_processes_that_already_died(self):
        proc = plat.popen_group([sys.executable, "-c", "pass"])
        proc.wait()
        plat.terminate_tree(proc)
        plat.terminate_tree(2 ** 30)

    @unittest.skipIf(IS_WINDOWS, "Windows always kills the tree at once")
    def test_terminate_tree_escalates_to_sigkill_after_the_grace_period(self):
        ready = os.path.join(self.tmp, "ready")
        code = (
            "import signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "open(%r, 'w').close()\n"
            "time.sleep(60)" % ready
        )
        proc = plat.popen_group([sys.executable, "-c", code])
        self.addCleanup(plat.terminate_tree, proc, 1)
        self.assertTrue(wait_until(lambda: os.path.exists(ready), timeout=20))
        started = time.monotonic()
        plat.terminate_tree(proc, grace_seconds=1)
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertGreaterEqual(time.monotonic() - started, 0.9)

    @unittest.skipIf(IS_WINDOWS, "Windows has no process groups")
    def test_terminate_tree_signals_a_process_that_leads_no_group_alone(self):
        proc = subprocess.Popen(SLEEP)
        self.addCleanup(plat.terminate_tree, proc, 1)
        self.assertEqual(os.getpgid(proc.pid), os.getpgrp())
        plat.terminate_tree(proc, grace_seconds=5)
        self.assertEqual(proc.returncode, -signal.SIGTERM)
        self.assertTrue(plat.pid_alive(os.getpid()))

    def test_terminate_tree_on_windows_runs_taskkill(self):
        proc = types.SimpleNamespace(pid=4321, wait=mock.Mock())
        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(plat.subprocess, "run") as run:
            plat.terminate_tree(proc)
            plat.terminate_tree(99)
        self.assertEqual(run.call_args_list[0][0][0], ["taskkill", "/T", "/F", "/PID", "4321"])
        self.assertEqual(run.call_args_list[1][0][0], ["taskkill", "/T", "/F", "/PID", "99"])
        proc.wait.assert_called_once()

    def test_terminate_tree_ignores_nonpositive_pids(self):
        for windows in (False, True):
            proc = types.SimpleNamespace(pid=0, wait=mock.Mock())
            with self.subTest(windows=windows), mock.patch.object(plat, "IS_WINDOWS", windows):
                with mock.patch.object(plat, "_terminate_group") as group, mock.patch.object(
                    plat.subprocess, "run"
                ) as run:
                    for target in (0, -1, proc):
                        plat.terminate_tree(target)
                    group.assert_not_called()
                    run.assert_not_called()
                    proc.wait.assert_not_called()

    def test_hangup_signal(self):
        self.assertEqual(plat.hangup_signal(), getattr(signal, "SIGHUP", None))
        with mock.patch.object(plat, "signal", types.SimpleNamespace()):
            self.assertIsNone(plat.hangup_signal())


class LinkTests(OrquestaTestCase):
    def make_target(self):
        target = os.path.join(self.tmp, "target")
        write_file(os.path.join(target, "sub", "file.txt"), "content")
        return target

    def test_a_link_is_created_detected_read_and_removed_without_touching_its_target(self):
        target = self.make_target()
        link = os.path.join(self.tmp, "link")
        plat.link_dir(target, link)
        self.assertTrue(plat.is_dir_link(link))
        self.assertFalse(plat.is_dir_link(target))
        self.assertFalse(plat.is_dir_link(os.path.join(self.tmp, "missing")))
        read = plat.read_dir_link(link)
        self.assertTrue(plat.same_path(read, target), read)
        self.assertFalse(read.startswith("\\\\?\\"), read)
        with open(os.path.join(link, "sub", "file.txt"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "content")
        plat.remove_dir_link(link)
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(os.path.isfile(os.path.join(target, "sub", "file.txt")))

    def test_a_relative_target_is_relative_to_the_directory_of_the_link(self):
        target = self.make_target()
        link = os.path.join(self.tmp, "relative-link")
        plat.link_dir("target", link)
        self.assertTrue(plat.is_dir_link(link))
        self.assertTrue(plat.same_path(plat.read_dir_link(link), target))
        self.assertTrue(os.path.isfile(os.path.join(link, "sub", "file.txt")))
        plat.remove_dir_link(link)
        self.assertTrue(os.path.isdir(target))

    @unittest.skipIf(IS_WINDOWS, "a relative symlink needs privileges on Windows")
    def test_read_dir_link_makes_a_relative_symlink_absolute(self):
        target = self.make_target()
        os.makedirs(os.path.join(self.tmp, "links"))
        link = os.path.join(self.tmp, "links", "link")
        os.symlink(os.path.join("..", "target"), link)
        self.assertEqual(plat.read_dir_link(link), target)

    def test_a_link_whose_target_is_gone_is_still_a_link_and_can_be_removed(self):
        target = self.make_target()
        link = os.path.join(self.tmp, "link")
        plat.link_dir(target, link)
        shutil.rmtree(target)
        self.assertTrue(plat.is_dir_link(link))
        plat.remove_dir_link(link)
        self.assertFalse(os.path.lexists(link))

    def test_remove_dir_link_refuses_anything_that_is_not_a_link(self):
        target = self.make_target()
        file = write_file(os.path.join(self.tmp, "file.txt"), "x")
        for path in (target, file, os.path.join(self.tmp, "missing")):
            with self.subTest(path=path):
                with self.assertRaises(OSError):
                    plat.remove_dir_link(path)
        self.assertTrue(os.path.isfile(os.path.join(target, "sub", "file.txt")))
        self.assertTrue(os.path.isfile(file))

    def test_remove_dir_link_on_windows_uses_rmdir_for_junctions_and_unlink_for_symlinks(self):
        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(
            plat, "is_dir_link", return_value=True
        ), mock.patch.object(plat.os, "rmdir") as rmdir, mock.patch.object(plat.os, "unlink") as unlink:
            with mock.patch.object(plat.os.path, "islink", return_value=False):
                plat.remove_dir_link("junction")
            rmdir.assert_called_once_with("junction")
            unlink.assert_not_called()
            with mock.patch.object(plat.os.path, "islink", return_value=True):
                plat.remove_dir_link("symlink")
            unlink.assert_called_once_with("symlink")

    def test_is_dir_link_on_windows_recognizes_junctions_by_their_reparse_tag(self):
        directory = stat.S_IFDIR | 0o755
        junction = types.SimpleNamespace(st_mode=directory, st_reparse_tag=plat.IO_REPARSE_TAG_MOUNT_POINT)
        symlink = types.SimpleNamespace(st_mode=directory, st_reparse_tag=0xA000000C)
        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(
            plat.os.path, "isjunction", None, create=True
        ):
            with mock.patch.object(plat.os, "lstat", return_value=junction):
                self.assertTrue(plat.is_dir_link(self.tmp))
            with mock.patch.object(plat.os, "lstat", return_value=symlink):
                self.assertFalse(plat.is_dir_link(self.tmp))
            with mock.patch.object(plat.os, "lstat", side_effect=FileNotFoundError):
                self.assertFalse(plat.is_dir_link(self.tmp))

    def test_read_dir_link_strips_the_extended_length_prefix(self):
        cases = {
            "\\\\?\\C:\\work\\repo": "C:\\work\\repo",
            "\\??\\C:\\work\\repo": "C:\\work\\repo",
            "\\\\?\\UNC\\server\\share\\repo": "\\\\server\\share\\repo",
            "C:\\work\\repo": "C:\\work\\repo",
        }
        with mock.patch.object(plat.os.path, "isabs", ntpath.isabs):
            for stored, expected in cases.items():
                with self.subTest(stored=stored), mock.patch.object(plat.os, "readlink", return_value=stored):
                    self.assertEqual(plat.read_dir_link("link"), expected)


LSOF_OUTPUT = b"p100\nfcwd\nn/a/b\np200\nfcwd\nn/a/b/c\np300\nfcwd\nn/a/bc\np400\nfcwd\nn/z\n"


class InUseTests(OrquestaTestCase):
    def make_dir(self):
        directory = os.path.join(self.tmp, "work")
        write_file(os.path.join(directory, "sub", "file.txt"), "x")
        return directory

    def start_child_in(self, directory, command=READY_THEN_SLEEP):
        # on Windows, Popen returns before the child opens its working directory
        child = subprocess.Popen(command, cwd=directory, stdout=subprocess.PIPE)
        self.addCleanup(plat.terminate_tree, child, 1)
        self.addCleanup(child.stdout.close)
        self.assertEqual(child.stdout.readline().strip(), b"ready")
        return child

    def test_processes_using_is_none_on_windows(self):
        with mock.patch.object(plat, "IS_WINDOWS", True):
            self.assertIsNone(plat.processes_using(self.tmp))

    @unittest.skipIf(IS_WINDOWS, "lsof reports POSIX paths")
    def test_processes_using_reads_the_pids_inside_the_directory(self):
        completed = subprocess.CompletedProcess([], 0, stdout=LSOF_OUTPUT, stderr=b"")
        with mock.patch.object(plat, "IS_WINDOWS", False), mock.patch.object(
            plat.subprocess, "run", return_value=completed
        ) as run:
            self.assertEqual(plat.processes_using("/a/b"), [100, 200])
            self.assertTrue(plat.in_use("/a/b"))
            self.assertFalse(plat.in_use("/nobody"))
        self.assertEqual(run.call_args_list[0][0][0], ["lsof", "-a", "-d", "cwd", "-Fpn"])

    def test_processes_using_is_none_without_lsof_or_without_output(self):
        with mock.patch.object(plat, "IS_WINDOWS", False):
            with mock.patch.object(plat.subprocess, "run", side_effect=FileNotFoundError), \
                    mock.patch.object(plat.os, "listdir", side_effect=FileNotFoundError):
                self.assertIsNone(plat.processes_using(self.tmp))
                self.assertIsNone(plat.in_use(self.tmp))
            empty = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"")
            with mock.patch.object(plat.subprocess, "run", return_value=empty):
                self.assertIsNone(plat.processes_using(self.tmp))
                self.assertIsNone(plat.in_use(self.tmp))

    @unittest.skipIf(IS_WINDOWS, "/proc reports POSIX paths")
    def test_linux_without_lsof_reads_proc_once_for_multiple_worktrees(self):
        entries = {"100": "/a/b/nested", "200": "/a/bc", "300": PermissionError()}

        def cwd(path):
            result = entries[path.split("/")[2]]
            if isinstance(result, OSError):
                raise result
            return result

        with mock.patch.object(plat, "IS_WINDOWS", False), mock.patch.object(plat.sys, "platform", "linux"), \
                mock.patch.object(plat.subprocess, "run", side_effect=FileNotFoundError), \
                mock.patch.object(plat.os, "listdir", return_value=list(entries) + ["self"]) as ls, \
                mock.patch.object(plat.os, "readlink", side_effect=cwd):
            self.assertEqual(plat.processes_using_many(["/a/b", "/a/bc", "/other"]),
                             {"/a/b": [100], "/a/bc": [200], "/other": []})
        ls.assert_called_once_with("/proc")

    @unittest.skipIf(IS_WINDOWS or shutil.which("lsof") is None, "needs lsof")
    def test_in_use_with_lsof(self):
        directory = self.make_dir()
        inner = os.path.join(directory, "sub")
        self.assertFalse(plat.in_use(directory))
        child = self.start_child_in(inner)
        self.assertIn(child.pid, plat.processes_using(directory))
        self.assertTrue(plat.in_use(directory))
        self.assertFalse(plat.in_use(os.path.join(self.tmp, "elsewhere")))
        plat.terminate_tree(child, 5)
        self.assertTrue(wait_until(lambda: plat.in_use(directory) is False, timeout=10))

    @unittest.skipUnless(IS_WINDOWS, "the rename probe is the real check on Windows")
    def test_in_use_on_windows_with_a_child_inside_the_directory(self):
        directory = self.make_dir()
        self.assertFalse(plat.in_use(directory))
        child = self.start_child_in(directory)
        self.assertTrue(plat.in_use(directory))
        self.assertTrue(os.path.isfile(os.path.join(directory, "sub", "file.txt")))
        plat.terminate_tree(child, 5)
        self.assertTrue(wait_until(lambda: plat.in_use(directory) is False, timeout=10))

    @unittest.skipUnless(IS_WINDOWS, "Git Bash runs only on Windows")
    def test_in_use_on_windows_with_git_bash_inside_the_directory(self):
        bash = git_bash()
        if bash is None:
            self.skipTest("needs Git Bash")
        directory = self.make_dir()
        self.start_child_in(directory, [bash, "-c", "echo ready; sleep 60"])
        self.assertTrue(plat.in_use(directory))

    def test_the_rename_probe_gives_the_directory_back_under_its_own_name(self):
        directory = self.make_dir()
        with mock.patch.object(plat, "IS_WINDOWS", True):
            self.assertFalse(plat.in_use(directory))
        self.assertTrue(os.path.isfile(os.path.join(directory, "sub", "file.txt")))
        self.assertFalse([name for name in os.listdir(self.tmp) if "probe" in name])

    def test_the_rename_probe_reports_in_use_when_windows_refuses_the_rename(self):
        directory = self.make_dir()
        sharing = OSError(errno.EIO, "sharing violation")
        sharing.winerror = 32
        denied = OSError(errno.EIO, "access denied")
        denied.winerror = 5
        for error in (PermissionError(errno.EACCES, "denied"), sharing, denied):
            with self.subTest(error=error):
                with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(
                    plat.os, "rename", side_effect=error
                ) as rename:
                    self.assertTrue(plat.in_use(directory))
                self.assertEqual(rename.call_count, 1)

    def test_the_rename_probe_is_not_in_use_for_a_missing_directory_and_raises_other_errors(self):
        with mock.patch.object(plat, "IS_WINDOWS", True):
            self.assertFalse(plat.in_use(os.path.join(self.tmp, "missing")))
            with mock.patch.object(plat.os, "rename", side_effect=OSError(errno.EIO, "io error")):
                with self.assertRaises(OSError):
                    plat.in_use(self.make_dir())

    def test_the_rename_probe_retries_giving_the_name_back_and_then_reports_both_paths(self):
        directory = self.make_dir()
        real_rename = os.rename
        calls = []

        def rename(source, destination):
            calls.append((source, destination))
            if len(calls) == 1:
                return real_rename(source, destination)
            raise PermissionError(errno.EACCES, "denied")

        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(plat.os, "rename", rename):
            with mock.patch.object(plat.time, "sleep") as sleep:
                with self.assertRaises(OSError) as raised:
                    plat.in_use(directory)
        probe = calls[0][1]
        real_rename(probe, directory)
        self.assertEqual(len(calls), 2 + plat.PROBE_RESTORE_RETRIES)
        self.assertEqual(sleep.call_count, plat.PROBE_RESTORE_RETRIES)
        self.assertIn(directory, str(raised.exception))
        self.assertIn(probe, str(raised.exception))

    def test_the_rename_probe_recovers_when_a_retry_works(self):
        directory = self.make_dir()
        real_rename = os.rename
        calls = []

        def rename(source, destination):
            calls.append((source, destination))
            if len(calls) in (2, 3):
                raise PermissionError(errno.EACCES, "denied")
            return real_rename(source, destination)

        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(plat.os, "rename", rename):
            with mock.patch.object(plat.time, "sleep"):
                self.assertFalse(plat.in_use(directory))
        self.assertEqual(len(calls), 4)
        self.assertTrue(os.path.isfile(os.path.join(directory, "sub", "file.txt")))

    def test_the_rename_probe_restores_the_directory_after_an_interrupt(self):
        directory = self.make_dir()
        real_rename = os.rename
        for interruption in (1, 2):
            calls = []

            def rename(source, destination):
                calls.append((source, destination))
                if len(calls) == 2 and interruption == 2:
                    raise KeyboardInterrupt
                real_rename(source, destination)
                if len(calls) == 1 and interruption == 1:
                    raise KeyboardInterrupt

            with self.subTest(interruption=interruption), mock.patch.object(plat.os, "rename", rename):
                with self.assertRaises(KeyboardInterrupt):
                    plat._rename_probe(directory)
                self.assertTrue(os.path.isfile(os.path.join(directory, "sub", "file.txt")))
                self.assertFalse(os.path.exists(calls[0][1]))

    def test_an_interrupted_probe_names_both_paths_if_recovery_fails(self):
        directory = self.make_dir()
        real_rename = os.rename
        for failure in (PermissionError(errno.EACCES, "denied"), KeyboardInterrupt()):
            probe = []

            def rename(source, destination):
                if not probe:
                    real_rename(source, destination)
                    probe.append(destination)
                    raise KeyboardInterrupt
                raise failure

            with self.subTest(failure=type(failure)), mock.patch.object(plat.os, "rename", rename):
                with mock.patch.object(plat.time, "sleep"), self.assertRaises(plat.WorktreeRestoreError) as raised:
                    plat._rename_probe(directory)
                real_rename(probe[0], directory)
                self.assertIn(directory, str(raised.exception))
                self.assertIn(probe[0], str(raised.exception))


class FakeKey:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False


class FakeRegistry:
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_WRITE = 2
    REG_SZ = 1
    REG_EXPAND_SZ = 2
    REG_DWORD = 4

    def __init__(self):
        self.keys = {}
        self.opened = []

    def CreateKeyEx(self, root, subkey, reserved, access):
        self.opened.append((root, subkey))
        return FakeKey(self.keys.setdefault(subkey, {}))

    def OpenKey(self, root, subkey, reserved, access):
        self.opened.append((root, subkey))
        if subkey not in self.keys:
            raise FileNotFoundError(subkey)
        return FakeKey(self.keys[subkey])

    def QueryValueEx(self, key, name):
        if name not in key.values:
            raise FileNotFoundError(name)
        return key.values[name]

    def SetValueEx(self, key, name, reserved, kind, value):
        key.values[name] = (value, kind)


class UserPathLogicTests(OrquestaTestCase):
    TEST_KEY = "Software\\OrquestaTest\\Environment"

    def setUp(self):
        super().setUp()
        self.registry = FakeRegistry()
        self.start(mock.patch.object(plat, "IS_WINDOWS", True))
        self.start(mock.patch.dict(sys.modules, {"winreg": self.registry}))
        self.environ = self.start(mock.patch.dict(os.environ, {"ORQUESTA_TEST_REGISTRY_KEY": self.TEST_KEY}))
        self.broadcast = self.start(mock.patch.object(plat, "_broadcast_environment_change"))

    def start(self, patcher):
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def stored(self, key=None):
        return self.registry.keys[key or self.TEST_KEY]["Path"]

    def seed(self, value, kind):
        self.registry.keys.setdefault(self.TEST_KEY, {})["Path"] = (value, kind)

    def test_add_creates_the_value_as_expandable_and_does_not_duplicate(self):
        self.assertTrue(plat.user_path_add("D:\\Tools\\bin"))
        self.assertFalse(plat.user_path_add("D:\\Tools\\bin"))
        self.assertEqual(self.stored(), ("D:\\Tools\\bin", FakeRegistry.REG_EXPAND_SZ))

    def test_add_appends_at_the_end_and_keeps_the_type_of_the_value(self):
        self.seed("C:\\Existing;%USERPROFILE%\\bin", FakeRegistry.REG_SZ)
        self.assertTrue(plat.user_path_add("D:\\Tools\\bin"))
        self.assertEqual(self.stored(), ("C:\\Existing;%USERPROFILE%\\bin;D:\\Tools\\bin", FakeRegistry.REG_SZ))

    def test_add_does_not_double_a_trailing_separator(self):
        self.seed("C:\\Existing;", FakeRegistry.REG_EXPAND_SZ)
        self.assertTrue(plat.user_path_add("D:\\Tools\\bin"))
        self.assertEqual(self.stored()[0], "C:\\Existing;D:\\Tools\\bin")

    def test_entries_are_compared_without_case_and_trailing_slashes(self):
        self.seed("C:\\Existing;d:\\tools\\BIN\\", FakeRegistry.REG_EXPAND_SZ)
        self.assertFalse(plat.user_path_add("D:\\Tools\\bin"))
        self.assertFalse(plat.user_path_add("D:/Tools/bin/"))
        self.assertEqual(self.stored()[0], "C:\\Existing;d:\\tools\\BIN\\")
        self.assertTrue(plat.user_path_remove("D:\\TOOLS\\bin"))
        self.assertEqual(self.stored()[0], "C:\\Existing")

    def test_remove_only_drops_the_matching_entries(self):
        self.seed("C:\\One;D:\\Tools\\bin;;C:\\Two", FakeRegistry.REG_SZ)
        self.assertTrue(plat.user_path_remove("D:\\Tools\\bin"))
        self.assertEqual(self.stored(), ("C:\\One;;C:\\Two", FakeRegistry.REG_SZ))
        self.assertFalse(plat.user_path_remove("D:\\Tools\\bin"))

    def test_remove_without_a_value_changes_nothing(self):
        self.registry.keys[self.TEST_KEY] = {}
        self.assertFalse(plat.user_path_remove("D:\\Tools\\bin"))
        self.assertNotIn("Path", self.registry.keys[self.TEST_KEY])

    def test_remove_does_not_create_a_missing_key(self):
        self.assertFalse(plat.user_path_remove("D:\\Tools\\bin"))
        self.assertNotIn(self.TEST_KEY, self.registry.keys)
        self.broadcast.assert_not_called()

    def test_user_path_preview_only_reports_actual_changes(self):
        directory = r"D:\Tools\bin"
        self.assertTrue(plat.user_path_add(directory, dry_run=True))
        self.assertFalse(plat.user_path_remove(directory, dry_run=True))
        self.assertNotIn(self.TEST_KEY, self.registry.keys)
        self.seed('C:\\Existing;"D:/Tools/bin/"', FakeRegistry.REG_EXPAND_SZ)
        original = self.stored()
        self.assertFalse(plat.user_path_add(directory, dry_run=True))
        self.assertTrue(plat.user_path_remove(directory, dry_run=True))
        self.assertEqual(self.stored(), original)
        self.broadcast.assert_not_called()

    def test_a_value_of_another_type_is_left_alone(self):
        self.seed("whatever", FakeRegistry.REG_DWORD)
        self.assertFalse(plat.user_path_add("D:\\Tools\\bin"))
        self.assertFalse(plat.user_path_remove("whatever"))
        self.assertEqual(self.stored(), ("whatever", FakeRegistry.REG_DWORD))

    def test_with_the_test_key_it_writes_there_and_does_not_broadcast(self):
        self.assertTrue(plat.user_path_add("D:\\Tools\\bin"))
        self.assertEqual(self.registry.opened, [("HKCU", self.TEST_KEY)])
        self.broadcast.assert_not_called()

    def test_without_the_test_key_it_edits_the_user_environment_and_broadcasts_the_change(self):
        del os.environ["ORQUESTA_TEST_REGISTRY_KEY"]
        self.assertTrue(plat.user_path_add("D:\\Tools\\bin"))
        self.assertFalse(plat.user_path_add("D:\\Tools\\bin"))
        self.assertEqual(self.registry.opened, [("HKCU", "Environment"), ("HKCU", "Environment")])
        self.broadcast.assert_called_once_with()
        self.assertTrue(plat.user_path_remove("D:\\Tools\\bin"))
        self.assertEqual(self.broadcast.call_count, 2)

    def test_on_posix_it_does_nothing(self):
        with mock.patch.object(plat, "IS_WINDOWS", False):
            self.assertFalse(plat.user_path_add("/opt/bin"))
            self.assertFalse(plat.user_path_remove("/opt/bin"))
        self.assertEqual(self.registry.opened, [])
        self.broadcast.assert_not_called()


@unittest.skipUnless(IS_WINDOWS, "the registry exists only on Windows")
class WindowsUserPathTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        import winreg

        self.winreg = winreg
        self.key = "Software\\OrquestaTest-" + uuid.uuid4().hex
        self.addCleanup(self.delete_key)
        patcher = mock.patch.dict(os.environ, {"ORQUESTA_TEST_REGISTRY_KEY": self.key})
        patcher.start()
        self.addCleanup(patcher.stop)

    def delete_key(self):
        try:
            self.winreg.DeleteKey(self.winreg.HKEY_CURRENT_USER, self.key)
        except FileNotFoundError:
            pass

    def read(self):
        with self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER, self.key) as handle:
            return self.winreg.QueryValueEx(handle, "Path")

    def write(self, value, kind):
        with self.winreg.CreateKeyEx(self.winreg.HKEY_CURRENT_USER, self.key, 0, self.winreg.KEY_WRITE) as handle:
            self.winreg.SetValueEx(handle, "Path", 0, kind, value)

    def test_adding_twice_does_not_duplicate_and_removing_removes(self):
        directory = os.path.join(self.tmp, "tools", "bin")
        self.assertTrue(plat.user_path_add(directory))
        self.assertFalse(plat.user_path_add(directory))
        self.assertFalse(plat.user_path_add(directory.upper() + "\\"))
        value, kind = self.read()
        self.assertEqual(value.split(";"), [directory])
        self.assertEqual(kind, self.winreg.REG_EXPAND_SZ)
        self.assertTrue(plat.user_path_remove(directory))
        self.assertFalse(plat.user_path_remove(directory))
        self.assertEqual(self.read()[0], "")

    def test_removing_from_a_missing_key_does_not_create_it(self):
        self.assertFalse(plat.user_path_remove(os.path.join(self.tmp, "bin")))
        with self.assertRaises(FileNotFoundError):
            self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER, self.key)

    def test_the_type_and_the_other_entries_are_kept(self):
        directory = os.path.join(self.tmp, "tools", "bin")
        self.write("C:\\Existing;D:\\Other\\", self.winreg.REG_SZ)
        self.assertTrue(plat.user_path_add(directory))
        self.assertEqual(self.read(), ("C:\\Existing;D:\\Other\\;" + directory, self.winreg.REG_SZ))
        self.assertTrue(plat.user_path_remove(directory))
        self.assertEqual(self.read(), ("C:\\Existing;D:\\Other\\", self.winreg.REG_SZ))


class ExecChildTests(OrquestaTestCase):
    @unittest.skipIf(IS_WINDOWS, "Windows has no exec")
    def test_exec_child_replaces_the_process_and_keeps_its_buffered_output(self):
        child = "import os, sys; print(os.getcwd(), os.environ['EXEC_CHILD']); sys.exit(7)"
        code = (
            "import os, sys\n"
            "sys.path.insert(0, %r)\n"
            "import orquesta_platform\n"
            "sys.stdout.write('before ')\n"
            "orquesta_platform.exec_child([sys.executable, '-c', %r], cwd=%r, env=dict(os.environ, EXEC_CHILD='1'))\n"
            "print('not reached')\n" % (LIB, child, self.tmp)
        )
        completed = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, env=self.env, encoding="utf-8", timeout=30
        )
        self.assertEqual(completed.returncode, 7, completed.stderr)
        self.assertEqual(completed.stdout, "before %s 1\n" % self.tmp)

    @unittest.skipIf(IS_WINDOWS, "Windows has no exec")
    def test_exec_child_without_env_inherits_the_environment(self):
        child = "import os; print(os.environ['ORQUESTA_DATA'])"
        code = (
            "import sys\n"
            "sys.path.insert(0, %r)\n"
            "import orquesta_platform\n"
            "orquesta_platform.exec_child([sys.executable, '-c', %r])\n" % (LIB, child)
        )
        completed = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, env=self.env, encoding="utf-8", timeout=30
        )
        self.assertEqual(completed.stdout.strip(), self.env["ORQUESTA_DATA"])

    def test_exec_child_on_windows_returns_the_exit_code_of_the_child(self):
        with mock.patch.object(plat, "IS_WINDOWS", True):
            code = plat.exec_child([sys.executable, "-c", "import sys; sys.exit(7)"], cwd=self.tmp, env=self.env)
        self.assertEqual(code, 7)

    def test_exec_child_on_windows_ignores_sigint_only_while_it_waits(self):
        seen = []

        def call(args, **kwargs):
            seen.append(signal.getsignal(signal.SIGINT))
            return 5

        before = signal.getsignal(signal.SIGINT)
        with mock.patch.object(plat, "IS_WINDOWS", True), mock.patch.object(plat.subprocess, "call", call):
            self.assertEqual(plat.exec_child(["child"]), 5)
        self.assertEqual(seen, [signal.SIG_IGN])
        self.assertEqual(signal.getsignal(signal.SIGINT), before)


if __name__ == "__main__":
    unittest.main()
