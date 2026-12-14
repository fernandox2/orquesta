import json
import os
import shutil
import subprocess
from pathlib import Path

from support import OrquestaTestCase


class TypeScriptModuleNamespaceTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        library = os.environ.get("ORQUESTA_TEST_TYPESCRIPT")
        if not library:
            self.skipTest("Set ORQUESTA_TEST_TYPESCRIPT to a local TypeScript package")
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "repo"), remote=False))
        self.rename_fixture_checks(self.repo)
        (self.repo / ".gitignore").write_text("node_modules/\n")
        self.compiler = Path(shutil.copytree(library, self.repo / "node_modules/typescript")) / "bin/tsc"

    def run_consumer(self, native_module=None, target="ES2022"):
        output = Path(self.tmp, "built")
        js_options = ["--allowJs"] if not native_module else ["--noImplicitAny", "false"]
        entry = ["--project", "tsconfig.json"] if (self.repo / "tsconfig.json").exists() else ["consumer.mts"]
        compiled = subprocess.run(["node", str(self.compiler), "--module", "NodeNext", "--target", target,
                                   "--skipLibCheck", *js_options, "--outDir", str(output), *entry],
                                  cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
        if native_module:
            # Run the original CommonJS dependency with Node's native wrapper.
            # Emitting it with tsc would inject strict mode into a sloppy script.
            shutil.copyfile(self.repo / native_module, output / native_module)
        return subprocess.run(["node", str(output / "consumer.mjs")], cwd=self.repo,
                              capture_output=True, text=True)

    def exercise(self, model, barrel, consumer_import, *, exposes_namespace, additional_export="", primitive=False):
        source = self.repo / model
        declaration = "export const price = 7;" if primitive else "export function price() { return 7; }"
        original = declaration + "\n" + additional_export
        source.write_text(original)
        (self.repo / "barrel.mts").write_text(barrel)
        predicate = "observed === 7" if primitive else "observed() === 7"
        if exposes_namespace:
            predicate = "Object.keys(observed).some(k => k.length === 5)"
        (self.repo / "consumer.mts").write_text(consumer_import + "\nif (!(" + predicate + ")) throw Error('changed');\n")
        args = ["rename", "{}:1:{}".format(model, declaration.index("price") + 1), "--to", "subtotal"]
        self.assertEqual(self.run_consumer().returncode, 0)
        if exposes_namespace:
            # A source-only rename still typechecks, but changes the real Node result.
            source.write_text(original.replace("price", "subtotal"))
            self.assertIn("changed", self.run_consumer().stderr)
            source.write_text(original)
            preview = self.run_orquesta(*args, "--json", cwd=self.repo)
            self.assertEqual(preview.returncode, 0, preview.stderr)
            self.assertTrue(json.loads(preview.stdout)["incomplete"])
            report = self.run_orquesta(*args, "--apply", cwd=self.repo)
            self.assertNotEqual(report.returncode, 0)
            self.assertIn("namespace", report.stderr.lower())
            self.assertEqual(source.read_text(), original)
        else:
            report = self.run_orquesta(*args, "--apply", cwd=self.repo)
            self.assertEqual(report.returncode, 0, report.stderr)
            self.assertIn("subtotal as display", (self.repo / "barrel.mts").read_text())
        self.assertEqual(self.run_consumer().returncode, 0)

    def test_namespace_export_forwarded_under_named_alias(self):
        (self.repo / "entry.mts").write_text('export { prices as summary } from "./barrel.mjs";\n')
        self.exercise("pricing.mts", 'export * as prices from "./pricing.mjs";\n',
                      'import { summary as observed } from "./entry.mjs";', exposes_namespace=True)

    def test_synthetic_commonjs_default_import_is_the_module_namespace(self):
        self.exercise("pricing.cts", 'export {}\n', 'import observed from "./pricing.cjs";',
                      exposes_namespace=True)

    def test_synthetic_commonjs_default_forwarded_under_named_alias(self):
        self.exercise("pricing.cts", 'export { default as prices } from "./pricing.cjs";\n',
                      'import { prices as observed } from "./barrel.mjs";', exposes_namespace=True)

    def test_node_default_observes_commonjs_exports_even_with_a_declared_default(self):
        self.exercise("pricing.cts", 'export {}\n', 'import observed from "./pricing.cjs";',
                      exposes_namespace=True, additional_export="export default function other() { return 5; }\n")

    def test_ordinary_named_function_reexport_stays_supported(self):
        self.exercise("pricing.mts", 'export { price as display } from "./pricing.mjs";\n',
                      'import { display as observed } from "./barrel.mjs";', exposes_namespace=False)

    def test_named_commonjs_primitive_import_stays_supported(self):
        self.exercise("pricing.cts", 'export { price as display } from "./pricing.cjs";\n',
                      'import { display as observed } from "./barrel.mjs";', exposes_namespace=False, primitive=True)

    def test_commonjs_runtime_namespace_in_owner_and_child_modules(self):
        original = "export function price() { return 7; }\n"
        # Native Node supplies the runtime handles. These ambient declarations
        # describe them for tsc without adding @types/node to the fixture.
        globals_ts = "declare const exports: object, module: { exports: object, parent: { exports: object } };\n"
        cases = {
            "exports": "export const snapshot = Object.keys(exports);",
            "module-alias": "const handle = module; export const snapshot = Object.keys(handle.exports);",
            "nested-callback": "const handles = { exports }; const list = Object.keys;\n"
                               "export const snapshot = (() => list(handles.exports))();",
            "lexical-this": "export const snapshot = (() => Object.keys(this as unknown as object))();",
            "wrapper-arguments": "// @ts-ignore Node executes CommonJS in a five-argument wrapper\n"
                                 "export const snapshot = (() => Object.keys(arguments[0]))();",
            "typescript-child": 'import { read } from "./nested/reader.cjs"; export const snapshot = read();',
            "commonjs-child": 'import { read } from "./nested/legacy.cjs"; export const snapshot = read();',
        }
        has_native_loader = subprocess.check_output(
            ["node", "-p", "typeof process.getBuiltinModule"], text=True).strip() == "function"
        if has_native_loader:
            module_type = "{createRequire(p: string): {cache: Record<string, {exports: object}>}}"
            cached = ("declare const __filename: string;\n"
                      "export const snapshot = Object.keys(loader.cache[__filename].exports);")
            cases["native-registry"] = ("declare const process: {getBuiltinModule(s: string): " + module_type + "};\n"
                                        "const loader = process.getBuiltinModule('node:module').createRequire(__filename);\n" + cached)
            cases["named-native-loader"] = ("// @ts-ignore Node supplies the built-in runtime import\n"
                                            "import { getBuiltinModule as load } from 'node:process';\n"
                                            "const loader = (load('node:module') as " + module_type + ").createRequire(__filename);\n" + cached)
        (self.repo / "nested").mkdir()
        for case, code in cases.items():
            with self.subTest(case=case):
                child = None
                if case == "typescript-child":
                    child = self.repo / "nested/reader.cts"
                    child.write_text(globals_ts + "export function read() { return Object.keys(module.parent.exports); }\n")
                if case == "commonjs-child":
                    child = self.repo / "nested/legacy.cjs"
                    child.write_text(
                        "exports.read = () => Object.keys(module.parent.exports);\n")
                source = self.repo / "pricing.cts"
                source.write_text(original + globals_ts + code + "\n")
                (self.repo / "consumer.mts").write_text(
                    'import { snapshot } from "./pricing.cjs";\n'
                    "if (!snapshot.some(k => k.length === 5)) throw Error('changed');\n"
                )
                self.assertEqual(self.run_consumer().returncode, 0)
                source.write_text(source.read_text().replace("function price(", "function subtotal("))
                changed = self.run_consumer()
                self.assertNotEqual(changed.returncode, 0)
                self.assertIn("changed", changed.stderr)
                source.write_text(original + globals_ts + code + "\n")
                result = self.run_orquesta("rename", "pricing.cts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("namespace", result.stderr.lower())
                self.assertTrue(source.read_text().startswith(original))
                if child:
                    child.unlink()

    def test_local_commonjs_names_and_own_function_arguments_stay_supported(self):
        self.exercise("pricing.cts", 'export { price as display } from "./pricing.cjs";\n',
                      'import { display as observed } from "./barrel.mjs";', exposes_namespace=False,
                      additional_export="function names(exports: object, module: {exports: object}) {\n"
                                        "  const box = { exports }; return Object.keys(box.exports).length + "
                                        "Object.keys(module.exports).length + arguments.length;\n"
                                        "}\nif (names({}, {exports:{}}) !== 2) throw Error('local');\n")

    def test_native_commonjs_marker_forwarded_under_named_alias(self):
        # Node added the explicit marker for CommonJS imports in v23.
        version = subprocess.check_output(["node", "-p", "process.versions.node"], text=True)
        if int(version.split(".")[0]) < 23:
            self.skipTest("Node's module.exports namespace marker requires Node 23+")
        (self.repo / "nested").mkdir()
        (self.repo / "nested/entry.mts").write_text(
            '// @ts-ignore Node supplies this named export from CommonJS\n'
            'export { "module.exports" as inventory } from "../pricing.cjs";\n'
        )
        self.exercise("pricing.cts", 'export { inventory as prices } from "./nested/entry.mjs";\n',
                      'import { prices as observed } from "./barrel.mjs";', exposes_namespace=True)

    def test_private_binding_in_a_module_that_lists_its_exports(self):
        source = self.repo / "pricing.cts"
        source.write_text("function price() { return 7; }\n"
                          "declare const exports: object;\n"
                          "export const value = price();\n"
                          "export const snapshot = Object.keys(exports);\n")
        (self.repo / "consumer.mts").write_text(
            'import { value, snapshot } from "./pricing.cjs";\n'
            'if (value !== 7 || !snapshot.includes("value")) throw Error("changed");\n')
        self.assertEqual(self.run_consumer().returncode, 0)
        report = self.run_orquesta("rename", "pricing.cts:1:10", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("const value = subtotal();", source.read_text())
        self.assertEqual(self.run_consumer().returncode, 0)

    def test_private_scalar_used_by_a_statically_defined_commonjs_function(self):
        source = self.repo / "pricing.cjs"
        source.write_text("// @ts-check\nconst price = 7;\nfunction read() { return price + 1; }\nexports.read = read;\n")
        (self.repo / "consumer.mts").write_text(
            'import { read } from "./pricing.cjs";\nif (read() !== 8) throw Error("changed");\n')
        self.assertEqual(self.run_consumer().returncode, 0)
        report = self.run_orquesta("rename", "pricing.cjs:2:7", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("function read() { return subtotal + 1;", source.read_text())
        self.assertEqual(self.run_consumer().returncode, 0)

    def test_node_process_data_imports_keep_static_commonjs_renames_available(self):
        self.exercise("pricing.cts", 'export { price as display } from "./pricing.cjs";\n',
                      'import { display as observed } from "./barrel.mjs";', exposes_namespace=False,
                      additional_export="// @ts-ignore Node supplies the built-in runtime imports\n"
                                        'import runtime, { env } from "node:process";\n'
                                        'if (env !== runtime.env) throw Error("changed");\n')

    def test_commonjs_wrapper_var_redeclarations_keep_the_native_values(self):
        cases = {
            "exports": "// @ts-ignore Node wrapper parameter\nvar exports: object;\n"
                       "export const snapshot = Object.keys(exports!);",
            "module-block": "if (false) { var module = {exports: {}}; }\n"
                            "export const snapshot = Object.keys(module!.exports);",
            "destructuring": "if (false) { var {exports} = {exports: {}}; }\n"
                             "export const snapshot = Object.keys(exports!);",
            "hoisted": "export const snapshot = Object.keys(module!.exports);\n"
                       "// @ts-ignore Node wrapper parameter\nvar module: {exports: object};",
            "native-arguments": 'import { keys } from "./reader.cjs"; export const snapshot = keys();',
        }
        source = self.repo / "pricing.cts"
        (self.repo / "consumer.mts").write_text('import {snapshot} from "./pricing.cjs";\n'
                                               'if (!snapshot.some(k=>k.length===5)) throw Error("changed");\n')
        for case, code in cases.items():
            with self.subTest(case=case):
                native = None
                if case == "native-arguments":
                    native = "reader.cjs"
                    (self.repo / native).write_text("if (false) { var arguments; }\n"
                                                   "exports.keys = () => Object.keys(arguments[2].parent.exports);\n")
                original = "export function price() { return 7; }\n" + code + "\n"
                source.write_text(original)
                self.assertEqual(self.run_consumer(native).returncode, 0)
                source.write_text(original.replace("function price(", "function subtotal("))
                self.assertIn("changed", self.run_consumer(native).stderr)
                source.write_text(original)
                report = self.run_orquesta("rename", "pricing.cts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertNotEqual(report.returncode, 0)
                self.assertIn("namespace", report.stderr.lower())
                self.assertEqual(source.read_text(), original)

    def test_var_in_functions_arrows_methods_and_static_blocks_has_its_own_scope(self):
        self.exercise("pricing.cts", 'export { price as display } from "./pricing.cjs";\n',
                      'import { display as observed } from "./barrel.mjs";', exposes_namespace=False,
                      additional_export="function count() { { var exports = {one: 1}; } return Object.keys(exports).length; }\n"
                                        "const arrow = () => { var module = {exports: {}}; return Object.keys(module.exports).length; };\n"
                                        "class Box { static { var exports = {}; Object.keys(exports); }\n"
                                        "method(x: number) { var module = {}; return Object.keys(module).length + arguments.length; } }\n"
                                        "if (count() + arrow() + new Box().method(1) !== 2) throw Error('local');\n")

    def test_native_function_var_arguments_refers_to_its_own_call(self):
        (self.repo / "reader.cjs").write_text("exports.keys = function(sample) { var arguments; "
                                             "return Object.keys(arguments[0]); };\n")
        source = self.repo / "pricing.cts"
        source.write_text("export function price() { return 7; }\n"
                          'import {keys} from "./reader.cjs"; export const snapshot = keys({safe: 1});\n')
        (self.repo / "consumer.mts").write_text('import {snapshot} from "./pricing.cjs";\n'
                                               'if (snapshot.join() !== "safe") throw Error("changed");\n')
        self.assertEqual(self.run_consumer("reader.cjs").returncode, 0)
        result = self.run_orquesta("rename", "pricing.cts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("function subtotal()", source.read_text())
        self.assertEqual(self.run_consumer("reader.cjs").returncode, 0)

    def test_call_stack_observations_in_body_helpers_callbacks_and_numeric_coercion(self):
        stack = 'new Error().stack ?? ""'
        captured = "const out = {stack: ''}; const collect = (Error as ErrorConstructor & " \
                   "{captureStackTrace(obj: object): void}).captureStackTrace; collect(out); return out.stack;"
        cases = [
            ("direct", f"() {{ return {stack}; }}", "", "call()"),
            ("default", f'(saved = {stack}) {{ return saved; }}', "", "call()"),
            ("aliased constructor", '() { const Make = Error; return new Make().stack ?? ""; }', "", "call()"),
            ("helper through import", "() { return intermediate(); }",
             "export function read() { " + captured + " }\nexport const intermediate = () => read();", "call()"),
            ("callback", "(reader: () => string) { return reader(); }", "", "call(() => " + stack + ")"),
            ("getter", "(value: { trace: string }) { return value.trace; }", "",
             "call({get trace() { return " + stack + "; }})"),
            ("numeric coercion", "(amount: number) { return amount + 1; }", "",
             "(() => { let trace = ''; const item = { valueOf() { trace = " + stack +
             "; return 7; } }; call(item as unknown as number); return trace; })()"),
        ]
        source = self.repo / "pricing.mts"
        consumer = self.repo / "consumer.mts"
        for case, body, helper, observed in cases:
            with self.subTest(case=case):
                (self.repo / "helper.mts").write_text(helper or "export {};")
                helper_import = '\nimport { intermediate } from "./helper.mjs";\n' if helper else ""
                original = "export function price" + body + helper_import + "\n"
                check = 'import { price as call } from "./pricing.mjs";\n' + \
                        "if (!/\\bat price\\b/.test(" + observed + ")) throw Error('changed');\n"
                source.write_text(original)
                consumer.write_text(check)
                self.assertEqual(self.run_consumer().returncode, 0)
                source.write_text(original.replace("function price", "function subtotal"))
                consumer.write_text(check.replace("price as call", "subtotal as call"))
                self.assertIn("changed", self.run_consumer().stderr)
                source.write_text(original)
                consumer.write_text(check)
                report = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertNotEqual(report.returncode, 0)
                self.assertIn("stack frame", report.stderr)
                self.assertEqual(source.read_text(), original)

    def test_direct_number_arithmetic_and_unrelated_stack_use_still_apply(self):
        cases = [
            ("export function price(n: number) { const twice = n * 2; return twice + 1; }", 17),
            ("export const price = (n: number) => n * 2 + 1;", 14),
        ]
        for definition, column in cases:
            with self.subTest(definition=definition):
                source = self.repo / "pricing.mts"
                source.write_text(definition + "\n")
                (self.repo / "consumer.mts").write_text(
                    'import { price as calc } from "./pricing.mjs";\n'
                    'if (calc(3 + 2) !== 11) throw Error("changed");\n'
                    'const trace = new Error().stack; if (!trace) throw Error("missing");\n')
                self.assertEqual(self.run_consumer().returncode, 0)
                report = self.run_orquesta("rename", "pricing.mts:1:" + str(column), "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertEqual(report.returncode, 0, report.stderr)
                self.assertIn("subtotal", source.read_text())
                self.assertEqual(self.run_consumer().returncode, 0)

    def test_each_numeric_call_needs_observable_primitive_arguments(self):
        source = self.repo / "pricing.mts"
        source.write_text("export function price(n: number) { return n + 1; }\n")
        consumer = self.repo / "consumer.mts"
        for calls in ("", "const n = Number('2'); if (call(1) + call(n) !== 5) throw Error();"):
            with self.subTest(calls=calls):
                consumer.write_text('import {price as call} from "./pricing.mjs";\n' + calls + "\n")
                self.assertEqual(self.run_consumer().returncode, 0)
                result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stack frame", result.stderr)
                self.assertIn("function price", source.read_text())

    def test_edited_caller_source_observed_directly_or_through_aliases(self):
        declaration = "export function price(n: number) { return n + 1; }\n"
        cases = [
            ("direct", "export function render() { return price(5); }", 'render.toString()'),
            ("intrinsic", "export const render = () => { return price(5); };", 'Function.prototype.toString.call(render)'),
            ("escape", "export function render() { return price(5); }", 'inspectSource(render)'),
            ("outer", "export function render() { function inner() { return price(5); } return inner(); }", 'String(render)'),
            ("class", "export class render { amount() { return price(5); } }", 'String(render)'),
        ]
        source = self.repo / "pricing.mts"
        for case, caller, observation in cases:
            with self.subTest(case=case):
                original = declaration + caller + "\n"
                source.write_text(original)
                (self.repo / "barrel.mts").write_text('export {render as published} from "./pricing.mjs";\n')
                (self.repo / "consumer.mts").write_text(
                    'import {published as render} from "./barrel.mjs";\n'
                    'function inspectSource(value: unknown) { return String(value); }\n'
                    'if (!(' + observation + ').includes("return pr")) throw Error("changed");\n')
                self.assertEqual(self.run_consumer().returncode, 0)
                source.write_text(original.replace("price", "subtotal"))
                self.assertIn("changed", self.run_consumer().stderr)
                source.write_text(original)
                args = ["rename", "pricing.mts:1:17", "--to", "subtotal"]
                preview = self.run_orquesta(*args, "--json", cwd=self.repo)
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertIn("enclosing callable", " ".join(json.loads(preview.stdout)["warnings"]))
                result = self.run_orquesta(*args, "--apply", cwd=self.repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(source.read_text(), original)

    def test_direct_numeric_callers_and_unrelated_source_observation(self):
        source = self.repo / "pricing.mts"
        source.write_text("export function price(n: number) { return n ** 2; }\n"
                          "export function render() { return price(5); }\n")
        (self.repo / "consumer.mts").write_text(
            'import {render} from "./pricing.mjs";\nfunction spare() {return 1;}\n'
            'if (render() !== 25 || !spare.toString().includes("return")) throw Error("changed");\n')
        self.assertEqual(self.run_consumer().returncode, 0)
        result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("return subtotal(5)", source.read_text())
        self.assertEqual(self.run_consumer().returncode, 0)

    def test_verified_number_and_bigint_arithmetic(self):
        cases = [
            ("()", "return 7n", "", "7n"),
            ("()", "return 0n", "", "0n"),
            ("(n: number)", "return n ** 2", "3 + 2", "25"),
            ("(n: bigint)", "const squared = n ** 2n; return squared / 5n", "3n + 2n", "5n"),
            ("(n: bigint)", "return n >> 1n", "0x10n", "8n"),
        ]
        for args, body, actual, expected in cases:
            with self.subTest(body=body):
                source = self.repo / "pricing.mts"
                source.write_text("export function price" + args + " { " + body + "; }\n")
                (self.repo / "consumer.mts").write_text(
                    'import {price} from "./pricing.mjs";\nif (price(' + actual + ') !== ' + expected + ') throw Error();\n')
                self.assertEqual(self.run_consumer().returncode, 0)
                result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.run_consumer().returncode, 0)

    def test_throwing_bigint_operations_and_unbounded_inputs_require_preview(self):
        cases = [
            ("n + 1n", "4", True), ("1n / n", "0n", True), ("1n % n", "0n", True),
            ("2n ** n", "-1n", True), ("+n", "3n", True), ("n >>> 1n", "2n", True),
            ("2n ** n", "65536n", False),
        ]
        for expression, value, throws in cases:
            with self.subTest(expression=expression, value=value):
                (self.repo / "pricing.mts").write_text(
                    '// @ts-ignore Exercise the actual runtime operation\nexport function price(n: any) { return ' +
                    expression + '; }\n')
                (self.repo / "consumer.mts").write_text(
                    'import {price} from "./pricing.mjs";\nlet threw = false;\ntry { price(' + value +
                    '); } catch (e) { threw = /\\bat price\\b/.test((e as Error).stack || ""); }\n'
                    'if (threw !== ' + str(throws).lower() + ') throw Error("changed");\n')
                self.assertEqual(self.run_consumer().returncode, 0)
                result = self.run_orquesta("rename", "pricing.mts:2:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stack frame", result.stderr)

    def test_source_of_an_edited_commonjs_named_export_is_observable(self):
        source = self.repo / "pricing.cjs"
        original = "// @ts-check\nconst price = 7;\nfunction read() { return price + 1; }\nexports.read = read;\n"
        source.write_text(original)
        (self.repo / "consumer.mts").write_text(
            'import {read as f} from "./pricing.cjs";\nif (!String(f).includes("return pr")) throw Error("changed");\n')
        self.assertEqual(self.run_consumer().returncode, 0)
        source.write_text(original.replace("price", "subtotal"))
        self.assertIn("changed", self.run_consumer().stderr)
        source.write_text(original)
        result = self.run_orquesta("rename", "pricing.cjs:2:7", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("enclosing callable", result.stderr)
        self.assertEqual(source.read_text(), original)

    def test_downlevel_exponent_can_call_user_math_pow(self):
        (self.repo / "tsconfig.json").write_text('{"compilerOptions":{"target":"ES2015","module":"NodeNext"}}')
        source = self.repo / "pricing.mts"
        source.write_text("export function price(n: number) { return n ** 2; }\n")
        consumer = self.repo / "consumer.mts"
        original = ('import {price as f} from "./pricing.mjs";\n'
                    "let trace = ''; const pow = Math.pow; Math.pow = (n, e) => { "
                    "trace = new Error().stack || ''; return pow(n, e); };\n"
                    "if (f(5) !== 25 || !/\\bat price\\b/.test(trace)) throw Error('changed');\n")
        consumer.write_text(original)
        self.assertEqual(self.run_consumer(target="ES2015").returncode, 0)
        result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stack frame", result.stderr)

    def test_declared_number_and_bigint_inputs_match_the_observed_literal(self):
        for kind, other in (("number", "5n"), ("bigint", "5")):
            with self.subTest(kind=kind):
                (self.repo / "pricing.mts").write_text("export function price(n: " + kind + ") { return n; }\n")
                (self.repo / "consumer.mts").write_text(
                    'import {price} from "./pricing.mjs";\n// @ts-ignore Existing call violates its declared contract\n'
                    'if (price(' + other + ') !== ' + other + ') throw Error();\n')
                self.assertEqual(self.run_consumer().returncode, 0)
                result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("stack frame", result.stderr)

    def test_emitted_aliases_change_the_reflected_commonjs_function(self):
        source = self.repo / "pricing.cts"
        caller = self.repo / "caller.cts"
        (self.repo / "consumer.mts").write_text(
            'import {render} from "./caller.cjs";\n'
            'if (render() !== 5 || !String(render).includes(".pr")) throw Error("changed");\n')
        cases = [("function price() { return 5; }", "calculate()"), ("const price = 4;", "calculate + 1")]
        for declaration, expression in cases:
            with self.subTest(expression=expression):
                source.write_text("export " + declaration + "\n")
                original = ('import {price as calculate} from "./pricing.cjs";\n'
                            'export function render() { return ' + expression + '; }\n')
                caller.write_text(original)
                self.assertEqual(self.run_consumer().returncode, 0)
                emitted = Path(self.tmp, "built/caller.cjs")
                self.assertIn(".price", emitted.read_text())
                for file in (source, caller):
                    file.write_text(file.read_text().replace("price", "subtotal"))
                self.assertIn("changed", self.run_consumer().stderr)
                self.assertIn(".subtotal", emitted.read_text())
                for file in (source, caller):
                    file.write_text(file.read_text().replace("subtotal", "price"))
                column = source.read_text().index("price") + 1
                result = self.run_orquesta("rename", "pricing.cts:1:" + str(column), "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("enclosing callable", result.stderr)
                self.assertEqual(caller.read_text(), original)

    def test_commonjs_forwarders_expose_edited_source_as_a_namespace(self):
        source = self.repo / "pricing.cts"
        original = ("const price = 5;\n"
                    "export function render() { return price + 1; }\n")
        source.write_text(original)
        (self.repo / "middle.cts").write_text('export {render as display} from "./pricing.cjs";\n')
        (self.repo / "api.cts").write_text('export {display as show} from "./middle.cjs";\n')
        (self.repo / "consumer.mts").write_text(
            'import api from "./api.cjs";\n'
            'if (!Object.values(api).some(value => String(value).includes("return pr"))) throw Error("changed");\n')
        self.assertEqual(self.run_consumer().returncode, 0)
        source.write_text(original.replace("price", "subtotal"))
        self.assertIn("changed", self.run_consumer().stderr)
        source.write_text(original)
        result = self.run_orquesta("rename", "pricing.cts:1:7", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("namespace", result.stderr)
        self.assertEqual(source.read_text(), original)

    def test_static_callers_compose_verified_return_values_with_primitive_arithmetic(self):
        cases = [
            ("number", "n ** 2", "price(5) + 1", "26"),
            ("bigint", "n + 2n", "price(5n) * (price(1n) + 1n)", "28n"),
        ]
        for kind, body, expr, expected in cases:
            with self.subTest(kind=kind):
                source = self.repo / "pricing.cts"
                source.write_text("export function price(n: " + kind + ") { return " + body + "; }\n")
                caller = self.repo / "caller.cts"
                caller.write_text('import {price as calculate} from "./pricing.cjs";\n'
                                  'export function render() { return ' + expr.replace("price", "calculate") + '; }\n')
                (self.repo / "consumer.mts").write_text(
                    'import {render} from "./caller.cjs";\nif (render() !== ' + expected + ') throw Error();\n')
                self.assertEqual(self.run_consumer().returncode, 0)
                emitted = Path(self.tmp, "built/caller.cjs")
                self.assertIn(".price)", emitted.read_text())
                result = self.run_orquesta("rename", "pricing.cts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.run_consumer().returncode, 0)
                self.assertIn(".subtotal)", emitted.read_text())

    def test_direct_static_caller_keeps_numeric_composition_after_the_edit(self):
        source = self.repo / "pricing.mts"
        source.write_text("export function price(n: number) { return n * 2; }\n"
                          "export function render() { return price(5) + 1; }\n")
        (self.repo / "consumer.mts").write_text(
            'import {render} from "./pricing.mjs";\nif (render() !== 11) throw Error("changed");\n')
        self.assertEqual(self.run_consumer().returncode, 0)
        result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("return subtotal(5) + 1", source.read_text())
        self.assertEqual(self.run_consumer().returncode, 0)

    def test_caller_with_unverified_operand_remains_in_preview(self):
        source = self.repo / "pricing.mts"
        source.write_text("export function price() { return 5; }\n"
                          "export function render(value: any) { return price() + value; }\n")
        (self.repo / "consumer.mts").write_text(
            'import {render} from "./pricing.mjs";\nconst operand = { valueOf() { return 3; } };\n'
            'if (render(operand) !== 8) throw Error();\n')
        self.assertEqual(self.run_consumer().returncode, 0)
        result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("enclosing callable", result.stderr)

    def test_native_esm_leaves_an_unedited_local_alias_in_the_observed_source(self):
        source = self.repo / "pricing.mts"
        source.write_text("export function price() { return 5; }\n")
        (self.repo / "caller.mts").write_text(
            'import {price as calculate} from "./pricing.mjs";\n'
            'export function render() { return calculate(); }\n')
        (self.repo / "consumer.mts").write_text(
            'import {render} from "./caller.mjs";\n'
            'if (render() !== 5) throw Error();\nconsole.log(String(render));\n')
        before = self.run_consumer()
        self.assertEqual(before.returncode, 0, before.stderr)
        self.assertIn("return calculate()", before.stdout)
        result = self.run_orquesta("rename", "pricing.mts:1:17", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.run_consumer()
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(after.stdout, before.stdout)

    def test_emit_mode_checks_commonjs_bindings_even_when_project_uses_no_emit(self):
        config = self.repo / "tsconfig.json"
        config.write_text(json.dumps({"compilerOptions": {"module": "NodeNext", "target": "ES2022",
                                                           "skipLibCheck": True, "noEmit": True}}))
        for extension, collides in (("cts", True), ("mts", False)):
            with self.subTest(extension=extension):
                source = self.repo / ("pricing." + extension)
                original = "const price = 7;\nexport function render() { return price; }\n"
                proposed = original.replace("price", "exports")
                source.write_text(proposed)
                tsc = ["node", str(self.compiler), "-p", str(config)]
                self.assertEqual(subprocess.run(tsc, cwd=self.repo, capture_output=True).returncode, 0)
                emitted = subprocess.run([*tsc, "--noEmit", "false", "--outDir", str(Path(self.tmp) / "emit")],
                                         cwd=self.repo, capture_output=True, text=True)
                self.assertEqual(emitted.returncode == 0, not collides, emitted.stdout + emitted.stderr)
                source.write_text(original)
                args = ["rename", source.name + ":1:7", "--to", "exports"]
                preview = self.run_orquesta(*args, "--json", cwd=self.repo)
                self.assertEqual(preview.returncode, 0, preview.stderr)
                report = json.loads(preview.stdout)
                self.assertEqual(report["incomplete"], collides, report["warnings"])
                applied = self.run_orquesta(*args, "--apply", cwd=self.repo)
                self.assertEqual(applied.returncode == 0, not collides, applied.stderr)
                if collides:
                    self.assertIn("TS2441", emitted.stdout)
                    self.assertIn("TS2441", applied.stderr)
                self.assertEqual(source.read_text(), original if collides else proposed)
                source.unlink()

    def test_suppressed_diagnostics_cannot_approve_a_broken_commonjs_wrapper(self):
        config = self.repo / "tsconfig.json"
        output = Path(self.tmp) / "emit"
        tsc = ["node", str(self.compiler), "-p", str(config), "--outDir", str(output)]
        source_text = "const price = 7;\nexport function render() { return price; }\n"
        for ext, no_check, directive, warning in (
                ("cts", True, "", "TS2441"),
                ("cts", False, "//   @TS-NOCHECK generated\n", "diagnostic suppression"),
                ("cjs", False, "// @ts-nocheck\n", "diagnostic suppression"),
                ("cts", False, "// @ts-ignore generated\n", "TS2441"),
                ("cts", False, "// @ts-expect-error generated\n", "TS2441")):
            with self.subTest(ext=ext, directive=directive, no_check=no_check):
                for previous in self.repo.glob("pricing.*"):
                    previous.unlink()
                source = self.repo / ("pricing." + ext)
                config.write_text(json.dumps({"compilerOptions": {"module": "NodeNext", "noCheck": no_check,
                                                                   "allowJs": True, "checkJs": True, "skipLibCheck": True}}))
                body = source_text.replace("price =", "price: string =") if "expect-error" in directive else source_text
                original = directive + body
                for trial, works in ((original, True), (original.replace("price", "exports"), False)):
                    source.write_text(trial)
                    compiled = subprocess.run(tsc, cwd=self.repo, capture_output=True, text=True)
                    self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
                    result = subprocess.run(["node", "-e", "if (require(process.argv[1]).render() !== 7) process.exit(2)",
                                             str(output / "pricing.cjs")], capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, works, result.stderr)
                    if not works:
                        self.assertIn("has already been declared", result.stderr)
                source.write_text(original)
                args = ["rename", source.name + (":2:7" if directive else ":1:7"), "--to", "exports"]
                preview = self.run_orquesta(*args, "--json", cwd=self.repo)
                self.assertEqual(preview.returncode, 0, preview.stderr)
                report = json.loads(preview.stdout)
                self.assertTrue(report["incomplete"], report["warnings"])
                self.assertIn(warning, " ".join(report["warnings"]))
                self.assertNotEqual(self.run_orquesta(*args, "--apply", cwd=self.repo).returncode, 0)
                self.assertEqual(source.read_text(), original)
                source.unlink()
        config.write_text(json.dumps({"compilerOptions": {"module": "NodeNext", "noCheck": True, "skipLibCheck": True}}))
        source = self.repo / "pricing.cts"
        source.write_text(source_text + 'const description = "// @ts-nocheck";\n')
        applied = self.run_orquesta("rename", "pricing.cts:1:7", "--to", "subtotal", "--apply", cwd=self.repo)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        subprocess.run(tsc, check=True, cwd=self.repo, capture_output=True)
        subprocess.run(["node", "-e", "if (require(process.argv[1]).render() !== 7) process.exit(2)",
                        str(output / "pricing.cjs")], check=True)
