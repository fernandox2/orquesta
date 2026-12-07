import contextlib
import io
import os
from pathlib import Path
from unittest import mock

from support import OrquestaTestCase, write_file

import cmd_memory
import orquesta_platform as platform


class MemoryTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.central = Path(self.home, ".claude")
        self.source = self.central.with_name(".claude-second")
        self.env["CLAUDE_CONFIG_DIR"] = str(self.source)
        (self.source / "projects").mkdir(parents=True)

    def memory(self, account, project):
        return account / "projects" / project / "memory"

    def put(self, account, project, name, value):
        return Path(write_file(str(self.memory(account, project) / name), value + "\n"))

    def read(self, account, project, name):
        return (self.memory(account, project) / name).read_text(encoding="utf-8").rstrip("\n")

    def snapshot(self, directory):
        entries = {}
        if not directory.exists():
            return entries
        for name in sorted(os.listdir(directory)):
            path = directory / name
            if platform.is_dir_link(path):
                entries[name] = platform.read_dir_link(path)
            elif path.is_dir():
                entries[name] = self.snapshot(path)
            else:
                entries[name] = path.read_bytes()
        return entries

    def assert_link(self, source, project):
        link = self.memory(source, project)
        self.assertTrue(platform.is_dir_link(link))
        self.assertTrue(platform.same_path(platform.read_dir_link(link), self.memory(self.central, project)))

    def command(self, *args, env=None):
        result = self.run_orquesta("memory", *args, env_extra=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def seed_merge(self):
        self.put(self.source, "source-only", "a.md", "alpha")
        self.put(self.source, "source-only", "MEMORY.md", "- [Alpha](a.md) — a")
        self.put(self.source, "other-project", "o.md", "other")
        self.put(self.central, "central-only", "z.md", "zeta")
        for account, own, index in (
            (self.source, "source", "- [New](new.md) — n"),
            (self.central, "central", "- [Own](own.md) — o"),
        ):
            self.put(account, "mixed", "same.md", "same")
            self.put(account, "mixed", "clash.md", f"{own} version")
            self.put(account, "mixed", "new.md" if account == self.source else "own.md", f"only {own}")
            self.put(account, "mixed", "MEMORY.md",
                     f"- [Same](same.md) — s\n- [Clash](clash.md) — {own}\n{index}")

    def test_status_dry_run_and_project_filter(self):
        self.seed_merge()
        status = self.command("status")
        self.assertIn("mixed [separate]\n", status)
        self.assertIn("  second: 4 files, local directory\n", status)
        self.assertIn("source-only [one account]\n", status)
        before = [self.snapshot(account) for account in (self.source, self.central)]
        preview = self.command("merge", "second", "default", "--dry-run")
        self.assertIn("conflict: clash.md saved as clash.desde-second.md", preview)
        self.assertEqual([self.snapshot(account) for account in (self.source, self.central)], before)
        self.assertFalse((self.source / "orquesta").exists())

        output = self.command("merge", "second", "default", "--project", "source-only")
        self.assertIn("moving the entire directory", output)
        self.assertFalse(platform.is_dir_link(self.memory(self.source, "mixed")))
        self.assert_link(self.source, "source-only")
        for account in (self.source, self.central):
            self.assertEqual(self.read(account, "source-only", "a.md"), "alpha")
        self.assertFalse(self.memory(self.central, "other-project").exists())

    def test_merge_keeps_conflicts_updates_index_creates_backup_and_is_idempotent(self):
        self.seed_merge()
        output = self.command("merge", "second", "default")
        self.assertIn("moved: new.md\n", output)
        self.assertIn("duplicates removed: same.md\n", output)
        central = self.memory(self.central, "mixed")
        self.assertFalse((central / "same.desde-second.md").exists())
        for name, content in (
            ("new.md", "only source"),
            ("clash.md", "central version"),
            ("clash.desde-second.md", "source version"),
            ("MEMORY.md", "\n".join((
                "- [Same](same.md) — s",
                "- [Clash](clash.md) — central",
                "- [Own](own.md) — o",
                "- [Clash](clash.desde-second.md) — source",
                "- [New](new.md) — n",
            ))),
        ):
            self.assertEqual(self.read(self.central, "mixed", name), content)
        self.assert_link(self.source, "mixed")
        (backup,) = (self.source / "orquesta/respaldo-memoria").glob("mixed-*")
        self.assertEqual((backup / "origen/clash.md").read_text(encoding="utf-8"), "source version\n")
        self.assertEqual((backup / "central/clash.md").read_text(encoding="utf-8"), "central version\n")
        self.assertFalse((backup / "central/new.md").exists())
        for account in (self.source, self.central):
            self.assertEqual((account / "orquesta/memoria-central").read_text(encoding="utf-8"),
                             str(self.central) + "\n")
        status = self.command("status")
        self.assertIn("mixed [shared]\n", status)
        self.assertIn(f"second: 6 files, linked to {central}", status)
        before = [self.snapshot(account) for account in (self.source, self.central)]
        self.assertEqual(self.command("merge", "second", "default"), "nothing to merge\n")
        self.assertEqual([self.snapshot(account) for account in (self.source, self.central)], before)

    def test_identical_index_and_usage_errors(self):
        for account in (self.source, self.central):
            self.put(account, "both", "MEMORY.md", "- [A](a.md) — x")
        self.command("merge", "second", "default")
        self.assertEqual(self.read(self.central, "both", "MEMORY.md"), "- [A](a.md) — x")
        for code, args in (
            (1, ("merge", "missing", "default")),
            (1, ("merge", "default", "cuenta1")),
            (64, ("merge", "second")),
            (64, ()),
        ):
            with self.subTest(args=args):
                result = self.run_orquesta("memory", *args)
                self.assertEqual(result.returncode, code)
                self.assertTrue(result.stderr.startswith("orquesta memory: "))

    def test_merge_removes_duplicate_directory_link_without_removing_target(self):
        target = Path(self.tmp, "shared notes")
        note = Path(write_file(str(target / "note.md"), "keep me\n"))
        for account in (self.source, self.central):
            memory = self.memory(account, "both")
            memory.mkdir(parents=True)
            platform.link_dir(str(target), str(memory / "shared"))
        self.command("merge", "second", "default")
        self.assertEqual(note.read_text(encoding="utf-8"), "keep me\n")
        self.assertTrue(platform.is_dir_link(self.memory(self.central, "both") / "shared"))

    def test_link_creates_missing_projects_moves_local_files_and_warns_about_conflicts(self):
        self.assertEqual(self.command("status"), "no accounts have project memory\n")
        self.assertEqual(self.command("link"), "")
        self.assertEqual(list((self.source / "projects").iterdir()), [])
        for project in ("shared", "new-on-central", "empty", "conflict"):
            self.put(self.central, project, "c.md", "central")
        (self.source / "projects/shared").mkdir()
        self.memory(self.source, "empty").mkdir(parents=True)
        self.put(self.source, "local", "p.md", "local")
        self.put(self.source, "conflict", "c.md", "local conflict")
        write_file(str(self.source / "orquesta/memoria-central"), str(self.central) + "\n")
        output = self.command("link")
        for project in ("shared", "new-on-central", "empty", "local"):
            self.assert_link(self.source, project)
        self.assertEqual(self.read(self.central, "local", "p.md"), "local")
        self.assertEqual(self.read(self.source, "conflict", "c.md"), "local conflict")
        self.assertEqual(self.read(self.central, "conflict", "c.md"), "central")
        self.assertIn("merge pending: conflict (has local and central memory)", output)
        before = [self.snapshot(account) for account in (self.source, self.central)]
        self.assertEqual(self.command("link", "--quiet"), "")
        self.assertEqual([self.snapshot(account) for account in (self.source, self.central)], before)
        self.put(self.source, "local", "second.md", "through link")
        self.assertEqual(self.read(self.central, "local", "second.md"), "through link")
        write_file(str(self.central / "orquesta/memoria-central"), str(self.central) + "\n")
        before = self.snapshot(self.central)
        self.assertEqual(self.command("link", "--quiet", env={"CLAUDE_CONFIG_DIR": str(self.central)}), "")
        self.assertEqual(self.snapshot(self.central), before)

    def test_failed_link_rolls_back_new_and_existing_central_memory(self):
        self.seed_merge()
        for project in ("source-only", "mixed"):
            with self.subTest(project=project):
                source = self.memory(self.source, project)
                central = self.memory(self.central, project)
                before = (self.snapshot(source), self.snapshot(central), central.exists())
                err = io.StringIO()

                def fail_after_link(target, path):
                    self.assertTrue(central.is_dir())
                    self.assertFalse(source.exists())
                    link_dir(target, path)
                    raise OSError("simulated link failure")

                link_dir = platform.link_dir
                with contextlib.ExitStack() as stack:
                    stack.enter_context(self.patched_environ())
                    stack.enter_context(mock.patch.object(platform, "link_dir", side_effect=fail_after_link))
                    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                    stack.enter_context(contextlib.redirect_stderr(err))
                    result = cmd_memory.main(["merge", "second", "default", "--project", project])
                self.assertEqual(result, 1)
                self.assertIn("simulated link failure", err.getvalue())
                self.assertTrue(source.is_dir())
                self.assertFalse(platform.is_dir_link(source))
                self.assertEqual((self.snapshot(source), self.snapshot(central), central.exists()), before)
                for account in (self.source, self.central):
                    self.assertFalse((account / "orquesta/memoria-central").exists())
                self.command("merge", "second", "default", "--project", project)
                self.assert_link(self.source, project)
                for account in (self.source, self.central):
                    (account / "orquesta/memoria-central").unlink()

    def test_link_failure_restores_an_empty_source_and_keeps_a_recreated_one(self):
        write_file(self.source / "orquesta/memoria-central", str(self.central) + "\n")
        self.put(self.central, "incoming", "central.md", "central")
        source = self.memory(self.source, "incoming")
        source.mkdir(parents=True)

        def fail_link(target, path):
            self.assertFalse(os.path.lexists(path))
            raise OSError("cannot link memory")

        with self.patched_environ(), mock.patch.object(platform, "link_dir", side_effect=fail_link), \
                contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(cmd_memory.main(["link"]), 1)
        self.assertEqual(list(source.iterdir()), [])
        self.assertIn("cannot link memory", error.getvalue())
        self.assertEqual(self.read(self.central, "incoming", "central.md"), "central")

        source.rmdir()
        (self.memory(self.central, "incoming") / "central.md").unlink()
        self.memory(self.central, "incoming").rmdir()
        self.put(self.source, "outgoing", "original.md", "original")
        outgoing = self.memory(self.source, "outgoing")

        def recreate_source(target, path):
            self.assertEqual(Path(path), outgoing)
            self.put(self.source, "outgoing", "other.md", "other")
            raise OSError("cannot link memory")

        with self.patched_environ(), mock.patch.object(platform, "link_dir", side_effect=recreate_source), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cmd_memory.main(["link"]), 1)
        self.assertEqual(self.read(self.source, "outgoing", "other.md"), "other")
        self.assertEqual(self.read(self.central, "outgoing", "original.md"), "original")
        self.assertFalse((outgoing / "memory").exists())
