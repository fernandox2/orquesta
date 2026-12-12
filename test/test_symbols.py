import importlib.util
import json
import os
import shutil
import subprocess
import sys
import stat
from pathlib import Path
from unittest import mock

from support import OrquestaTestCase

import cmd_symbols


class SymbolTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "repo"), remote=False))
        self.previous = Path.cwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, self.previous)
        (self.repo / ".gitignore").write_text("node_modules/\n.venv/\n__pycache__/\n", encoding="utf-8")

    def invoke(self, *args):
        return self.run_orquesta(*args, cwd=self.repo, env_extra={"ORQUESTA_PYTHON": sys.executable})

    def payload(self, *args):
        result = self.invoke(*args, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_worktree_guard_precedes_engine_and_leaves_sources_intact(self):
        file = self.repo / "f.ts"
        file.write_text("const old = 1;", encoding="utf-8")
        self.git("remote", "add", "origin", "https://example.invalid/example.git", cwd=self.repo)
        result = self.invoke("rename", "f.ts:1:7", "--to", "recent", "--apply")
        self.assertIn("linked Git worktree", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(file.read_text(), "const old = 1;")

    def test_stale_source_and_collisions_decline_the_entire_edits(self):
        source = Path("src.ts")
        caller = Path("call.ts")
        source.write_text("const old = 1;", encoding="utf-8")
        caller.write_text("old(); const next = 2;", encoding="utf-8")
        refs = [dict(path=str(source), line=1, column=7), dict(path=str(caller), line=1, column=1)]

        def report(root, request, python):
            return dict(engine="fixture", symbol="old", version="1", references=refs, warnings=[], incomplete=False)

        args = mock.Mock(location=(str(source), 1, 7), apply=True, to="next")
        with mock.patch.object(cmd_symbols, "engine_report", side_effect=report):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "already occurs"):
                cmd_symbols.analyze("rename", args)
        self.assertEqual(source.read_text(), "const old = 1;")

        def concurrent(root, request, python):
            caller.write_text("old(); // user edit", encoding="utf-8")
            return report(root, request, python)

        with mock.patch.object(cmd_symbols, "engine_report", side_effect=concurrent):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "changed during analysis"):
                cmd_symbols.analyze("rename", args)
        self.assertEqual(source.read_text(), "const old = 1;")
        self.assertEqual(caller.read_text(), "old(); // user edit")

    def test_multifile_preview_and_apply_preserve_unrelated_bytes(self):
        source = Path("weird name.ts")
        call = Path("use.ts")
        source.write_bytes(b"// comment\r\nconst old = 1;")
        call.write_bytes(b"const text = '\xf0\x9f\x9a\xa2'; old();\n")
        refs = [dict(path=str(source), line=2, column=7), dict(path=str(call), line=1, column=19)]
        def report(*_):
            return dict(engine="fixture", version="0", symbol="old", references=refs, warnings=[], incomplete=False)
        args = mock.Mock(location=(str(source), 2, 7), apply=False, to="brandNew")
        with mock.patch.object(cmd_symbols, "engine_report", side_effect=report):
            self.assertEqual(cmd_symbols.analyze("rename", args)["status"], "preview")
            self.assertIn(b"old", source.read_bytes())
            args.apply = True
            self.assertEqual(cmd_symbols.analyze("rename", args)["status"], "applied")
        self.assertEqual(source.read_bytes(), b"// comment\r\nconst brandNew = 1;")
        self.assertEqual(call.read_text(), "const text = '🚢'; brandNew();\n")

    def interrupted(self):
        first, second = self.repo / "a.ts", self.repo / "b.ts"
        first.write_bytes(b"oldA")
        second.write_bytes(b"oldB")
        journal = self.repo / ".git/orquesta/rename-transaction.json"
        edits = [(p.name, p.read_bytes(), new, stat.S_IMODE(p.stat().st_mode))
                 for p, new in [(first, b"newA"), (second, b"newB")]]
        publish = cmd_symbols.publish_source
        def crash_after_publication(*args):
            publish(*args)
            raise KeyboardInterrupt()
        # A killed process cannot run its exception handler. Preserve the exact on-disk state.
        with mock.patch.object(cmd_symbols, "publish_source", side_effect=crash_after_publication), \
                mock.patch.object(cmd_symbols, "recover"), self.assertRaises(KeyboardInterrupt):
            cmd_symbols.write_changes(self.repo, edits, journal)
        return first, second, journal

    def test_rollback_on_second_write_and_interrupted_transaction_recovery(self):
        first, second, journal = self.interrupted()
        self.assertEqual((first.read_bytes(), second.read_bytes()), (b"newA", b"oldB"))
        if os.name != "nt":
            self.assertEqual(journal.stat().st_mode & 0o077, 0)
        cmd_symbols.recover(self.repo, journal)
        self.assertEqual((first.read_bytes(), second.read_bytes()), (b"oldA", b"oldB"))
        self.assertFalse(journal.exists())
        publish = cmd_symbols.publish_source
        def fail_second(target, *args):
            if target == second:
                raise OSError("simulated failure")
            publish(target, *args)
        edits = [(p.name, p.read_bytes(), new, stat.S_IMODE(p.stat().st_mode))
                 for p, new in [(first, b"newA"), (second, b"newB")]]
        with mock.patch.object(cmd_symbols, "publish_source", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "simulated failure"):
                cmd_symbols.write_changes(self.repo, edits, journal)
        self.assertEqual((first.read_bytes(), second.read_bytes()), (b"oldA", b"oldB"))
        self.assertFalse(journal.exists())

    def test_recovery_preserves_post_interruption_edits_and_removals(self):
        first, _, journal = self.interrupted()
        first.write_bytes(b"user saved after interruption")
        with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "Concurrent edits preserved"):
            cmd_symbols.recover(self.repo, journal)
        self.assertEqual(first.read_bytes(), b"user saved after interruption")
        first.unlink()
        with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "Concurrent edits preserved"):
            cmd_symbols.recover(self.repo, journal)
        self.assertFalse(first.exists())
        self.assertTrue(journal.exists())

    def test_recovery_preserves_chmod(self):
        if os.name == "nt":
            self.skipTest("POSIX executable bit")
        first, _, journal = self.interrupted()
        first.chmod(0o755)
        with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "Concurrent edits preserved"):
            cmd_symbols.recover(self.repo, journal)
        self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o755)
        self.assertEqual(first.read_bytes(), b"newA")

    def test_recovery_preserves_staged_and_committed_rename(self):
        first, _, journal = self.interrupted()
        self.git("add", "a.ts", cwd=self.repo)
        for committed in (False, True):
            if committed:
                self.git("commit", "-m", "Keep published edit", cwd=self.repo)
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "HEAD or the Git index changed"):
                cmd_symbols.recover(self.repo, journal)
            self.assertEqual(first.read_bytes(), b"newA")

    def test_concurrent_save_at_publication_survives(self):
        first = self.repo / "a.ts"
        first.write_bytes(b"old")
        journal = self.repo / ".git/orquesta/rename-transaction.json"
        link = cmd_symbols.link_exclusive
        def editor_save(source, target):
            if source.suffix == ".new":
                target.write_bytes(b"editor saved between capture and publication")
            link(source, target)
        with mock.patch.object(cmd_symbols, "link_exclusive", side_effect=editor_save):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "Concurrent edits preserved"):
                cmd_symbols.write_changes(self.repo, [(first.name, b"old", b"new", stat.S_IMODE(first.stat().st_mode))], journal)
        self.assertEqual(first.read_bytes(), b"editor saved between capture and publication")
        transaction = json.loads(journal.read_text())
        self.assertEqual((journal.parent / transaction["directory"] / "0.before").read_bytes(), b"old")

    def test_real_typescript_language_service(self):
        self.require_typescript()
        Path("tsconfig.json").write_text('{"compilerOptions":{"allowImportingTsExtensions":true,"noEmit":true}}')
        Path("math.ts").write_text("export const total = 7;\n")
        Path("math.test.mts").write_text('import {total} from "./math.ts";\n'
                                        'if (total !== 7) throw Error("assert");\n')
        before = self.payload("impact", "math.ts:1:14")
        self.assertEqual((before["symbol"], len(before["references"]), before["tests"]),
                         ("total", 3, ["math.test.mts"]))
        self.assertEqual(self.payload("rename", "math.ts:1:14", "--to", "sum")["status"], "preview")
        self.payload("rename", "math.ts:1:14", "--to", "sum", "--apply")
        self.assertIn("sum !== 7", Path("math.test.mts").read_text())
        subprocess.run(["node", "--test", "math.test.mts"], cwd=self.repo, capture_output=True, check=True)
        Path("math.ts").write_text('export const sum = 7;\nconst key = "sum";\n')
        result = self.invoke("rename", "math.ts:1:14", "--to", "total", "--apply")
        self.assertIn("string literals", result.stderr)
        self.assertIn("const sum", Path("math.ts").read_text())

    def test_typescript_alias_tsx_and_unloaded_consumer(self):
        self.require_typescript()
        Path("tsconfig.json").write_text('{"compilerOptions":{"jsx":"preserve","noEmit":true}}')
        Path("model.ts").write_text("export function total() { return 1; }")
        Path("barrel.ts").write_text('export { total as count } from "./model";')
        Path("entry.tsx").write_text('import {total as aliased} from "./model";\n'
                                    'const el = <b>{aliased()}</b>;')
        impact = self.payload("impact", "model.ts:1:17")
        self.assertEqual({ref["path"] for ref in impact["references"]}, {"model.ts", "barrel.ts", "entry.tsx"})
        self.payload("rename", "model.ts:1:17", "--to", "sum", "--apply")
        self.assertIn("sum as aliased", Path("entry.tsx").read_text())
        self.assertIn("aliased()", Path("entry.tsx").read_text())
        self.assertIn("sum as count", Path("barrel.ts").read_text())
        Path("tsconfig.json").write_text('{"files":["model.ts"]}')
        result = self.invoke("rename", "model.ts:1:17", "--to", "total", "--apply")
        self.assertIn("outside this TypeScript configuration", result.stderr)
        self.assertIn("function sum()", Path("model.ts").read_text())

    def test_typescript_detects_runtime_namespace_property_use(self):
        self.require_typescript()
        Path("calc.ts").write_text("export function getItem() { return 1; }")
        Path("use.mts").write_text('import * as calc from "./calc.ts";\n'
                                   'if (calc["get" + "Item"]() !== 1) throw Error("invalid");')
        impact = self.payload("impact", "calc.ts:1:17")
        self.assertTrue(impact["incomplete"])
        result = self.invoke("rename", "calc.ts:1:17", "--to", "readItem", "--apply")
        self.assertIn("Runtime property lookup", result.stderr)
        subprocess.run(["node", "use.mts"], cwd=self.repo, capture_output=True, check=True)

    def require_typescript(self):
        library = os.environ.get("ORQUESTA_TEST_TYPESCRIPT")
        if not library:
            self.skipTest("Set ORQUESTA_TEST_TYPESCRIPT to a local typescript package for the engine test")
        dest = self.repo / "node_modules/typescript"
        dest.parent.mkdir()
        shutil.copytree(library, dest)

    def test_real_rope(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Install rope in the test interpreter to exercise the Python engine")
        Path("maths.py").write_text("def total(items):\n    return sum(items)\n")
        Path("test_maths.py").write_text("import unittest\nfrom maths import total\n"
                                        "class Totals(unittest.TestCase):\n"
                                        "    def test_total(self):\n        self.assertEqual(total([1, 2]), 3)\n")
        impact = self.payload("impact", "maths.py:1:5")
        self.assertEqual(len(impact["references"]), 3)
        self.assertEqual(impact["tests"], ["test_maths.py"])
        self.payload("rename", "maths.py:1:5", "--to", "add_items", "--apply")
        self.assertIn("from maths import add_items", Path("test_maths.py").read_text())
        subprocess.run([sys.executable, "-B", "-m", "unittest", "discover"], cwd=self.repo,
                       capture_output=True, check=True)
        with Path("maths.py").open("a") as stream:
            stream.write('def resolve(): return globals()["add_" + "items"]([1, 2])\n')
        unsafe = self.invoke("rename", "maths.py:1:5", "--to", "new_name", "--apply")
        self.assertNotEqual(unsafe.returncode, 0)
        self.assertIn("Runtime name lookup", unsafe.stderr)
        self.assertIn("def add_items", Path("maths.py").read_text())


    def test_impact_follows_barrel_alias_to_actual_test_call(self):
        self.require_typescript()
        Path("model.ts").write_text("export function total() { return 1; }")
        Path("barrel.ts").write_text('export { total as count } from "./model";')
        caller = Path("use.test.ts")
        caller.write_text('import {count as aliased} from "./barrel";\naliased();')
        impact = self.payload("impact", "model.ts:1:17")
        self.assertEqual(impact["tests"], [caller.name])
        actual_call = next(r for r in impact["references"] if r["path"] == caller.name and r["line"] == 2)
        self.assertEqual((actual_call["spelling"], actual_call["rename_edit"]), ("aliased", False))
        applied = self.payload("rename", "model.ts:1:17", "--to", "sum", "--apply")
        self.assertNotIn(caller.name, {ref["path"] for ref in applied["references"]})
        self.assertIn("aliased();", caller.read_text())

    def test_unbound_typescript_consumer_blocks_apply_but_comment_does_not(self):
        self.require_typescript()
        model, consumer = Path("model.ts"), Path("use.mts")
        model.write_text("export class Item { getValue() { return 42; } }")
        consumer.write_text('import {Item} from "./model.ts";\n'
                            'function read(x: any) { return x.getValue(); }\nread(new Item());')
        impact = self.payload("impact", "model.ts:1:21")
        self.assertEqual(impact["uncertain_references"][0]["path"], consumer.name)
        denied = self.invoke("rename", "model.ts:1:21", "--to", "readValue", "--apply")
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("Unresolved code reference", denied.stderr)
        subprocess.run(["node", consumer.name], check=True, capture_output=True)
        consumer.write_text('// Old API was getValue.\n')
        self.payload("rename", "model.ts:1:21", "--to", "readValue", "--apply")

    def test_rope_declared_encoding_and_unresolved_consumer(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        model, consumer = Path("catalog.py"), Path("use.py")
        latin = b"# coding: latin-1\ndef total(): return 17\nassert total() == 17\n"
        model.write_bytes(latin)
        result = self.invoke("rename", "catalog.py:2:5", "--to", "café", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires UTF-8 Python sources", result.stderr)
        self.assertEqual(model.read_bytes(), latin)
        model.write_text("def total(): return 17\n")
        consumer.write_text('import catalog\nimport sys\nassert getattr(catalog, sys.argv[1])() == 17\n')
        result = self.invoke("rename", "catalog.py:1:5", "--to", "combined", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Runtime name lookup", result.stderr)
        subprocess.run([sys.executable, "-B", str(consumer), "total"], capture_output=True, check=True)

    def test_python_bom_unicode_columns_and_normalized_binding_collision(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        file = Path("calc.py")
        src = "\ufeff# 🚀\r\ndef total(): return 42\r\ndef fi(): return 1\r\nassert total() + fi() == 43\r\n"
        file.write_bytes(src.encode("utf-8"))
        self.assertEqual(self.payload("impact", "calc.py:2:5")["symbol"], "total")
        denied = self.invoke("rename", "calc.py:2:5", "--to", "ﬁ", "--apply")
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("NFKC", denied.stderr)
        self.payload("rename", "calc.py:2:5", "--to", "value", "--apply")
        self.assertEqual(file.read_bytes(), src.replace("total", "value").encode("utf-8"))
        subprocess.run([sys.executable, "-B", str(file)], capture_output=True, check=True)
