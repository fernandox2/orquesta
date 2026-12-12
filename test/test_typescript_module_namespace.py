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
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "repo"), remote=False))
        (self.repo / ".gitignore").write_text("node_modules/\n")
        self.compiler = Path(shutil.copytree(library, self.repo / "node_modules/typescript")) / "bin/tsc"

    def run_consumer(self):
        output = Path(self.tmp, "built")
        subprocess.run(["node", str(self.compiler), "--module", "NodeNext", "--target", "ES2022",
                        "--skipLibCheck", "--outDir", str(output), "consumer.mts"],
                       cwd=self.repo, check=True, capture_output=True, text=True)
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
