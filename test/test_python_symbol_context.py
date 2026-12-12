import importlib.util
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from support import OrquestaTestCase


@unittest.skipUnless(importlib.util.find_spec("rope"), "Rope unavailable")
class PythonSymbolContextTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.git_repo(os.path.join(self.tmp, "repo"), remote=False))
        self.model = self.repo / "pricing.py"
        self.model.write_text("def price(): return 7\ncurrency = 'CLP'\n")
        (self.repo / ".gitignore").write_text("__pycache__/\n.venv/\n")
        self.guide = self.repo / "README.md"

    def rename(self, *flags, host=None):
        env = {"ORQUESTA_PYTHON": host or sys.executable}
        if host and host != sys.executable and not (self.repo / ".venv").exists():
            (self.repo / ".venv").symlink_to(sys.prefix, target_is_directory=True)
        return self.run_orquesta("rename", "pricing.py:1:5", "--to", "subtotal", *flags, cwd=self.repo, env_extra=env)

    def execute(self, *args):
        return subprocess.run([sys.executable, "-B", *args], cwd=self.repo, capture_output=True, text=True)

    def test_fence_is_scanned_even_when_prose_is_invalid_python(self):
        hosts = {sys.executable, shutil.which("python3.14") if os.name == "posix" else None} - {None}
        variants = [("Here's how it works.", "utf-8"), ("An unfinished triple quote: '''", "utf-8"),
                    ("# coding: markdown", "utf-8"), ("A Unicode guide.", "utf-16")]
        for prose, encoding in variants:
            for host in hosts:
                with self.subTest(host=host, prose=prose):
                    code = prose + "\n\n```python title=example\nfrom pricing import price\nassert price() == 7\n```\n"
                    self.guide.write_bytes(code.encode(encoding))
                    self.assertEqual(self.execute("-c", "from pricing import price; assert price() == 7").returncode, 0)
                    preview = self.rename("--json", host=host)
                    self.assertEqual(preview.returncode, 0, preview.stderr)
                    self.assertTrue(json.loads(preview.stdout)["incomplete"])
                    self.assertIn("README.md", self.rename("--apply", host=host).stderr)

    def test_fenced_sibling_passed_to_print_has_a_verified_literal_definition(self):
        for assignment in ("currency = str(7)", "currency = 'CLP'\ncurrency = price"):
            self.model.write_text("def price(): return 7\n" + assignment + "\n")
            self.guide.write_text("```py\nfrom pricing import currency\nprint(currency)\n```\n")
            self.assertNotEqual(self.rename("--apply").returncode, 0)
        self.model.write_text("def price(): return 7\ncurrency = 'CLP'\n")
        self.guide.write_text("Here's an example.\n\n```py\nfrom pricing import currency as code\nprint(code)\n```\n"
                             "\n```python\nimport pricing as api\nprint(api.currency)\n```\n")
        code = "from pricing import currency as code; import pricing as api; print(code, api.currency)"
        self.assertEqual(self.execute("-c", code).stdout, "CLP CLP\n")
        result = self.rename("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.execute("-c", code).stdout, "CLP CLP\n")

    def test_callable_receiving_the_module_name_can_observe_the_expected_output(self):
        doc = self.repo / "test_public.txt"
        for source in ("target = 'pricing'\n>>> module = pkgutil.resolve_name(target)",
                       "module = pkgutil.resolve_name('pri' + 'cing')"):
            doc.write_text(">>> import inspect, pkgutil\n>>> " + source + "\n"
                           ">>> [n for n, f in inspect.getmembers(module, inspect.isfunction)]\n['price']\n")
            runtime = sys.executable if sys.version_info >= (3, 9) else shutil.which("python3.12")
            if runtime:
                run = subprocess.run([runtime, "-B", "-m", "doctest", doc.name], cwd=self.repo,
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            result = self.rename("--apply")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(doc.name, result.stderr)
        doc.write_text(">>> import math, pricing\n>>> math.sqrt(4)\n2.0\n>>> print('unrelated')\nunrelated\n"
                       ">>> 'pr' + 'ice'\n'price'\n")
        self.assertEqual(self.rename("--apply").returncode, 0)

    def test_module_level_expressions_cannot_capture_or_publish_the_renamed_namespace(self):
        for captures in ("published = dir()", "import builtins\npublished = sorted(builtins.dir())",
                         "def publish(snapshot=dir()): return snapshot\npublished = publish()"):
            self.model.write_text("def price(): return 7\n" + captures + "\n")
            probe = "from pricing import published; assert 'pr'+'ice' in published"
            self.assertEqual(self.execute("-c", probe).returncode, 0)
            result = self.rename("--apply")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("pricing.py", result.stderr)
            self.assertEqual(self.execute("-c", probe).returncode, 0)

    def test_markdown_containers_and_indented_examples_cover_static_imports(self):
        args = "from pricing import price\nassert price() == 7\n"
        variants = [
            "> Here's the example.\n>\n> ~~~python\n> from pricing import price\n> assert price() == 7\n> ~~~\n",
            "1. Here's how.\n\n   > > ```py\n   > > from pricing import (\n   > >     price,\n   > > )\n"
            "   > > assert price() == 7\n   > > ```\n",
            "### Here's how\n\n    from pricing import price\n    assert price() == 7\n",
        ]
        for text in variants:
            with self.subTest(text=text):
                self.guide.write_text(text)
                self.assertEqual(self.execute("-c", args).returncode, 0)
                result = self.rename("--apply")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(self.guide.name, result.stderr)
                self.assertEqual(self.execute("-c", args).returncode, 0)
        self.guide.write_text("A price guide.\n\n> - ~~~python\n>   from pricing import currency\n"
                             ">   print(currency)\n>   ~~~\n\n> >>> print('from pricing import ' + 'pr' + 'ice')\n"
                             "> from pricing import price\n")
        self.assertEqual(self.rename("--apply").returncode, 0)

    def test_defining_helper_and_deferred_doctest_output_observe_module_names(self):
        import cmd_symbols
        import re
        doc = self.repo / "test_api.txt"
        text = (">>> from pricing import api_names\n>>> names = api_names()\n>>> answer = tuple(names)\n"
                ">>> list(answer)\n['api_names', 'price']\n")
        pattern = re.compile(r"\b(price|subtotal)\b")
        scope = cmd_symbols.PythonRenameScope(["pricing.py"])
        self.assertTrue(cmd_symbols.doctest_uses_names(text, pattern, scope, collected=True))
        independent = text.replace(">>> list(answer)", ">>> answer = ['pr' + 'ice']\n>>> list(answer)")
        self.assertFalse(cmd_symbols.doctest_uses_names(independent, pattern, scope, collected=True))
        doc.write_text(text)
        for get_frame in ("inspect.currentframe()", "sys._getframe()"):
            self.model.write_text("import inspect, sys\n"
                                  "def price(): return 7\n"
                                  "def api_names():\n"
                                  f"    frame = {get_frame}\n"
                                  "    return sorted(k for k, v in frame.f_globals.items() if callable(v))\n")
            self.assertEqual(self.execute("-m", "doctest", doc.name).returncode, 0)
            result = self.run_orquesta("rename", "pricing.py:2:5", "--to", "subtotal", "--apply", cwd=self.repo,
                                       env_extra={"ORQUESTA_PYTHON": sys.executable})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("pricing.py", result.stderr)
            self.assertIn(doc.name, result.stderr)

    def test_pytest_nested_ini_and_native_toml_preserve_ordinary_collection(self):
        config = self.repo / "pyproject.toml"
        testcase = self.repo / "test_values.py"
        testcase.write_text("from pricing import price\ndef test_value(): assert price() == 7\n")
        runner = shutil.which("pytest")
        native_supported = runner and int(subprocess.check_output([runner, "--version"], text=True).split()[1].split(".")[0]) >= 9
        for name, content, supported in (("pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n", True),
                                         ("pyproject.toml", "[tool.pytest]\naddopts = ['-q']\n", native_supported),
                                         ("pytest.toml", "[pytest]\naddopts = ['-q']\n", native_supported)):
            with self.subTest(name=name, content=content):
                config.unlink(missing_ok=True)
                config = self.repo / name
                config.write_text(content)
                if runner and supported:
                    checked = subprocess.run([runner, "-c", name, "test_values.py"], cwd=self.repo, capture_output=True,
                                             text=True, env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
                    self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
                preview = self.rename("--json")
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertFalse(json.loads(preview.stdout)["incomplete"], preview.stdout)
        config.unlink()
        config = self.repo / "pyproject.toml"
        for text in ("[tool.pytest]\naddopts=['-q']\n[tool.pytest.ini_options]\naddopts='-x'\n",
                     "[tool.pytest]\naddopts='-q'\n", "[tool.pytest]\ntestpaths='tests'\n"):
            config.write_text(text)
            self.assertNotEqual(self.rename("--apply").returncode, 0)
            if native_supported:
                invalid = subprocess.run([runner, "-c", config.name, testcase.name], cwd=self.repo, capture_output=True,
                                         env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
                self.assertNotEqual(invalid.returncode, 0)
        config.write_text("[tool.pytest.ini_options]\npython_functions='check*'\n")
        self.assertNotEqual(self.rename("--apply").returncode, 0)
        config.write_text("[tool.pytest.ini_options]\naddopts='-q'\n")
        self.assertEqual(self.rename("--apply").returncode, 0)
