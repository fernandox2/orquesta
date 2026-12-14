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
        self.rename_fixture_checks(self.repo)
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"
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

    def apply_with_project_checks(self, args, check_id, *files):
        tracked = [cmd_symbols.policy.POLICY_FILE, *files]
        self.git("add", "--", *tracked, cwd=self.repo)
        self.git("commit", "-m", "Configure project tests", "--", *tracked, cwd=self.repo)
        result = self.payload(*args, "--apply")
        self.assertEqual(result["verification"]["policy_source"], "base")
        self.assertEqual([(check["id"], check["status"]) for check in result["verification"]["checks"]],
                         [(check_id, "pass")])

    def test_worktree_guard_precedes_engine_and_leaves_sources_intact(self):
        file = self.repo / "f.ts"
        file.write_text("const old = 1;", encoding="utf-8")
        self.git("remote", "add", "origin", "https://example.invalid/example.git", cwd=self.repo)
        self.git("config", "orquesta.isolate", "block", cwd=self.repo)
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
        self.assertEqual(call.read_bytes(), "const text = '🚢'; brandNew();\n".encode("utf-8"))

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
        self.assertEqual(self.payload("impact", "model.ts:1:21")["uncertain_references"], [])
        method = self.payload("rename", "model.ts:1:21", "--to", "readValue")
        self.assertIn("member renames", " ".join(method["warnings"]))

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

    def test_rope_external_definition_override_and_compiler_validation(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("example.py")
        source.write_text('from pathlib import Path\nassert Path(".").is_dir()\n')
        args = ["rename", "example.py:1:21", "--to", "NewPath"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("outside editable", self.invoke(*args, "--apply").stderr)
        subprocess.run([sys.executable, "-B", str(source)], check=True, capture_output=True)
        source.write_text("value = 5\nassert value == 5\n")
        args = ["rename", "example.py:1:1", "--to", "__debug__"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("does not compile", self.invoke(*args, "--apply").stderr)
        self.assertTrue(source.read_text().startswith("value ="))
        source.write_text("class Base:\n    def total(self): return 1\n"
                          "class Child(Base):\n    def total(self): return 2\n"
                          "assert Base().total() == 1 and Child().total() == 2\n")
        args = ["rename", "example.py:2:9", "--to", "count"]
        preview = self.payload(*args)
        self.assertEqual({ref["line"] for ref in preview["references"]}, {2, 4, 5})
        self.assertIn("module-level function", self.invoke(*args, "--apply").stderr)
        self.assertIn("def total(self)", source.read_text())
        subprocess.run([sys.executable, "-B", str(source)], check=True, capture_output=True)

    def test_rope_source_reads_are_bounded_by_file_count(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        from rope.base.fscommands import FileSystemCommands
        actual = FileSystemCommands.read
        counts = []
        for n in (4, 80):
            file = self.repo / "counter.py"
            file.write_text("value = 5\n" + "assert value == 5\n" * n)
            reads = []
            def count_reads(instance, path):
                if path == str(file):
                    reads.append(path)
                return actual(instance, path)
            with mock.patch.object(FileSystemCommands, "read", count_reads):
                report = cmd_symbols.rope_report(self.repo, dict(file=file.name, line=1, column=1,
                                                                 files=[file.name], to="renamed"))
            self.assertEqual(len(report["references"]), n + 1)
            counts.append(len(reads))
        self.assertGreater(counts[0], 0)
        self.assertLessEqual(counts[1], counts[0] + 1)

    def test_computed_key_on_any_typed_consumer_needs_manual_review(self):
        self.require_typescript()
        model = Path("model.ts")
        model.write_text("export class Item { getValue() {return 42;} }")
        Path("run.mts").write_text('import {Item} from "./model.ts";\nconst x: any = new Item();\n'
                                   'if (x["get" + "Value"]() !== 42) throw Error();')
        args = ["rename", "model.ts:1:21", "--to", "readValue"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("Runtime property lookup", self.invoke(*args, "--apply").stderr)
        subprocess.run(["node", "run.mts"], check=True, capture_output=True)

    def test_typescript_configuration_changed_after_engine_aborts_publication(self):
        self.require_typescript()
        config = Path("tsconfig.json")
        config.write_text('{"compilerOptions":{"noEmit":true,"module":"NodeNext"}}')
        package = Path("package.json")
        package.write_text('{"type":"module"}')
        source = Path("model.ts")
        source.write_text("export const total = 5;")
        original = cmd_symbols.engine_report
        for file in (config, package):
            def change_after_read(*args):
                report = original(*args)
                self.assertIn(str(file.resolve()), report["configuration_inputs"])
                file.write_text(file.read_text() + "\n")
                return report
            with mock.patch.object(cmd_symbols, "engine_report", side_effect=change_after_read):
                with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "TypeScript configuration changed"):
                    cmd_symbols.analyze("rename", mock.Mock(location=(source.name, 1, 14), to="newTotal", apply=True))
            self.assertEqual(source.read_text(), "export const total = 5;")

    def test_public_apply_recovers_before_checking_selected_source_exists(self):
        self.require_typescript()
        file = self.repo / "model.ts"
        file.write_bytes(b"export const total = 5;")
        def crash_in_gap(target, original, *args):
            os.rename(target, original)
            raise KeyboardInterrupt()
        journal = self.repo / ".git/orquesta/rename-transaction.json"
        edits = [(file.name, file.read_bytes(), b"export const interim = 5;", stat.S_IMODE(file.stat().st_mode))]
        with mock.patch.object(cmd_symbols, "publish_source", side_effect=crash_in_gap), \
                mock.patch.object(cmd_symbols, "recover"), self.assertRaises(KeyboardInterrupt):
            cmd_symbols.write_changes(self.repo, edits, journal)
        self.assertFalse(file.exists())
        self.payload("rename", "model.ts:1:14", "--to", "recovered", "--apply")
        self.assertEqual(file.read_bytes(), b"export const recovered = 5;")

    def test_extended_attributes_and_acl_survive_publication_and_later_edits(self):
        self.require_typescript()
        source = self.repo / "model.ts"
        source.write_text("export const total = 5;")
        if sys.platform == "darwin":
            subprocess.run(["chmod", "+a", "everyone allow readattr", str(source)], check=True)
            def write_attr(path, value):
                subprocess.run(["xattr", "-w", "test.orquesta", value, str(path)], check=True)
        elif sys.platform.startswith("linux") and hasattr(os, "setxattr"):
            def write_attr(path, value):
                os.setxattr(path, "user.test.orquesta", value.encode())
        else:
            self.skipTest("requires a platform with POSIX xattr or native macOS ACL")
        write_attr(source, "before")
        before = cmd_symbols.metadata_state(source)
        self.payload("rename", "model.ts:1:14", "--to", "newTotal", "--apply")
        self.assertEqual(before, cmd_symbols.metadata_state(source))
        first, _, journal = self.interrupted()
        write_attr(first, "user change")
        after = cmd_symbols.metadata_state(first)
        with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "Concurrent edits preserved"):
            cmd_symbols.recover(self.repo, journal)
        self.assertEqual(first.read_bytes(), b"newA")
        self.assertEqual(after, cmd_symbols.metadata_state(first))

    def test_python_subclass_collision_mangling_and_alias_scope(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        base, child = Path("base.py"), Path("child.py")
        base.write_text("class Base:\n    def total(self): return 1\n")
        child.write_text("from base import Base\nclass Child(Base):\n    def count(self): return 2\n")
        for name, reason in [("count", "hierarchy collision"), ("__hidden", "name mangling")]:
            args = ["rename", "base.py:2:9", "--to", name]
            self.assertTrue(self.payload(*args)["incomplete"])
            self.assertIn(reason, self.invoke(*args, "--apply").stderr)
            self.assertIn("def total", base.read_text())
        base.write_text("def total(): return 1\n")
        child.write_text("from base import total as public_total\n")
        Path("test_child.py").write_text("from child import public_total\nassert public_total() == 1\n")
        impact = self.payload("impact", "base.py:1:5")
        self.assertTrue(impact["incomplete"])
        self.assertIn({"path":"child.py", "line":1, "alias":"public_total"}, impact["unresolved_aliases"])
        self.assertIn("alias public_total", self.invoke("rename", "base.py:1:5", "--to", "quantity", "--apply").stderr)
        subprocess.run([sys.executable, "-B", "test_child.py"], check=True, capture_output=True)

    def test_typescript_member_collisions_structural_keys_and_strict_bindings(self):
        self.require_typescript()
        base = Path("model.ts")
        base.write_text("export class Base { total() { return 1; } }\n")
        Path("child.ts").write_text('import {Base} from "./model.ts";\nexport class Child extends Base { count() {return 2;} }')
        args = ["rename", "model.ts:1:21", "--to", "count"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("member renames", self.invoke(*args, "--apply").stderr)
        base.write_text("export interface Row { price: number }\nexport const get = (r: Row) => r.price;")
        Path("child.ts").write_text('import {get} from "./model.ts";\nconst literal = {price: 25};\n'
                                    'if (get(literal) !== 25) throw Error();')
        args = ["rename", "model.ts:1:24", "--to", "cost"]
        self.assertIn("member renames", self.invoke(*args, "--apply").stderr)
        self.assertIn("price", base.read_text())
        subprocess.run(["node", "child.ts"], check=True, capture_output=True)
        base.write_text("export const total = 5;")
        Path("child.ts").write_text("")
        for name in ("arguments", "eval"):
            args = ["rename", "model.ts:1:14", "--to", name]
            self.assertTrue(self.payload(*args)["incomplete"])
            self.assertIn("strict-mode binding", self.invoke(*args, "--apply").stderr)
            self.assertEqual(base.read_text(), "export const total = 5;")

    def test_typescript_compiler_validates_the_proposed_program(self):
        self.require_typescript()
        Path("tsconfig.json").write_text('{"compilerOptions":{"module":"ESNext","moduleDetection":"legacy"}}')
        source = Path("meter.ts")
        source.write_text("class Meter {}")
        args = ["rename", "meter.ts:1:7", "--to", "Object"]
        proposed = self.payload(*args)
        self.assertIn("class Object", proposed["patch"])
        self.assertTrue(proposed["incomplete"])
        self.assertIn("compiler validation", self.invoke(*args, "--apply").stderr)
        self.assertEqual(source.read_text(), "class Meter {}")

    def test_late_writes_to_displaced_inode_survive_publication_and_worktree_removal(self):
        if os.name == "nt":
            self.skipTest("POSIX open descriptors survive renaming and unlinking")
        Path("price.py").write_bytes(b"old")
        self.git("add", "price.py", cwd=self.repo)
        self.git("commit", "-qm", "Original price", cwd=self.repo)
        checkout = (Path(self.tmp) / "linked").resolve()
        self.git("worktree", "add", "-b", "price-task", str(checkout), cwd=self.repo)
        source = checkout / "price.py"
        journal = cmd_symbols.policy.git_path(checkout, "--git-dir") / "orquesta" / "rename-transaction.json"
        mode = stat.S_IMODE(source.stat().st_mode)
        checks = []
        with source.open("r+b", buffering=0) as editor:
            def write_after_hashes(_inputs):
                checks.append(True)
                if len(checks) == 2:
                    editor.seek(0)
                    editor.write(b"editor before journal unlink")
            with mock.patch.object(cmd_symbols, "verify_configuration", side_effect=write_after_hashes):
                archive = cmd_symbols.write_changes(checkout, [("price.py", b"old", b"new", mode)], journal)
            self.assertEqual(source.read_bytes(), b"new")
            self.assertFalse(journal.exists())
            self.assertEqual(archive.parent, cmd_symbols.policy.git_path(checkout, "--git-common-dir") / "orquesta")
            self.assertEqual(json.loads((archive / "manifest.json").read_bytes())["targets"][0]["path"], "price.py")
            self.assertEqual((archive / "0.before").read_bytes(), b"editor before journal unlink")
            self.git("worktree", "remove", "--force", str(checkout), cwd=self.repo)
            editor.seek(0, os.SEEK_END)
            editor.write(b" and after removal")
        self.assertEqual((archive / "0.before").read_bytes(), b"editor before journal unlink and after removal")

    def test_legacy_recovery_retains_open_inodes_outside_the_linked_worktree(self):
        if os.name == "nt":
            self.skipTest("POSIX open descriptors survive renaming and unlinking")
        Path("price.py").write_bytes(b"old")
        self.git("add", "price.py", cwd=self.repo)
        self.git("commit", "-qm", "Original price", cwd=self.repo)
        checkout = (Path(self.tmp) / "legacy").resolve()
        self.git("worktree", "add", "-b", "legacy-task", str(checkout), cwd=self.repo)
        source = checkout / "price.py"
        git_dir = cmd_symbols.policy.git_path(checkout, "--git-dir")
        journal = git_dir / "orquesta" / "rename-transaction.json"
        storage = journal.parent / "rename-legacy"
        storage.mkdir(parents=True)
        with source.open("r+b", buffering=0) as editor:
            source.rename(storage / "0.before")
            # A v2 process died between moving the original and publishing the replacement.
            cmd_symbols.policy.write_json(journal, {"version": 2, "directory": storage.name,
                "git": cmd_symbols.git_state(checkout), "targets": [
                    {"path": "price.py", "replacement": "unused", "mode": stat.S_IMODE((storage / "0.before").stat().st_mode)}]})
            cmd_symbols.recover(checkout, journal)
            self.assertEqual(source.read_bytes(), b"old")
            self.git("worktree", "remove", "--force", str(checkout), cwd=self.repo)
            editor.write(b"late")
        common = cmd_symbols.policy.git_path(self.repo, "--git-common-dir")
        retained, = (common / "orquesta").glob("rename-*/0.before")
        self.assertEqual(retained.read_bytes(), b"late")

    def test_typescript_declarations_and_separate_runtime_exports_need_manual_review(self):
        self.require_typescript()
        Path("package.json").write_text('{"type":"module"}')
        for label, declaration, runtime in (("common", ".d.cts", ".cjs"), ("es", ".d.mts", ".mjs"), ("module", ".d.ts", ".js")):
            with self.subTest(declaration=declaration):
                typings = Path(label + declaration)
                implementation = Path(label + runtime)
                typings.write_text("export declare function total(): number;\n")
                implementation.write_text("exports.total = () => 9;\n" if runtime == ".cjs" else "export const total = () => 9;\n")
                args = ["rename", f"{typings}:1:25", "--to", "subtotal"]
                preview = self.payload(*args)
                self.assertTrue(preview["incomplete"])
                self.assertIn("subtotal", preview["patch"])
                result = self.invoke(*args, "--apply")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("declaration file", result.stderr)
                self.assertIn("total()", typings.read_text())
                subprocess.run(["node", "--input-type=module", "-e",
                                f'import {{total}} from "./{implementation}"; if (total() !== 9) throw Error();'],
                               check=True, capture_output=True)

    def test_python_special_methods_and_public_wildcard_exports_need_manual_review(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        model = Path("catalog.py")
        model.write_text("class Shelf:\n    def __len__(self): return 7\n")
        args = ["rename", "catalog.py:2:9", "--to", "size"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("special names", self.invoke(*args, "--apply").stderr)
        subprocess.run([sys.executable, "-B", "-c", "from catalog import Shelf; assert len(Shelf()) == 7"],
                       check=True, capture_output=True)
        model.write_text("def total(): return 7\n")
        consumer = Path("consumer.py")
        consumer.write_text("from catalog import *\nassert total() == 7\n")
        args = ["rename", "catalog.py:1:5", "--to", "_total"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("Wildcard import", self.invoke(*args, "--apply").stderr)
        subprocess.run([sys.executable, "-B", str(consumer)], check=True, capture_output=True)

    def test_python_stub_cannot_diverge_from_runtime_on_apply(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        Path("catalog.py").write_text("def total(): return 7\n")
        args = ["rename", "catalog.py:1:5", "--to", "subtotal"]
        for stub in (Path("catalog.pyi"), Path("typings/catalog.pyi")):
            with self.subTest(stub=stub):
                stub.parent.mkdir(exist_ok=True)
                stub.write_text("def total() -> int: ...\n")
                self.assertTrue(self.payload(*args)["incomplete"])
                self.assertIn(str(stub.as_posix()), self.invoke(*args, "--apply").stderr)
                self.assertIn("def total()", stub.read_text())
                self.assertIn("def total()", Path("catalog.py").read_text())
                stub.unlink()
        if os.name != "nt":
            link = Path("catalog.pyi")
            link.symlink_to("missing-external-api.pyi")
            self.assertIn("type stub", self.invoke(*args, "--apply").stderr)
            link.unlink()
        Path("unrelated.pyi").write_text("size: int\n")
        applied = self.payload(*args, "--apply")
        archive = Path(applied["recovery_directory"])
        self.assertEqual((archive / "0.before").read_text(), "def total(): return 7\n")
        subprocess.run([sys.executable, "-B", "-c", "from catalog import subtotal; assert subtotal() == 7"],
                       check=True, capture_output=True)

    def test_python_apply_only_renames_ordinary_direct_module_functions(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        cases = [
            ("class Item:\n    def __init__(self): self.__price = 7\n", "from model import Item\nassert Item()._Item__price == 7\n",
             "model.py:1:7", "Product", "module-level function"),
            ("def cost(total): return total\n", "from model import cost\nassert cost(**dict(total=3)) == 3\n",
             "model.py:1:10", "amount", "module-level function"),
            ("def total(): return 7\n", "from model import *\nassert total() == 7 and len([1]) == 1\n",
             "model.py:1:5", "len", "Wildcard import"),
            ("def total(): return 7\n", "from model import total\nassert total.__name__ == 'to' + 'tal'\n",
             "model.py:1:5", "amount", "direct function call"),
        ]
        for source, consumer, position, name, reason in cases:
            with self.subTest(position=position, name=name):
                Path("model.py").write_text(source)
                Path("consumer.py").write_text(consumer)
                args = ["rename", position, "--to", name]
                preview = self.payload(*args)
                self.assertTrue(preview["incomplete"])
                self.assertTrue(preview["patch"])
                failure = self.invoke(*args, "--apply")
                self.assertNotEqual(failure.returncode, 0)
                self.assertIn(reason, failure.stderr)
                self.assertEqual(Path("model.py").read_text(), source)
                subprocess.run([sys.executable, "-B", "consumer.py"], check=True, capture_output=True)

    def test_typescript_jsx_tags_and_string_execution_remain_preview(self):
        self.require_typescript()
        Path("tsconfig.json").write_text('{"compilerOptions":{"jsx":"preserve","noEmit":true,"module":"NodeNext"}}')
        Path("banner.tsx").write_text("export function Banner() { return null; }\nexport const view = <Banner />;\n")
        args = ["rename", "banner.tsx:1:17", "--to", "button"]
        preview = self.payload(*args)
        self.assertIn("<button", preview["patch"])
        self.assertTrue(preview["incomplete"])
        self.assertIn("JSX tag", self.invoke(*args, "--apply").stderr)
        self.assertIn("<Banner", Path("banner.tsx").read_text())
        Path("banner.tsx").unlink()
        Path("amount.mts").write_text("export const amount = 7;\nif (eval('amount + 1') !== 8) throw Error();\n")
        args = ["rename", "amount.mts:1:14", "--to", "price"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("Dynamic JavaScript", self.invoke(*args, "--apply").stderr)
        subprocess.run(["node", "amount.mts"], check=True, capture_output=True)

    def test_concurrent_new_or_changed_consumer_rolls_back_published_files(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        target = Path("model.py")
        target.write_text("def total(): return 7\n")
        first = Path("consumer.py")
        first.write_text("from model import total\nassert total() == 7\n")
        late = Path("late.py")
        for creating in (False, True):
            with self.subTest(creating=creating):
                if not creating:
                    late.write_text("# No references yet.\n")
                published = []
                publish = cmd_symbols.publish_source
                def concurrent(path, *args):
                    publish(path, *args)
                    published.append(path.name)
                    if set(published) == {target.name, first.name}:
                        self.assertIn("def amount()", target.read_text())
                        self.assertIn("from model import amount", first.read_text())
                        late.write_text("from model import total\nassert total() == 7\n")
                args = mock.Mock(location=(target.name, 1, 5), to="amount", apply=True)
                with mock.patch.object(cmd_symbols, "publish_source", side_effect=concurrent):
                    with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "sources changed"):
                        cmd_symbols.analyze("rename", args)
                self.assertCountEqual(published, [target.name, first.name])
                self.assertEqual(target.read_text(), "def total(): return 7\n")
                self.assertIn("from model import total", first.read_text())
                subprocess.run([sys.executable, "-B", late.name], check=True, capture_output=True)
                late.unlink()

    def test_python_package_export_cannot_hide_an_existing_submodule(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        package = Path("pkg")
        package.mkdir()
        source = package / "__init__.py"
        source.write_text("def total(): return 7\n")
        (package / "amount.py").write_text("value = 13\n")
        Path("consumer.py").write_text("from pkg import amount\nassert amount.value == 13\n")
        args = ["rename", "pkg/__init__.py:1:5", "--to", "amount"]
        preview = self.payload(*args)
        self.assertIn("def amount()", preview["patch"])
        self.assertTrue(preview["incomplete"])
        refused = self.invoke(*args, "--apply")
        self.assertIn("package initializer", refused.stderr)
        self.assertIn("module or package", refused.stderr)
        self.assertIn("consumer.py", refused.stderr)
        self.assertEqual(source.read_text(), "def total(): return 7\n")
        subprocess.run([sys.executable, "-B", "consumer.py"], check=True, capture_output=True)

    def test_python_runner_hooks_and_test_module_definitions_remain_preview(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        test = Path("test_math.py")
        test.write_text("import unittest\ndef total(): return 7\n"
                        "class MathTests(unittest.TestCase):\n"
                        "    def test_number(self): self.assertEqual(total(), 7)\n")
        for destination in ("load_tests", "ordinary"):
            args = ["rename", "test_math.py:2:5", "--to", destination]
            self.assertTrue(self.payload(*args)["incomplete"])
            self.assertIn("test module", self.invoke(*args, "--apply").stderr)
        Path("maths.py").write_text("def total(): return 7\n")
        test.write_text(test.read_text().replace("def total(): return 7", "from maths import total"))
        self.assertTrue(self.payload("rename", "maths.py:1:5", "--to", "load_tests")["incomplete"])
        self.payload("rename", "maths.py:1:5", "--to", "subtotal", "--apply")
        self.assertIn("from maths import subtotal", test.read_text())
        subprocess.run([sys.executable, "-B", "-m", "unittest", test.name], check=True, capture_output=True)

    def test_typescript_escaped_identifier_cannot_capture_renamed_calls(self):
        self.require_typescript()
        target = Path("model.mts")
        target.write_text("export function total() { return 7; }\n")
        consumer = Path("consumer.mts")
        consumer.write_text('import {total} from "./model.mts";\nfunction compute() {\n'
                            + r'  const pr\u0069ce = () => 13;' + '\n  return total();\n}\n'
                            'if (compute() !== 7) throw Error("incorrect binding");\n')
        args = ["rename", "model.mts:1:17", "--to", "price"]
        preview = self.payload(*args)
        self.assertIn("return price()", preview["patch"])
        self.assertTrue(preview["incomplete"])
        refusal = self.invoke(*args, "--apply")
        self.assertNotEqual(refusal.returncode, 0)
        self.assertIn("escaped identifier", refusal.stderr)
        self.assertIn("already resolves to a binding", refusal.stderr)
        self.assertIn("function total()", target.read_text())
        subprocess.run(["node", consumer.name], check=True, capture_output=True)

    def test_typescript_compiler_and_runtime_siblings_cannot_diverge(self):
        self.require_typescript()
        Path("package.json").write_text('{"type":"module"}')
        for typed, runtime, ignore in ((".ts", ".js", False), (".mts", ".mjs", True), (".cts", ".cjs", False),
                                       (".tsx", ".js", False)):
            with self.subTest(typed=typed, runtime=runtime, ignored=ignore):
                source = Path("math" + typed)
                emitted = Path("math" + runtime)
                source.write_text("export function total() { return 7; }\n")
                emitted.write_text("exports.total = () => 7;\n" if runtime == ".cjs" else "export function total() { return 7; }\n")
                if ignore:
                    with Path(".gitignore").open("a") as stream:
                        stream.write(emitted.name + "\n")
                consumer = Path("consumer.mts")
                consumer.write_text(f'import {{total}} from "./{emitted}";\nif (total() !== 7) throw Error();\n')
                args = ["rename", f"{source}:1:17", "--to", "subtotal"]
                preview = self.payload(*args)
                self.assertTrue(preview["patch"])
                self.assertTrue(preview["incomplete"])
                self.assertIn("runtime resolution", self.invoke(*args, "--apply").stderr)
                subprocess.run(["node", consumer.name], check=True, capture_output=True)
                source.unlink()
                emitted.unlink()
                consumer.unlink()

    def test_ignored_runtime_peer_appearing_after_analysis_prevents_apply(self):
        self.require_typescript()
        source, runtime = Path("math.ts"), Path("math.js")
        source.write_text("export function total() { return 7; }\n")
        with Path(".gitignore").open("a") as stream:
            stream.write("math.js\n")
        engine = cmd_symbols.engine_report
        def create_runtime(*args):
            report = engine(*args)
            self.assertIsNone(report["configuration_inputs"][str(runtime.resolve())])
            runtime.write_text("export function total() { return 11; }\n")
            return report
        with mock.patch.object(cmd_symbols, "engine_report", side_effect=create_runtime):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "runtime source changed"):
                cmd_symbols.analyze("rename", mock.Mock(location=(source.name, 1, 17), to="subtotal", apply=True))
        self.assertIn("function total()", source.read_text())
        self.assertIn("return 11", runtime.read_text())

    def test_python_normalized_attribute_must_not_be_left_on_a_consumer(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source, consumer = Path("support.py"), Path("consumer.py")
        source.write_text("def total(): return 7\n")
        consumer.write_text("import support\nassert support.ｔｏｔａｌ() == 7\n", encoding="utf-8")
        args = ["rename", "support.py:1:5", "--to", "subtotal"]
        self.assertTrue(self.payload(*args)["incomplete"])
        refusal = self.invoke(*args, "--apply")
        self.assertIn("non-ASCII identifier", refusal.stderr)
        subprocess.run([sys.executable, "-B", consumer.name], check=True, capture_output=True)
        consumer.write_text("import support\nassert f'{support.ｔｏｔａｌ()}' == '7'\n", encoding="utf-8")
        self.assertTrue(self.payload(*args)["incomplete"])
        consumer.write_text("import support\n# ｔｏｔａｌ is only in a comment here.\n"
                            "assert support.total() == 7 and '🚢'\n", encoding="utf-8")
        self.payload(*args, "--apply")
        subprocess.run([sys.executable, "-B", consumer.name], check=True, capture_output=True)

    def test_imported_pytest_prefix_cannot_turn_a_helper_into_a_collected_test(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source, consumer = Path("pricing.py"), Path("test_pricing.py")
        source.write_text("def price(cents): return cents + 1\n")
        consumer.write_text("from pricing import price\n\ndef test_value():\n    assert price(5) == 6\n")
        args = ["rename", "pricing.py:1:5", "--to", "testPrice"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("convention-based names", self.invoke(*args, "--apply").stderr)
        self.assertIn("from pricing import price", consumer.read_text())
        self.payload("rename", "pricing.py:1:5", "--to", "unitPrice", "--apply")
        self.assertIn("from pricing import unitPrice", consumer.read_text())
        pytest = shutil.which("pytest")
        if pytest:
            result = subprocess.run([pytest, "-q", "--collect-only", consumer.name], capture_output=True, text=True,
                                    env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("1 test collected", result.stdout)

    def test_custom_pytest_collection_requires_preview(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source, consumer = Path("pricing.py"), Path("test_pricing.py")
        source.write_text("def price(cents): return cents + 1\n")
        config = Path("pytest.ini")
        hooks = Path("conftest.py")
        cases = [
            (config, "[pytest]\npython_functions = check*\n", "checkValue"),
            (Path("pyproject.toml"), '[tool.pytest.ini_options]\npython_functions = ["check*"]\n', "checkValue"),
            (hooks, 'import pytest\ndef pytest_pycollect_makeitem(collector, name, obj):\n'
                    '    if name.startswith("check") and callable(obj):\n'
                    '        return pytest.Function.from_parent(collector, name=name)\n', "test_value"),
        ]
        args = ["rename", "pricing.py:1:5", "--to", "checkPrice"]
        pytest = shutil.which("pytest")
        for settings, text, test_name in cases:
            with self.subTest(settings=settings):
                settings.write_text(text)
                consumer.write_text(f"from pricing import price\n\ndef {test_name}(): assert price(5) == 6\n")
                preview = self.payload(*args)
                self.assertIn("def checkPrice", preview["patch"])
                self.assertTrue(preview["incomplete"])
                refused = self.invoke(*args, "--apply")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("pytest collection", refused.stderr)
                if pytest:
                    subprocess.run([pytest, "-q", consumer.name], check=True, capture_output=True,
                                   env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
                settings.unlink()
        config.write_text("[pytest]\naddopts = -q\ntestpaths = .\n")
        self.payload(*args, "--apply")
        self.assertIn("from pricing import checkPrice", consumer.read_text())

    def test_new_ignored_pytest_configuration_invalidates_rename(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source, config = Path("pricing.py"), Path("pytest.ini")
        source.write_text("def price(cents): return cents + 1\n")
        with Path(".gitignore").open("a") as stream:
            stream.write("pytest.ini\n")
        engine = cmd_symbols.engine_report
        def configure_collection(*args):
            report = engine(*args)
            self.assertIsNone(report["configuration_inputs"][str(config.resolve())])
            config.write_text("[pytest]\npython_functions = check*\n")
            return report
        with mock.patch.object(cmd_symbols, "engine_report", side_effect=configure_collection):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "pytest collection configuration changed"):
                cmd_symbols.analyze("rename", mock.Mock(location=(source.name, 1, 5), to="checkPrice", apply=True))
        self.assertIn("def price(", source.read_text())

    def test_python_conditional_imports_require_complete_lexical_coverage(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        apple, other, consumer = Path("apple.py"), Path("other.py"), Path("consumer.py")
        apple.write_text("def total(): return 7\n")
        other.write_text("def total(): return 11\n")
        consumer.write_text("import sys\nif sys.platform == 'darwin':\n    from apple import total\n"
                            "else:\n    from other import total\nassert total() in (7, 11)\n")
        args = ["rename", "apple.py:1:5", "--to", "subtotal"]
        impact = self.payload("impact", "apple.py:1:5")
        self.assertIn(apple.name, {ref["path"] for ref in impact["references"]})
        preview = self.payload(*args)
        self.assertIn("def subtotal", preview["patch"])
        self.assertTrue(preview["incomplete"])
        self.assertIn("identifier outside", self.invoke(*args, "--apply").stderr)
        subprocess.run([sys.executable, "-B", consumer.name], check=True, capture_output=True)
        # A separate, genuine homonym also needs manual verification.
        consumer.write_text("from apple import total\nassert total() == 7\n")
        self.assertTrue(self.payload(*args)["incomplete"])
        other.unlink()
        self.payload(*args, "--apply")
        subprocess.run([sys.executable, "-B", consumer.name], check=True, capture_output=True)

    def test_typescript_conditional_package_resolution_cannot_diverge(self):
        self.require_typescript()
        package, src, runtime, consumer = map(Path, ["package.json", "types.mts", "runtime.mts", "consumer.mts"])
        src.write_text("export function total() { return 7; }\n")
        runtime.write_text("export function total() { return 11; }\n")
        package.write_text(json.dumps({"type": "module", "imports": {"#prices": {
            "types": "./types.mts", "default": "./runtime.mts"}}}))
        consumer.write_text('import { total } from "#prices";\nif (total() !== 11) throw Error();\n')
        args = ["rename", "types.mts:1:17", "--to", "subtotal"]
        preview = self.payload(*args)
        self.assertTrue(preview["incomplete"])
        self.assertIn("function subtotal", preview["patch"])
        self.assertIn("module resolution", self.invoke(*args, "--apply").stderr)
        subprocess.run(["node", consumer.name], check=True, capture_output=True)
        package.write_text('{"type":"module"}')
        consumer.write_text('import { total } from "./types.mts";\nif (total() !== 7) throw Error();\n')
        self.payload(*args, "--apply")
        subprocess.run(["node", consumer.name], check=True, capture_output=True)

    def test_typescript_custom_resolution_and_late_manifests_require_preview(self):
        self.require_typescript()
        folder = Path("app")
        folder.mkdir()
        model, consumer = folder / "prices.mts", folder / "consumer.mts"
        model.write_text("export function total() { return 7; }\n")
        consumer.write_text('import { total } from "./prices.mts";\nif (total() !== 7) throw Error();\n')
        args = ["rename", "app/prices.mts:1:17", "--to", "subtotal"]
        config = Path("tsconfig.json")
        for options in ({"moduleSuffixes": [""]}, {"paths": {"#prices": ["./app/prices.mts"]}}):
            with self.subTest(options=options):
                config.write_text(json.dumps({"compilerOptions": {**options, "module": "NodeNext", "noEmit": True}}))
                self.assertIn("Custom TypeScript module resolution", self.invoke(*args, "--apply").stderr)
        config.unlink()
        manifest = folder / "package.json"
        with Path(".gitignore").open("a") as stream:
            stream.write("app/package.json\n")
        engine = cmd_symbols.engine_report
        def introduce_manifest(*call):
            report = engine(*call)
            self.assertFalse(report["incomplete"], report["warnings"])
            self.assertIsNone(report["configuration_inputs"][str(manifest.resolve())])
            manifest.write_text('{"exports":"./other.mts"}')
            return report
        with mock.patch.object(cmd_symbols, "engine_report", side_effect=introduce_manifest):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "TypeScript configuration changed"):
                cmd_symbols.analyze("rename", mock.Mock(location=(model.as_posix(), 1, 17), to="subtotal", apply=True))
        self.assertIn("function total", model.read_text())

    def test_off_tree_pytest_configuration_and_opaque_checks_require_preview(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source, test, config = Path("pricing.py"), Path("test_pricing.py"), Path("ci/pytest.ini")
        source.write_text("def price(cents): return cents + 1\n")
        test.write_text("import unittest\nfrom pricing import price\n\ndef checkValue(): assert price(5) == 6\n"
                        "\nclass PricingTests(unittest.TestCase):\n    def test_value(self): self.assertEqual(price(5), 6)\n")
        config.parent.mkdir()
        config.write_text("[pytest]\npython_functions = check*\n")
        policy_file = Path(cmd_symbols.policy.POLICY_FILE)
        def use(command):
            policy_file.write_text(json.dumps({"version": 1, "checks": [
                {"id": "tests", "paths": ["**"], "command": command}]}))
        args = ["rename", "pricing.py:1:5", "--to", "checkPrice"]
        use(["pytest", "-c", config.as_posix(), test.name])
        pytest = shutil.which("pytest")
        if pytest:
            subprocess.run([pytest, "-q", "-c", config.as_posix(), test.name], check=True,
                           capture_output=True, env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
        self.git("add", config.as_posix(), cwd=self.repo)
        self.assertIn("pytest collection", self.invoke(*args, "--apply").stderr)
        self.git("rm", "--cached", config.as_posix(), cwd=self.repo)
        with Path(".gitignore").open("a") as stream:
            stream.write("ci/\n")
        use(["pytest", "-q", test.name])
        self.assertIn("pytest collection", self.invoke(*args, "--apply").stderr)
        config.rename(config.with_name("ci-only.ini"))
        use(["pytest", "-c", "ci/ci-only.ini", test.name])
        self.assertIn("pytest collection", self.invoke(*args, "--apply").stderr)
        use(["sh", "-c", "pytest -c ci/ci-only.ini test_pricing.py"])
        self.assertIn("pytest collection", self.invoke(*args, "--apply").stderr)
        self.assertIn("from pricing import price", test.read_text())
        use(["python", "-m", "pytest", "-q", test.name])
        with mock.patch.dict(self.env, {"PYTEST_ADDOPTS": "-o python_functions=check*"}):
            self.assertIn("pytest collection", self.invoke(*args, "--apply").stderr)
        use(["pytest", "-q", test.name] if pytest else ["python", "-m", "unittest", "discover", "-s", ".", "-p", test.name])
        self.apply_with_project_checks(args, "tests", source.name, test.name)
        self.assertIn("from pricing import checkPrice", test.read_text())

    def test_new_nested_ignored_collection_inputs_abort_publication(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("pricing.py")
        source.write_text("def price(cents): return cents + 1\n")
        with Path(".gitignore").open("a") as stream:
            stream.write("ci/\n")
        late = Path("ci/new/settings/pytest.ini")
        publish = cmd_symbols.publish_source
        def add_config(*args):
            publish(*args)
            late.parent.mkdir(parents=True)
            late.write_text("[pytest]\npython_functions = check*\n")
        with mock.patch.object(cmd_symbols, "publish_source", side_effect=add_config):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "pytest collection configuration changed"):
                cmd_symbols.analyze("rename", mock.Mock(location=(source.name, 1, 5), to="checkPrice", apply=True))
        self.assertIn("def price(", source.read_text())
        self.assertTrue(late.is_file())

    def test_new_local_policy_override_invalidates_rename(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("pricing.py")
        source.write_text("def price(cents): return cents + 1\n")
        local = cmd_symbols.policy.local_policy_path(self.repo)
        engine = cmd_symbols.engine_report
        def change_command(*args):
            report = engine(*args)
            self.assertFalse(report["incomplete"], report["warnings"])
            cmd_symbols.policy.write_json(local, {"version": 1, "checks": [
                {"id": "ci", "paths": ["**"], "command": ["pytest", "-o", "python_functions=check*"]}]})
            return report
        with mock.patch.object(cmd_symbols, "engine_report", side_effect=change_command), \
                mock.patch.object(cmd_symbols.policy, "run_check", wraps=cmd_symbols.policy.run_check) as runner:
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "pytest collection configuration changed"):
                cmd_symbols.analyze("rename", mock.Mock(location=(source.name, 1, 5), to="checkPrice", apply=True))
            runner.assert_not_called()
        self.assertIn("def price(", source.read_text())

    def test_sparse_linked_worktree_cannot_rename_without_its_tracked_caller(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        Path("pricing.py").write_text("def price(): return 7\n")
        Path("visible").mkdir()
        Path("visible/included.txt").write_text("included\n")
        Path("outside").mkdir()
        Path("outside/caller.py").write_text("from pricing import price\nassert price() == 7\n")
        self.git("add", ".", cwd=self.repo)
        self.git("commit", "-qm", "Tracked caller", cwd=self.repo)
        checkout = (Path(self.tmp) / "sparse").resolve()
        self.git("worktree", "add", "-b", "sparse-rename", str(checkout), cwd=self.repo)
        self.repo = checkout
        os.chdir(checkout)
        self.git("sparse-checkout", "set", "--cone", "--sparse-index", "visible", cwd=checkout)
        self.assertFalse(Path("outside/caller.py").exists())
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        preview = self.payload(*args)
        self.assertTrue(preview["incomplete"])
        self.assertIn("def subtotal", preview["patch"])
        self.assertIn("sparse checkout", self.invoke(*args, "--apply").stderr)
        self.assertIn("def price(", Path("pricing.py").read_text())
        self.git("sparse-checkout", "disable", cwd=checkout)
        subprocess.run([sys.executable, "-B", "-m", "outside.caller"], check=True, capture_output=True)
        self.payload(*args, "--apply")
        subprocess.run([sys.executable, "-B", "-m", "outside.caller"], check=True, capture_output=True)

    def test_missing_or_staged_deleted_tracked_typescript_sources_require_preview(self):
        self.require_typescript()
        Path("model.mts").write_text("export function price() { return 7; }\n")
        missing = Path("caller.mts")
        missing.write_text('import { price } from "./model.mts";\nprice();\n')
        self.git("add", "model.mts", missing.name, cwd=self.repo)
        self.git("commit", "-qm", "Tracked sources", cwd=self.repo)
        missing.unlink()
        args = ["rename", "model.mts:1:17", "--to", "subtotal"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn(missing.name, self.invoke(*args, "--apply").stderr)
        self.git("add", "-u", cwd=self.repo)
        self.assertIn(missing.name, self.invoke(*args, "--apply").stderr)
        self.git("restore", "--staged", "--worktree", "--", missing.name, cwd=self.repo)
        ignored = Path(".venv/another.mts")
        ignored.parent.mkdir()
        ignored.write_text('import { price } from "../model.mts";\nprice();\n')
        self.git("add", "-f", ignored.as_posix(), cwd=self.repo)
        self.assertIn(ignored.as_posix(), self.invoke(*args, "--apply").stderr)
        self.assertIn("function price(", Path("model.mts").read_text())

    def test_uninitialized_submodule_cannot_hide_consumers(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        dependency = self.git_repo(str(Path(self.tmp) / "dependency"), remote=False)
        (Path(dependency) / "caller.py").write_text("from pricing import price\nprice()\n")
        self.git("add", "caller.py", cwd=dependency)
        self.git("commit", "-qm", "Consumer", cwd=dependency)
        Path("pricing.py").write_text("def price(): return 7\n")
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", dependency, "vendor/pkg", cwd=self.repo)
        self.git("add", "pricing.py", cwd=self.repo)
        self.git("commit", "-qm", "Add submodule", cwd=self.repo)
        self.git("submodule", "deinit", "-f", "--", "vendor/pkg", cwd=self.repo)
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("submodule", self.invoke(*args, "--apply").stderr)
        self.assertIn("def price(", Path("pricing.py").read_text())

    def test_skip_worktree_bit_set_during_publication_rolls_back(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source, hidden = Path("pricing.py"), Path(".venv/notes.txt")
        source.write_text("def price(): return 7\n")
        hidden.parent.mkdir()
        hidden.write_text("fixture\n")
        self.git("add", source.name, cwd=self.repo)
        self.git("add", "-f", hidden.as_posix(), cwd=self.repo)
        self.git("commit", "-qm", "Full worktree", cwd=self.repo)
        publish = cmd_symbols.publish_source
        def hide_during_publication(*args):
            publish(*args)
            self.git("update-index", "--skip-worktree", hidden.as_posix(), cwd=self.repo)
        args = mock.Mock(location=(source.name, 1, 5), to="subtotal", apply=True)
        with mock.patch.object(cmd_symbols, "publish_source", side_effect=hide_during_publication):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "skip-worktree"):
                cmd_symbols.analyze("rename", args)
        self.assertIn("def price(", source.read_text())
        self.assertTrue(hidden.is_file())
        self.assertIn("skip-worktree", self.invoke("rename", "pricing.py:1:5", "--to", "subtotal", "--apply").stderr)

    def test_python_gui_and_nonstandard_sources_cannot_be_left_with_stale_imports(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("pricing.py")
        source.write_text("def price(): return 7\n")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        for name in ("viewer.pyw", "viewer.PYW", "extension.pyx", "notebook.ipynb", "run-pricing", "run-delayed"):
            with self.subTest(name=name):
                caller = Path(name)
                program = "from pricing import price\nassert price() == 7\n"
                if caller.suffix == ".ipynb":
                    caller.write_text(json.dumps({"nbformat": 4, "nbformat_minor": 0, "metadata": {}, "cells": [{
                        "cell_type": "code", "metadata": {}, "source": [program], "execution_count": None, "outputs": []}]}))
                elif name == "run-delayed":
                    caller.write_text(("# introductory comment\n" * 300) + program)
                else:
                    caller.write_text("#!/usr/bin/env python3\n" + program)
                self.git("add", "--", name, cwd=self.repo)
                preview = self.payload(*args)
                self.assertTrue(preview["incomplete"])
                self.assertIn("def subtotal", preview["patch"])
                self.assertIn(name, self.invoke(*args, "--apply").stderr)
                if name in ("viewer.pyw", "run-pricing"):
                    subprocess.run([sys.executable, "-B", name], check=True, capture_output=True)
                self.git("rm", "-f", "--", name, cwd=self.repo)
        self.payload(*args, "--apply")
        self.assertIn("def subtotal()", source.read_text())

    def assert_loads_empty_suite(self, selector):
        result = subprocess.run([sys.executable, "-B", "-m", "unittest", selector], capture_output=True, text=True)
        # The selector must resolve to the deliberately empty TestSuite.
        # unittest returns 5 for this fixture on newer Python releases.
        self.assertIn(result.returncode, (0, 5), result.stderr)
        self.assertIn("Ran 0 tests", result.stderr)

    def test_runner_selectors_cannot_leave_python_entrypoints_unresolvable(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("pricing.py")
        source.write_text("import unittest\n\ndef cases(): return unittest.TestSuite()\n")
        checks = Path(cmd_symbols.policy.POLICY_FILE)
        def command(args, paths=None):
            checks.write_text(json.dumps({"version": 1, "checks": [
                {"id": "python", "command": args, "paths": paths or ["**"]}]}))
        args = ["rename", "pricing.py:3:5", "--to", "suiteFactory"]
        command(["python", "-m", "unittest", "pricing.cases"])
        self.assert_loads_empty_suite("pricing.cases")
        preview = self.payload(*args)
        self.assertIn("def suiteFactory", preview["patch"])
        self.assertTrue(preview["incomplete"])
        self.assertIn("policy command", self.invoke(*args, "--apply").stderr)
        command(["python", "-m", "unittest", "pricing.cases"], paths=["other/**"])
        self.assertIn("policy command", self.invoke(*args, "--apply").stderr)
        command(["python", "-m", "pytest", "pricing.py::cases"])
        self.assertIn("policy command", self.invoke(*args, "--apply").stderr)
        Path("test_price.py").write_text("import unittest\nfrom pricing import cases\n\nclass FactoryTests(unittest.TestCase):\n"
                                         "    def test_value(self): self.assertEqual(cases().countTestCases(), 0)\n")
        command(["python", "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"])
        self.apply_with_project_checks(args, "python", source.name, "test_price.py")
        self.assertIn("from pricing import suiteFactory", Path("test_price.py").read_text())

    def test_declared_python_package_entry_points_survive_rename_preview(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        Path("pricing.py").write_text("def price(): return 7\n")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        for filename, declaration in [
            ("pyproject.toml", '[project.scripts]\nprice-cli = "pricing:price"\n'),
            ("setup.cfg", "[options.entry_points]\nconsole_scripts =\n  price-cli = pricing:price\n"),
            ("pyproject.toml", '[project]\ndynamic = ["entry-points"]\n'),
        ]:
            with self.subTest(filename=filename, declaration=declaration):
                config = Path(filename)
                config.write_text(declaration)
                self.assertIn("package entry points", self.invoke(*args, "--apply").stderr)
                config.unlink()
        subprocess.run([sys.executable, "-B", "-c", "from importlib.metadata import EntryPoint; "
                        "assert EntryPoint('price-cli','pricing:price','console_scripts').load()() == 7"],
                       check=True, capture_output=True)
        self.payload(*args, "--apply")

    def test_existing_dotted_file_does_not_prove_unittest_loads_that_file(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("pricing.py")
        source.write_text("import unittest\n\ndef cases(): return unittest.TestSuite()\n")
        Path("pricing.cases.py").write_text("# unittest transforms this argument into pricing.cases\n")
        entry = ["python", "-m", "unittest", "pricing.cases.py"]
        Path(".orquesta.json").write_text(json.dumps({"version": 1, "checks": [
            {"id": "suite", "paths": ["**"], "command": entry}]}))
        self.assert_loads_empty_suite(entry[-1])
        args = ["rename", "pricing.py:3:5", "--to", "suiteFactory"]
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("policy command", self.invoke(*args, "--apply").stderr)
        self.assertIn("def cases()", source.read_text())

    def test_npm_inline_commands_and_nested_launchers_require_preview(self):
        self.require_typescript()
        model = Path("pricing.mts")
        model.write_text("export function price() { return 7; }\n")
        project = Path("package.json")
        direct = "node --test pricing.test.mts"
        Path("pricing.test.mts").write_text('import { price } from "./pricing.mts";\nif (price() !== 7) throw Error();\n')
        args = ["rename", "pricing.mts:1:17", "--to", "subtotal"]
        inline = 'node --input-type=module -e "import {price} from \'./pricing.mts\'; price()"'
        project.write_text(json.dumps({"scripts": {"test": inline}}))
        subprocess.run(["npm", "test", "--silent"], check=True, capture_output=True)
        self.assertTrue(self.payload(*args)["incomplete"])
        self.assertIn("package.json", self.invoke(*args, "--apply").stderr)
        project.write_text(json.dumps({"scripts": {"test": direct}}))
        self.git("add", "--", project.name, model.name, "pricing.test.mts", cwd=self.repo)
        self.git("commit", "-qm", "Configure a direct Node test", cwd=self.repo)
        nested = Path("ci/tools/package.json")
        nested.parent.mkdir(parents=True)
        nested.write_text(json.dumps({"scripts": {"check": "node -e \"import('./lib.mts')\""}}))
        self.assertIn(nested.as_posix(), self.invoke(*args, "--apply").stderr)
        nested.unlink()
        runner = Path("ci/dispatch.yaml")
        runner.write_text("run: node --input-type=module -e 'import {price} from \"./pricing.mts\"'\n")
        self.assertIn(runner.as_posix(), self.invoke(*args, "--apply").stderr)
        runner.unlink()
        runner = Path("vite.config.mts")
        runner.write_text("export default {};\n")
        self.assertIn(runner.name, self.invoke(*args, "--apply").stderr)
        runner.unlink()
        result = self.payload(*args, "--apply")
        self.assertIn(("test", "pass"), [(c["id"], c["status"]) for c in result["verification"]["checks"]])
        subprocess.run(["npm", "test", "--silent"], check=True, capture_output=True)

    def test_new_runtime_manifest_after_publication_rolls_back_typescript_edits(self):
        self.require_typescript()
        root_module = Path("pricing.mts")
        root_module.write_text("export function price() { return 7; }\n")
        manifest = Path("tools/package.json")
        publish = cmd_symbols.publish_source
        def add_manifest(*args):
            publish(*args)
            manifest.parent.mkdir()
            manifest.write_text(json.dumps({"scripts": {"ci": "node -e 0"}}))
        with mock.patch.object(cmd_symbols, "publish_source", side_effect=add_manifest):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "sources changed"):
                cmd_symbols.analyze("rename", mock.Mock(location=(root_module.name, 1, 17), to="subtotal", apply=True))
        self.assertIn("function price(", root_module.read_text())
        self.assertTrue(manifest.is_file())

    def test_typescript_service_accepts_the_case_sensitive_host_contract(self):
        self.require_typescript()
        model = Path("pricing.mts")
        model.write_text("export function price() { return 7; }\n")
        Path("pricing.test.mts").write_text('import { price } from "./pricing.mts";\nif (price() !== 7) throw Error();\n')
        # Exercise this branch on CI filesystems with either case policy. The
        # project still uses the actual installed TypeScript language service.
        preload = Path(self.tmp) / "case-sensitive.cjs"
        library = json.dumps(str(self.repo / "node_modules/typescript"))
        preload.write_text(f"require({library}).sys.useCaseSensitiveFileNames = true;\n")
        with mock.patch.dict(self.env, {"NODE_OPTIONS": "--require=" + json.dumps(str(preload))}):
            impact = self.payload("impact", "pricing.mts:1:17")
            self.assertEqual(impact["tests"], ["pricing.test.mts"])
            self.payload("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply")
        subprocess.run(["node", "--test", "pricing.test.mts"], check=True, capture_output=True)

    def test_pytest_text_doctest_cannot_keep_an_old_import(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("pricing.py")
        source.write_text("def price(): return 7\n")
        doc = Path("test_pricing.txt")
        doc.write_text("Price example\n\n    >>> from pricing import price\n    >>> price()\n    7\n")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        pytest = shutil.which("pytest")
        if pytest:
            result = subprocess.run([pytest, "-q"], env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONPATH": str(self.repo)},
                                    capture_output=True, text=True, check=True)
            self.assertIn("1 passed", result.stdout)
        for sources in ("tracked", "ignored"):
            with self.subTest(sources=sources):
                if sources == "tracked":
                    self.git("add", doc.name, cwd=self.repo)
                else:
                    self.git("rm", "--cached", doc.name, cwd=self.repo)
                    with Path(".gitignore").open("a") as stream:
                        stream.write("test_pricing.txt\n")
                self.assertTrue(self.payload(*args)["incomplete"])
                self.assertIn("doctest", self.invoke(*args, "--apply").stderr)
                self.assertIn("def price()", source.read_text())
        doc.unlink()
        Path("guide.md").write_text("An ordinary prose mention of price.\n")
        self.payload(*args, "--apply")

    def test_index_modes_and_windows_untracked_launchability(self):
        self.git("add", ".gitignore", cwd=self.repo)
        plain, launcher = Path("notes.txt"), Path("hook.cmd")
        plain.write_text("plain notes\n")
        launcher.write_text("@echo off\n")
        with mock.patch.object(sys, "platform", "win32"), mock.patch.dict(os.environ, {"PATHEXT": ".EXE;.CMD;.BAT"}), \
                mock.patch.object(cmd_symbols.os, "access", return_value=True):
            _, warnings, _ = cmd_symbols.source_inventory(self.repo, {".py", ".pyi"})
            self.assertNotIn(".gitignore", " ".join(warnings))
            self.assertNotIn("notes.txt", " ".join(warnings))
            self.assertIn("hook.cmd", " ".join(warnings))
            with mock.patch.dict(os.environ, {"PATHEXT": ".EXE;.TXT"}):
                _, warnings, _ = cmd_symbols.source_inventory(self.repo, {".py", ".pyi"})
                self.assertIn("notes.txt", " ".join(warnings))
            self.git("update-index", "--chmod=+x", ".gitignore", cwd=self.repo)
            _, warnings, _ = cmd_symbols.source_inventory(self.repo, {".py", ".pyi"})
            self.assertIn(".gitignore", " ".join(warnings))

    def test_npm_lockfile_preserves_a_real_typescript_test_and_compiler(self):
        self.require_typescript()
        source, consumer = Path("pricing.mts"), Path("pricing.test.mts")
        source.write_text("export function price() { return 7; }\n")
        consumer.write_text('import { price } from "./pricing.mts";\nif (price() !== 7) throw Error();\n')
        Path("package.json").write_text(json.dumps({"name":"pricing-fixture", "version":"1.0.0", "private": True,
            "type":"module", "scripts":{"test":"node --test pricing.test.mts"},
            "devDependencies":{"typescript":"file:" + os.environ["ORQUESTA_TEST_TYPESCRIPT"]}}))
        subprocess.run(["npm", "install", "--package-lock-only", "--offline", "--ignore-scripts", "--no-audit", "--no-fund"],
                       check=True, capture_output=True)
        lock = Path("package-lock.json")
        self.assertIn("typescript", lock.read_text())
        self.git("add", "package.json", lock.name, source.name, consumer.name, cwd=self.repo)
        self.git("commit", "-qm", "Lock dependencies and configure the project test", cwd=self.repo)
        subprocess.run(["npm", "test", "--silent"], check=True, capture_output=True)
        args = ["rename", "pricing.mts:1:17", "--to", "subtotal"]
        self.assertFalse(self.payload(*args)["incomplete"])
        result = self.payload(*args, "--apply")
        self.assertIn(("test", "pass"), [(c["id"], c["status"]) for c in result["verification"]["checks"]])
        subprocess.run(["npm", "test", "--silent"], check=True, capture_output=True)
        self.assertIn("import { subtotal }", consumer.read_text())
        self.assertEqual(self.git("diff", "--", lock.name, cwd=self.repo), "")

    def test_dependency_lock_recognition_keeps_launchers_and_unknown_formats_in_preview(self):
        self.require_typescript()
        Path("model.mts").write_text("export function price() { return 7 }\n")
        args = ["rename", "model.mts:1:17", "--to", "subtotal"]
        for filename, body in [
                ("npm-shrinkwrap.json", '{"lockfileVersion":3,"packages":{}}'),
                ("pnpm-lock.yaml", "lockfileVersion: '9.0'\n\nsettings:\n  autoInstallPeers: true\n"),
                ("yarn.lock", "# THIS IS AN AUTOGENERATED FILE. DO NOT EDIT THIS FILE DIRECTLY.\n# yarn lockfile v1\n")]:
            with self.subTest(filename=filename):
                lock = Path(filename)
                lock.write_text(body)
                self.assertFalse(self.payload(*args)["incomplete"])
                lock.write_text("#!/bin/sh\n# yarn lockfile v1\nrun_this_script\n")
                self.assertIn(filename, self.invoke(*args, "--apply").stderr)
                lock.write_text(body)
                self.git("add", "--", filename, cwd=self.repo)
                self.git("update-index", "--chmod=+x", filename, cwd=self.repo)
                self.assertIn(filename, self.invoke(*args, "--apply").stderr)
                self.git("rm", "-f", "--", filename, cwd=self.repo)

    def test_new_ignored_text_doctest_after_publication_rolls_back(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        source = Path("pricing.py")
        source.write_text("def price(): return 7\n")
        with Path(".gitignore").open("a") as stream:
            stream.write("examples/\n")
        late = Path("examples/test_hidden.txt")
        publish = cmd_symbols.publish_source
        def introduce_doctest(*args):
            publish(*args)
            late.parent.mkdir()
            late.write_text(">>> from pricing import price\n>>> price()\n7\n")
        with mock.patch.object(cmd_symbols, "publish_source", side_effect=introduce_doctest):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "pytest collection configuration changed"):
                cmd_symbols.analyze("rename", mock.Mock(location=(source.name, 1, 5), to="subtotal", apply=True))
        self.assertTrue(late.is_file())
        self.assertIn("def price()", source.read_text())

    def test_unstaged_launcher_mode_and_nonexecutable_python_shebang(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        Path("pricing.py").write_text("def price(): return 7\n")
        script = Path("fixture.txt")
        script.write_text("#!/usr/bin/env python3\nfrom pricing import price\nassert price() == 7\n")
        script.chmod(0o644)
        self.git("add", script.name, cwd=self.repo)
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        for mode in (0o755, 0o644):
            with self.subTest(mode=mode):
                script.chmod(mode)
                self.assertTrue(self.payload(*args)["incomplete"])
                self.assertIn(script.name, self.invoke(*args, "--apply").stderr)
                subprocess.run([sys.executable, "-B", script.name], check=True, capture_output=True)
        if os.name != "nt":
            script.write_text("plain text\n")
            script.chmod(0o755)
            self.assertIn(script.name, self.invoke(*args, "--apply").stderr)
            script.chmod(0o644)
            self.payload(*args, "--apply")

    def test_doctest_newlines_expected_output_and_independent_examples(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        Path("pricing.py").write_text("def price(): return 7\n")
        text = Path("test_pricing.txt")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        for encoding, sep in (("utf-8", "\r"), ("utf-8-sig", "\r\n"), ("utf-16", "\r")):
            with self.subTest(encoding=encoding):
                text.write_bytes(sep.join(["Heading", "", ">>> from pricing import price", ">>> price()", "7", ""]).encode(encoding))
                pytest = shutil.which("pytest")
                if pytest:
                    result = subprocess.run([pytest, "-q", "-o", "doctest_encoding=" + encoding],
                                            env={**os.environ, "PYTHONPATH": str(self.repo), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
                                            capture_output=True, text=True, check=True)
                    self.assertIn("1 passed", result.stdout)
                preview = self.payload(*args)
                self.assertTrue(preview["incomplete"])
                self.assertIn("doctest", " ".join(preview["warnings"]))
                self.assertIn("doctest", self.invoke(*args, "--apply").stderr)
        text.unlink()
        guide = Path("README.md")
        guide.write_text("Price example\n\n>>> 2 + 2  # price\n4\n>>> 'price'\n'price'\n")
        Path(".orquesta.json").write_text(json.dumps({"version": 1, "checks": [
            {"id": "unit", "paths": ["**"], "command": ["python", "-m", "unittest", "discover"]}]}))
        self.assertFalse(self.payload(*args)["incomplete"])
        guide.write_text("Example\n\n>>> import pricing\n>>> getattr(pricing, 'pr' + 'ice')()\n7\n")
        self.assertIn("doctest", self.invoke(*args, "--apply").stderr)
        guide.write_text("Example\n\n>>> 2 + 2\n4\n")
        Path("test_pricing.py").write_text("import unittest\nfrom pricing import price\n\nclass PricingTests(unittest.TestCase):\n"
                                          "    def test_value(self): self.assertEqual(price(), 7)\n")
        self.apply_with_project_checks(args, "unit", "pricing.py", "test_pricing.py", "README.md")

    def test_compiler_parsed_jsonc_configuration_allows_a_direct_typescript_rename(self):
        self.require_typescript()
        source = Path("pricing.mts")
        source.write_text("export function price() { return 7; }\n")
        Path("pricing.test.mts").write_text('import { price } from "./pricing.mts";\nif (price() !== 7) throw Error();\n')
        conf = Path("tsconfig.json")
        config_text = '{\n  // price is only in this comment\n  "compilerOptions": { "module": "NodeNext", "noEmit": true, },\n}\n'
        args = ["rename", "pricing.mts:1:17", "--to", "subtotal"]
        conf.write_text(config_text.replace('"noEmit": true', '"noEmit": true, "outDir": "./price"'))
        self.assertIn("symbol name", self.invoke(*args, "--apply").stderr)
        for encoding in ("utf-8-sig", "utf-16"):
            with self.subTest(encoding=encoding):
                conf.write_bytes(config_text.encode(encoding))
                preview = self.payload(*args)
                self.assertFalse(preview["incomplete"], preview["warnings"])
        self.payload(*args, "--apply")
        subprocess.run(["node", "--test", "pricing.test.mts"], check=True, capture_output=True)

    def test_compiler_offsets_edit_only_the_binding_with_mixed_physical_lines(self):
        self.require_typescript()
        model, consumer = Path("pricing.mts"), Path("pricing.test.mts")
        program = "// header\rexport function price() { return 7; }\n//              price is historical\r\n"
        use = '/* 🚀 */ import { price } from "./pricing.mts";\u2028if (price() !== 7) throw Error();\r//  price historical\n'
        # A stable declaration used to produce a successful patch that renamed
        # a later same-column comment instead of the caller after CR.
        model.write_text("export function price() { return 7; }\n")
        consumer.write_bytes(b'import { price } from "./pricing.mts";\n// heading\r  price();\n//price is historical\n')
        preview = self.payload("rename", "pricing.mts:1:17", "--to", "subtotal")
        self.assertIn("\r  subtotal();", preview["patch"])
        self.assertNotIn("//subtotal is historical", preview["patch"])
        model.write_bytes(program.encode("utf-8-sig"))
        consumer.write_bytes(use.encode("utf-8"))
        subprocess.run(["node", "--test", consumer.name], check=True, capture_output=True)
        col = use.split("}")[0].index("price") + 1
        self.assertEqual(self.payload("impact", f"pricing.test.mts:1:{col}")["symbol"], "price")
        args = ["rename", "pricing.mts:2:17", "--to", "subtotal"]
        patch = self.payload(*args)["patch"].encode("utf-8")
        subprocess.run(["git", "apply", "--check", "-"], input=patch, capture_output=True, check=True)
        self.payload(*args, "--apply")
        self.assertEqual(model.read_bytes(), program.replace("function price", "function subtotal").encode("utf-8-sig"))
        self.assertEqual(consumer.read_bytes(), use.replace("{ price }", "{ subtotal }").replace("(price()", "(subtotal()").encode("utf-8"))
        subprocess.run(["node", "--test", consumer.name], check=True, capture_output=True)

    def test_plain_text_programs_and_doctest_membership_are_symbol_consumers(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        Path("pricing.py").write_text("def price(): return 7\n")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        for filename in ("fixture.txt", "example.md", "diagram.png"):
            with self.subTest(filename=filename):
                launcher = Path(filename)
                launcher.write_text("from pricing import price\nassert price() == 7\n")
                self.git("add", filename, cwd=self.repo)
                subprocess.run([sys.executable, "-B", filename], check=True, capture_output=True)
                preview = self.payload(*args)
                self.assertTrue(preview["incomplete"])
                self.assertIn(filename, self.invoke(*args, "--apply").stderr)
                self.git("rm", "-f", "--", filename, cwd=self.repo)
        doc = Path("test_pricing.txt")
        doc.write_text(">>> import pricing\n>>> 'price' in dir(pricing)\nTrue\n")
        pytest = shutil.which("pytest")
        if pytest:
            subprocess.run([pytest, "-q"], check=True, capture_output=True,
                           env={**os.environ, "PYTHONPATH": str(self.repo), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
        self.assertIn("doctest", self.invoke(*args, "--apply").stderr)
        doc.unlink()
        source = Path("README.md")
        source.write_text("Guide to price.\n\n>>> getattr(1, 'real')\n1\n>>> eval('2 + 2')\n4\n")
        self.assertFalse(self.payload(*args)["incomplete"])
        source.write_text("Guide.\n\n>>> import pricing as p\n>>> getattr(p, 'pr' + 'ice')()\n7\n")
        self.assertIn("doctest", self.invoke(*args, "--apply").stderr)
        source.write_text("Guide to price.\n\n>>> getattr(1, 'real')\n1\n>>> eval('2 + 2')\n4\n")
        self.payload(*args, "--apply")

    def test_typescript_preview_rejects_another_snapshot_even_with_identical_spans(self):
        self.require_typescript()
        source = Path("pricing.mts")
        program = "export function price() { return 7; } // first\n"
        source.write_text(program)
        engine = cmd_symbols.engine_report

        def edit_comment(root, request, python):
            result = engine(root, request, python)
            source.write_text(program.replace("first", "later"))
            return result

        with mock.patch.object(cmd_symbols, "engine_report", side_effect=edit_comment):
            with self.assertRaisesRegex(cmd_symbols.policy.WorkflowError, "changed since language analysis"):
                cmd_symbols.analyze("rename", mock.Mock(location=(source.name, 1, 17), to="subtotal", apply=False))
        self.assertEqual(source.read_text(), program.replace("first", "later"))

    def test_new_python_grammar_in_plain_scripts_keeps_real_language_names(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        model = Path("pricing.py")
        model.write_text("def price(): return 7\n")
        launcher = Path("fixture.txt")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        modern = next((path for minor in range(15, 9, -1) for path in [shutil.which(f"python3.{minor}")] if path), None)
        examples = [
            '"""The docs include >>> and a fenced example.\n```py\n```\n"""\n'
            "from pricing import (\n    price as calculate,\n)\nmatch calculate():\n    case 7: pass\n    case _: raise AssertionError\n",
            "import pricing as api\nmatch api:\n    case object(price=calculate): assert calculate() == 7\n    case _: raise AssertionError\n",
            "import pricing as api\nmatch api:\n    case object(currency=_): raise AssertionError\n    case value: assert callable(vars(value)['pr'+'ice'])\n",
        ]
        for program in examples:
            with self.subTest(program=program):
                launcher.write_text(program)
                self.git("add", launcher.name, cwd=self.repo)
                if modern:
                    subprocess.run([modern, "-B", launcher.name], check=True, capture_output=True)
                preview = self.payload(*args)
                self.assertTrue(preview["incomplete"], preview["warnings"])
                self.assertIn(launcher.name, self.invoke(*args, "--apply").stderr)
                self.assertIn("def price()", model.read_text())

    def test_doctest_namespace_escapes_and_unrelated_fenced_documentation(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        model = Path("pricing.py")
        model.write_text("def price(): return 7\ncurrency = 'CLP'\n")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        doc = Path("test_pricing.txt")
        for call in ("inspect.getmembers(api, inspect.isfunction)", "members(api)"):
            doc.write_text(">>> import pricing as api, inspect\n"
                           ">>> members = lambda obj: inspect.getmembers(obj, inspect.isfunction)\n"
                           f">>> [name for name, value in {call}]\n['price']\n")
            subprocess.run([sys.executable, "-B", "-m", "doctest", doc.name], check=True, capture_output=True)
            self.assertIn("doctest", self.invoke(*args, "--apply").stderr)
        doc.unlink()
        guide = Path("README.md")
        guide.write_text("An ordinary prose mention of price.\n\n```python\nfrom pricing import price\nassert price() == 7\n```\n")
        self.assertIn(guide.name, self.invoke(*args, "--apply").stderr)
        guide.write_text("Setup\n\n```python\nimport pricing as api\n```\nThen enumerate.\n"
                         "```python\nimport inspect\ninspect.getmembers(api, inspect.isfunction)\n```\n")
        self.assertIn(guide.name, self.invoke(*args, "--apply").stderr)
        guide.write_text("An ordinary prose mention of price.\n\n```python\nfrom pricing import currency\n"
                         "assert currency == 'CLP'  # price is unrelated\n```\n")
        self.assertFalse(self.payload(*args)["incomplete"])
        self.payload(*args, "--apply")
        subprocess.run([sys.executable, "-B", "-c", "from pricing import currency; assert currency == 'CLP'"],
                       check=True, capture_output=True)

    def test_tracked_python_namespace_used_as_a_value_or_reflected(self):
        if not importlib.util.find_spec("rope"):
            self.skipTest("Rope unavailable")
        model, caller = Path("pricing.py"), Path("consumer.py")
        model.write_text("def price(): return 7\ndef quantity(): return 2\n")
        args = ["rename", "pricing.py:1:5", "--to", "subtotal"]
        for use in ("inspect.getmembers(api, inspect.isfunction)", "inventory(inspect.getmembers, api)",
                    "inspect.getmembers(inspect.getmodule(quantity), inspect.isfunction)",
                    "inspect.getmembers(loaded['pricing'], inspect.isfunction)"):
            caller.write_text("import inspect, pricing as api\nfrom sys import modules as loaded\nfrom pricing import quantity\n"
                              "def inventory(callback, obj): return callback(obj, inspect.isfunction)\n"
                              f"assert sum(len(k) for k, v in {use}) == 13\n")
            self.git("add", caller.name, cwd=self.repo)
            subprocess.run([sys.executable, "-B", caller.name], check=True, capture_output=True)
            self.assertIn("namespace", self.invoke(*args, "--apply").stderr)
        caller.write_text("import pricing as api\nassert api.quantity() == 2\n")
        Path("README.md").write_text(">>> import pricing\n>>> 'real' in dir(2)\nTrue\n")
        self.payload(*args, "--apply")
        subprocess.run([sys.executable, "-B", caller.name], check=True, capture_output=True)
