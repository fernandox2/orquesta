import io
import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock, skipIf, skipUnless

from support import IS_WINDOWS, OrquestaTestCase, wait_until, write_file

import cmd_clean
from cmd_clean import preparar_rutas_de_estado
from orquesta_platform import WorktreeRestoreError, popen_group, terminate_tree, which
from orquesta_registro import RAZON_DE_BLOQUEO
from orquesta_transcripciones import project_slug


class CleanTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "main checkout")))
        self.origin = Path(str(self.repo) + ".origin.git")
        self.trees = Path(self.tmp) / "linked worktrees"
        self.trees.mkdir()
        self.state = Path(self.tmp) / "cleanup state"
        self.state.mkdir()
        self.env["TMPDIR"] = str(self.state)
        self.env["ORQUESTA_PYTHON"] = sys.executable
        self.prs = Path(write_file(Path(self.tmp) / "merged.json", "[]"))
        self.open_prs = Path(write_file(Path(self.tmp) / "open.json", "[]"))
        self.fake("gh", f"""
            from pathlib import Path
            state = ARGV[ARGV.index("--state") + 1]
            if state == "merged" and os.environ.get("ORQUESTA_TEST_MERGED_FAIL"):
                sys.exit(1)
            if state == "open" and os.environ.get("ORQUESTA_TEST_OPEN_FAIL"):
                sys.exit(1)
            path = {str(self.prs)!r} if state == "merged" else {str(self.open_prs)!r}
            print(Path(path).read_text(encoding="utf-8"))
            """)
        self.fake("docker", """
            if ARGV[0] == "ps":
                print("fake-container")
            if ARGV[:2] == ["volume", "ls"]:
                print("fake-volume")
            """)
        self.fake("lsof", f"""
            if not os.environ.get("ORQUESTA_TEST_USAGE_UNKNOWN"):
                print("p1")
                print("n" + {str(self.repo)!r})
                if os.environ.get("ORQUESTA_TEST_BUSY"):
                    print("p2")
                    print("n" + os.environ["ORQUESTA_TEST_BUSY"])
            """)

    def clean(self, *args, cwd=None, status=0):
        result = self.run_orquesta("clean", *args, cwd=cwd or self.repo)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result

    def commit(self, cwd, label):
        write_file(cwd / (label + ".txt"), label + "\n")
        self.git("add", "--", label + ".txt", cwd=cwd)
        self.git("commit", "-qm", label, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def worktree(self, name, merged=False, commit=True, branch=None):
        branch = branch or name.replace(" ", "-")
        path = self.trees / name
        if self.branch_exists(branch):
            self.git("worktree", "add", "-q", str(path), branch, cwd=self.repo)
        else:
            self.git("worktree", "add", "-qb", branch, str(path), "main", cwd=self.repo)
        if commit:
            self.commit(path, branch.replace("/", "-"))
        if merged:
            self.mark_merged(branch)
        return path

    def mark_merged(self, name, sha=None):
        sha = sha or self.git("rev-parse", "refs/heads/" + name, cwd=self.repo)
        entries = json.loads(self.prs.read_text(encoding="utf-8"))
        entries.append({"headRefName": name, "headRefOid": sha})
        write_file(self.prs, json.dumps(entries))

    def branch_exists(self, name, remote=False):
        directory = self.origin if remote else self.repo
        return bool(self.git("show-ref", "--verify", "refs/heads/" + name, cwd=directory, check=False))

    def merge_into_main(self, branch):
        self.git("merge", "-q", "--no-ff", branch, "-m", "merge " + branch, cwd=self.repo)
        self.git("push", "-q", "origin", "main", cwd=self.repo)

    def docker_calls(self):
        return [call["argv"] for call in self.fake_calls("docker")]

    def lock_worktree(self, path, reason=None):
        args = ["--reason", reason] if reason is not None else []
        self.git("worktree", "lock", *args, str(path), cwd=self.repo)

    def lock_as_session(self, path, pid):
        self.lock_worktree(path, f"claude session fixture (pid {pid} start Mon Jan 1 00:00:00 2026)")

    def is_locked(self, path):
        listing = self.git("worktree", "list", "--porcelain", "-z", cwd=self.repo)
        return any(
            fields[0] == "worktree " + path.as_posix()
            and any(field == "locked" or field.startswith("locked ") for field in fields)
            for fields in (block.split("\0") for block in listing.split("\0\0"))
        )

    def apart(self, name, reason=RAZON_DE_BLOQUEO):
        path = self.trees / (name + "--codex")
        self.git("worktree", "add", "-q", "--detach", str(path), "main", cwd=self.repo)
        self.lock_worktree(path, reason)
        return path

    def codex_pid(self, path, pid):
        git_dir = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path))
        write_file(git_dir / "orquesta" / "codex.pid", f"{pid}\n")

    def child(self, cwd):
        marker = Path(self.tmp) / "child-ready"
        proc = popen_group([
            sys.executable, "-c",
            "from pathlib import Path; import sys, time; Path(sys.argv[1]).touch(); time.sleep(120)", str(marker),
        ], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop_child, proc)
        self.assertTrue(wait_until(marker.is_file))
        return proc

    def stop_child(self, proc):
        if proc.poll() is None:
            terminate_tree(proc)
        proc.wait(timeout=10)

    def state_paths(self):
        with self.patched_environ():
            return preparar_rutas_de_estado(str(self.repo))

    def test_merged_from_another_worktree_removes_only_its_docker_resources(self):
        merged = self.worktree("merged task", merged=True)
        self.merge_into_main("merged-task")
        opened = self.worktree("open")
        result = self.clean(cwd=opened)
        self.assertFalse(merged.exists())
        self.assertFalse(self.branch_exists("merged-task"))
        self.assertTrue(opened.is_dir())
        self.assertTrue((self.repo / ".git").is_dir())
        self.assertIn(f"Removed worktree {merged.as_posix()} (branch merged-task)", result.stdout)
        self.assertEqual(self.docker_calls(), [
            ["info"], ["ps", "-aq", "--filter", "label=orquesta.worktree=merged task"],
            ["rm", "-f", "fake-container"], ["volume", "ls", "-q", "--filter", "label=orquesta.worktree=merged task"],
            ["volume", "rm", "fake-volume"],
        ])

    def test_squash_merge(self):
        merged = self.worktree("squash", merged=True)
        self.commit(self.repo, "squashed-in-main")
        self.git("push", "-q", "origin", "main", cwd=self.repo)
        self.clean()
        self.assertFalse(merged.exists())
        self.assertFalse(self.branch_exists("squash"))

    def test_open_and_new_without_pr_even_if_contained(self):
        opened = self.worktree("open")
        new = self.worktree("new", commit=False)
        result = self.clean()
        self.assertIn("2 worktrees with open work", result.stdout)
        for path in (opened, new):
            self.assertTrue(path.exists())
            self.assertTrue(self.branch_exists(path.name))
        self.assertEqual(self.docker_calls(), [])

    def test_dirty_merged_worktree(self):
        merged = self.worktree("dirty", merged=True)
        write_file(merged / "untracked.txt", "keep\n")
        result = self.clean("--quiet")
        self.assertTrue(merged.is_dir())
        self.assertTrue(self.branch_exists("dirty"))
        self.assertIn("merged but has uncommitted changes", result.stdout)
        self.assertEqual(self.docker_calls(), [])

    @skipIf(IS_WINDOWS, "POSIX lsof use and unknown-use results")
    def test_busy_and_unknown_posix_worktrees(self):
        busy = self.worktree("busy", merged=True)
        self.env["ORQUESTA_TEST_BUSY"] = str(busy / "nested")
        result = self.clean()
        self.assertIn(f"merged but in use: {busy} (branch busy)", result.stdout)
        self.assertTrue(busy.is_dir())
        self.assertTrue(self.branch_exists("busy"))
        second = self.worktree("unknown", merged=True)
        self.env["ORQUESTA_TEST_USAGE_UNKNOWN"] = "1"
        result = self.clean()
        self.assertEqual(result.stdout.count("Could not determine worktree use"), 1)
        self.assertTrue(busy.is_dir())
        self.assertTrue(second.is_dir())
        self.assertEqual(self.docker_calls(), [])
        self.assertEqual(len(self.fake_calls("lsof")), 2)

    def test_local_branches_with_and_without_ancestry_and_protection(self):
        own = self.worktree("unique")
        self.git("worktree", "remove", str(own), cwd=self.repo)
        self.git("branch", "contained", "main", cwd=self.repo)
        protected = self.worktree("develop", merged=True)
        for branch in ("master", "staging"):
            self.git("branch", branch, "main", cwd=self.repo)
        self.clean()
        self.assertFalse(self.branch_exists("contained"))
        self.assertTrue(protected.is_dir())
        for name in ("unique", "main", "master", "develop", "staging"):
            self.assertTrue(self.branch_exists(name), name)

    def test_dry_run_worktree_branch_and_stale_lock(self):
        merged = self.worktree("dry-run", merged=True)
        self.lock_as_session(merged, 2147483647)
        self.git("branch", "contained", "main", cwd=self.repo)
        result = self.clean("--dry-run")
        self.assertTrue(merged.is_dir())
        self.assertTrue(self.is_locked(merged))
        self.assertTrue(self.branch_exists("dry-run"))
        self.assertTrue(self.branch_exists("contained"))
        if IS_WINDOWS:
            self.assertIn("Could not determine worktree use", result.stdout)
            self.assertNotIn("Would remove worktree", result.stdout)
        else:
            self.assertIn(f"Would remove worktree {merged.as_posix()} (branch dry-run)", result.stdout)
        self.assertIn("Would remove branch contained", result.stdout)
        self.assertIn(f"Dry run: {0 if IS_WINDOWS else 1} worktrees, 1 local branches", result.stdout)
        self.assertEqual(self.docker_calls(), [])
        self.assertFalse(self.state_paths()[1].exists())

    def test_github_failure_uses_gone_upstream_plus_ancestry(self):
        self.env["ORQUESTA_TEST_MERGED_FAIL"] = "1"
        gone = self.worktree("gone")
        self.git("push", "-qu", "origin", "gone", cwd=gone)
        self.merge_into_main("gone")
        self.git("push", "-q", "origin", "--delete", "gone", cwd=self.repo)
        other = self.worktree("no-upstream", commit=False)
        result = self.clean()
        self.assertIn("Could not query GitHub", result.stdout)
        self.assertFalse(gone.exists())
        self.assertFalse(self.branch_exists("gone"))
        self.assertTrue(other.exists())
        self.assertTrue(self.branch_exists("no-upstream"))

    def test_remote_merge_uses_upstream_name_and_accepts_ancestor_of_pr_tip(self):
        queued = self.worktree("local-name")
        self.git("push", "-qu", "origin", "local-name:upstream-name", cwd=queued)
        tip = self.git("rev-parse", "HEAD", cwd=queued)
        newer = self.git("commit-tree", "-p", tip, "-m", "newer PR tip", f"{tip}^{{tree}}", cwd=queued)
        self.mark_merged("upstream-name", newer)
        advanced = self.worktree("advanced", merged=True)
        self.commit(advanced, "after-merge")
        self.clean()
        self.assertFalse(queued.exists())
        self.assertFalse(self.branch_exists("local-name"))
        self.assertTrue(advanced.exists())
        self.assertTrue(self.branch_exists("advanced"))

    def test_fast_forwards_main_checkout(self):
        other = Path(self.tmp) / "other clone"
        self.git("clone", "-q", str(self.origin), str(other), cwd=self.repo)
        latest = self.commit(other, "pushed-by-other")
        self.git("push", "-q", "origin", "main", cwd=other)
        result = self.clean()
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.repo), latest)
        self.assertIn("Main checkout updated:", result.stdout)

    def test_remote_deletion_protects_open_pr_head_base_and_default(self):
        for branch in ("merged-r", "open-r", "base-r", "develop", "unrelated-r", "default-r"):
            sha = self.git("commit-tree", "-p", "main", "-m", branch, "main^{tree}", cwd=self.repo)
            self.git("push", "-q", "origin", f"{sha}:refs/heads/{branch}", cwd=self.repo)
            if branch != "unrelated-r":
                self.mark_merged(branch, sha)
        self.git("remote", "set-head", "origin", "default-r", cwd=self.repo)
        write_file(self.open_prs, json.dumps([{"headRefName": "open-r", "baseRefName": "base-r"}]))
        preview = self.clean("--remote", "--dry-run")
        self.assertIn("Would remove remote branch merged-r", preview.stdout)
        self.assertTrue(self.branch_exists("merged-r", remote=True))
        result = self.clean("--remote")
        self.assertFalse(self.branch_exists("merged-r", remote=True))
        for branch in ("open-r", "base-r", "develop", "unrelated-r", "default-r", "main"):
            self.assertTrue(self.branch_exists(branch, remote=True), branch)
        self.assertIn("1 remote branches removed", result.stdout)

    def test_remote_skips_when_open_prs_unavailable_and_honors_limits(self):
        self.env["ORQUESTA_TEST_OPEN_FAIL"] = "1"
        self.clean()
        self.clean("--remote")
        self.env["ORQUESTA_LIMITE_PR"] = "17"
        self.clean("--remote")
        self.env["ORQUESTA_PR_LIMIT"] = "19"
        result = self.clean("--remote")
        self.assertIn("Could not list open PRs", result.stdout)
        calls = [call["argv"] for call in self.fake_calls("gh")]
        merged_limits = [args[args.index("--limit") + 1] for args in calls if "merged" in args]
        open_limits = [args[args.index("--limit") + 1] for args in calls if "open" in args]
        self.assertEqual(merged_limits, ["300", "2000", "17", "19"])
        self.assertEqual(open_limits, ["1000"] * 3)

    def test_cleanup_lock_remains_until_expiry(self):
        lock, stamp = self.state_paths()
        lock.mkdir()
        self.git("branch", "contained", "main", cwd=self.repo)
        result = self.clean()
        self.assertIn("already running", result.stdout)
        self.assertTrue(lock.is_dir())
        self.assertTrue(self.branch_exists("contained"))
        self.assertFalse(stamp.exists())
        old = time.time() - 31 * 60
        os.utime(lock, (old, old))
        self.clean()
        self.assertFalse(lock.exists())
        self.assertFalse(self.branch_exists("contained"))
        self.assertTrue(stamp.is_file())

    def test_every_runs_once_until_timestamp_expires(self):
        self.git("config", "orquesta.limpieza", "true", cwd=self.repo)
        self.git("branch", "first", "main", cwd=self.repo)
        self.clean("--every", "10")
        self.assertFalse(self.branch_exists("first"))
        self.git("branch", "second", "main", cwd=self.repo)
        self.assertEqual(self.clean("--every", "10").stdout, "")
        self.assertTrue(self.branch_exists("second"))
        stamp = self.state_paths()[1]
        old = time.time() - 11 * 60
        os.utime(stamp, (old, old))
        self.clean("--every", "10")
        self.assertFalse(self.branch_exists("second"))

    def test_every_global_and_repository_config_or_manual(self):
        self.git("branch", "contained", "main", cwd=self.repo)
        self.assertEqual(self.clean("--every", "10").stdout, "")
        self.assertTrue(self.branch_exists("contained"))
        self.git("config", "--global", "orquesta.cleanup", "true")
        self.git("config", "orquesta.cleanup", "false", cwd=self.repo)
        self.assertEqual(self.clean("--every", "10").stdout, "")
        self.assertTrue(self.branch_exists("contained"))
        self.git("config", "--unset", "orquesta.cleanup", cwd=self.repo)
        self.clean("--every", "10")
        self.assertFalse(self.branch_exists("contained"))
        self.git("branch", "manual", "main", cwd=self.repo)
        self.git("config", "orquesta.cleanup", "false", cwd=self.repo)
        self.clean()
        self.assertFalse(self.branch_exists("manual"))

    def test_session_lock_dead_pid_removed_live_pid_and_other_locks_kept(self):
        dead = self.worktree("dead", merged=True)
        live = self.worktree("live", merged=True)
        external = self.worktree("external", merged=True)
        no_reason = self.worktree("no reason", merged=True)
        self.lock_as_session(dead, 2147483647)
        child = self.child(self.repo)
        self.lock_as_session(live, child.pid)
        self.lock_worktree(external, "external disk")
        self.lock_worktree(no_reason)
        self.clean()
        self.assertFalse(dead.exists())
        self.assertFalse(self.branch_exists("dead"))
        for path in (live, external, no_reason):
            self.assertTrue(path.is_dir())
            self.assertTrue(self.branch_exists(path.name.replace(" ", "-")))
            self.assertTrue(self.is_locked(path))

    def test_comparison_orphan_dry_run_and_other_lock(self):
        orphan = self.apart("orphan")
        external = self.apart("external", "external disk")
        dirty = self.apart("dirty")
        write_file(dirty / "untracked.txt", "keep\n")
        dry_run = self.clean("--dry-run")
        self.assertIn(f"Would remove worktree {orphan.as_posix()}", dry_run.stdout)
        self.assertTrue(orphan.exists())
        self.assertTrue(self.is_locked(orphan))
        result = self.clean()
        self.assertFalse(orphan.exists())
        self.assertTrue(external.exists())
        self.assertFalse(dirty.exists())
        self.assertIn(f"Removed worktree {orphan.as_posix()}", result.stdout)
        self.assertIn("Cleanup: 2 worktrees", result.stdout)

    @skipIf(IS_WINDOWS, "exercises the POSIX cwd snapshot for a comparison")
    def test_orphan_cleanup_uses_the_codex_pid_even_when_cwd_is_busy_or_unknown(self):
        for usage in ("busy", "unknown"):
            with self.subTest(usage=usage):
                orphan = self.apart(usage)
                write_file(orphan / "untracked.txt", "comparison output\n")
                key = "ORQUESTA_TEST_BUSY" if usage == "busy" else "ORQUESTA_TEST_USAGE_UNKNOWN"
                self.env[key] = str(orphan)
                try:
                    self.clean()
                    self.assertFalse(orphan.exists())
                finally:
                    del self.env[key]

    def test_commands_fall_back_when_git_rejects_nul_worktree_listing(self):
        merged = self.worktree("legacy merged", merged=True)
        task = self.repo / ".claude" / "worktrees" / "legacy-task"
        self.git("worktree", "add", "-qb", "legacy-task", str(task), cwd=self.repo)
        account = Path(self.home) / ".claude"
        (Path(self.home) / ".claude-second").mkdir()
        write_file(account / "projects" / project_slug(task) / "session.jsonl", "saved transcript")
        self.fake("claude")
        real_git = which("git")
        self.fake("git", f"""
            import subprocess
            if ARGV == ["worktree", "list", "--porcelain", "-z"]:
                sys.exit(129)
            sys.exit(subprocess.call([{real_git!r}, *ARGV]))
            """)
        for args in (("task", "legacy-task", "--account", "default"),
                     ("handoff", "legacy-task", "--to", "second", "--dry-run"),
                     ("tasks", "--json")):
            with self.subTest(command=args[0]):
                result = self.run_orquesta(*args, cwd=task)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("legacy-task", result.stdout)
        self.clean(cwd=task)
        self.assertFalse(merged.exists())
        calls = [call["argv"] for call in self.fake_calls("git")]
        self.assertGreaterEqual(calls.count(["worktree", "list", "--porcelain"]), 4)

    def test_windows_dry_run_skips_probe_and_real_clean_reports_restore_failure(self):
        tree = self.worktree("probe fault", merged=True)
        source = tree.as_posix()
        temporary = source + ".orquesta-probe"
        error = WorktreeRestoreError(f"could not rename {temporary} back to {source}")
        old_cwd = os.getcwd()
        os.chdir(self.repo)
        try:
            with self.patched_environ(), mock.patch.object(cmd_clean, "IS_WINDOWS", True), \
                    mock.patch.object(cmd_clean, "in_use", side_effect=error) as probe:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(cmd_clean.main(["--dry-run"]), 0)
                    probe.assert_not_called()
                    self.assertIn("Could not determine worktree use", out.getvalue())
                    self.assertEqual(cmd_clean.main([]), 1)
                self.assertIn(f"orquesta clean: {error}", err.getvalue())
        finally:
            os.chdir(old_cwd)
        self.assertTrue(tree.is_dir())

    def test_comparison_task_live_and_codex_pid_then_death(self):
        parent = self.worktree("existing task")
        pair = self.apart("existing task")
        running = self.apart("running")
        invalid_pid = self.apart("dead")
        child = self.child(self.repo)
        self.codex_pid(running, child.pid)
        self.codex_pid(invalid_pid, 2147483647)
        self.clean()
        self.assertTrue(parent.exists())
        self.assertTrue(pair.exists())
        self.assertTrue(self.is_locked(pair))
        self.assertTrue(running.exists())
        self.assertFalse(invalid_pid.exists())
        self.stop_child(child)
        self.clean()
        self.assertFalse(running.exists())

    def test_usage_and_no_origin_and_quiet(self):
        for args in (("--unknown",), ("--every",), ("--every", "1.5"), ("--every", "-1")):
            result = self.clean(*args, status=2)
            self.assertIn("orquesta clean:", result.stderr)
        self.clean(cwd=self.tmp, status=1)
        self.assertEqual(self.clean("--quiet").stdout, "")
        self.git("remote", "remove", "origin", cwd=self.repo)
        self.git("branch", "contained", "main", cwd=self.repo)
        result = self.clean()
        self.assertIn("no origin remote", result.stdout)
        self.assertTrue(self.branch_exists("contained"))

    def test_worktree_remove_failure_is_reported_and_cleanup_continues(self):
        failed = self.worktree("failed", merged=True)
        good = self.worktree("good", merged=True)
        self.lock_as_session(failed, 2147483647)
        real_git = which("git")
        self.fake("git", f"""
            import subprocess
            if ARGV[:2] == ["worktree", "remove"] and ARGV[-1].replace(chr(92), "/") == {failed.as_posix()!r}:
                print("file is open", file=sys.stderr)
                sys.exit(1)
            sys.exit(subprocess.call([{real_git!r}, *ARGV]))
            """)
        result = self.clean()
        self.assertIn("could not remove worktree", result.stderr)
        self.assertTrue(failed.exists())
        self.assertTrue(self.is_locked(failed))
        self.assertTrue(self.branch_exists("failed"))
        self.assertFalse(good.exists())
        self.assertFalse(self.branch_exists("good"))
        self.assertNotIn(["ps", "-aq", "--filter", "label=orquesta.worktree=failed"], self.docker_calls())

    @skipUnless(IS_WINDOWS, "Windows rename probe with live cwd and open file")
    def test_windows_busy_cwd_open_file_and_unused_worktree(self):
        nested = self.worktree("active cwd", merged=True)
        opened = self.worktree("open file", merged=True)
        unused = self.worktree("unused checkout", merged=True)
        folder = nested / "interior"
        folder.mkdir()
        self.child(folder)
        with open(opened / "open-file.txt", encoding="utf-8") as handle:
            result = self.clean()
            self.assertEqual(handle.read().strip(), "open-file")
        for path in (nested, opened):
            self.assertTrue(path.exists())
            self.assertTrue(self.branch_exists(path.name.replace(" ", "-")))
            self.assertIn(f"merged but in use: {path.as_posix()}", result.stdout)
        self.assertFalse(unused.exists())
        self.assertFalse(self.branch_exists("unused-checkout"))
