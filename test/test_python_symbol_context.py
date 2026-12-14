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
        self.rename_fixture_checks(self.repo)
        self.env["ORQUESTA_EXPERIMENTAL"] = "1"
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

    def test_enumerating_an_imported_binding_uses_its_actual_scope(self):
        caller = self.repo / "consumer.py"
        for inspect_names in ("dir()", "dir(*())", "builtins.dir()", "list(globals())", "list(locals())", "list(vars())", "list_names()"):
            with self.subTest(inspect_names=inspect_names):
                caller.write_text("import builtins\nfrom builtins import dir as list_names\nfrom pricing import price\n"
                                  f"assert price() == 7\nprint(sorted(n for n in {inspect_names} if not n.startswith('_')))\n")
                before = self.execute(caller.name)
                self.assertEqual(before.returncode, 0, before.stderr)
                self.assertIn("price", before.stdout)
                blocked = self.rename("--apply")
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn(caller.name, blocked.stderr)
                self.assertEqual(self.execute(caller.name).stdout, before.stdout)
        caller.write_text("from pricing import price\ndef independent(x): return sorted(dir()), sorted(locals())\n"
                          "assert price() == 7\nprint(independent(2), 'real' in dir(2))\n")
        (self.repo / "unrelated.py").write_text("def names(x): return sorted(dir()), sorted(locals())\n")
        qualified = self.repo / "qualified.py"
        qualified.write_text("import pricing\nassert pricing.price() == 7\nassert 'currency' not in dir()\n")
        self.assertEqual(self.execute(qualified.name).returncode, 0)
        before = self.execute(caller.name).stdout
        result = self.rename("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.execute(caller.name).stdout, before)
        self.assertEqual(self.execute(qualified.name).returncode, 0)

    def test_indented_markdown_retains_import_and_qualified_calls_in_one_example(self):
        blocks = [
            "# Here's an example\n    import pricing\n    assert pricing.price() == 7\n",
            "Here's an example.\n\n    import pricing\n    assert pricing.price() == 7\n",
            "> Here's an example.\n>\n>     import pricing as api\n>\n>     assert api.price() == 7\n",
            "1. Here's an example.\n\n       import pricing as api\n       assert api.price() == 7\n",
        ]
        renderer = (sys.executable if importlib.util.find_spec("markdown_it") else os.environ.get("ORQUESTA_TEST_COMMONMARK_PYTHON"))
        script = ("from markdown_it import MarkdownIt\nfrom pathlib import Path\n"
                  "blocks = [t.content for t in MarkdownIt('commonmark').parse(Path('README.md').read_text()) "
                  "if t.type in ('fence', 'code_block')]\nassert len(blocks) == 1\nexec(compile(blocks[0], 'README.md', 'exec'))\n")
        for text in blocks:
            with self.subTest(text=text):
                self.guide.write_text(text)
                if renderer:
                    subprocess.run([renderer, "-B", "-c", script], cwd=self.repo, check=True, capture_output=True)
                result = self.rename("--apply")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(self.guide.name, result.stderr)
        self.guide.write_text("Here's a price guide.\n\n    import pricing as api\n    assert api.currency == 'CLP'\n")
        result = self.rename("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        if renderer:
            subprocess.run([renderer, "-B", "-c", script], cwd=self.repo, check=True, capture_output=True)

    def test_static_project_helpers_follow_verified_imports_and_reject_dynamic_or_cyclic_paths(self):
        caller = self.repo / "consumer.py"
        rate, base = self.repo / "rates.py", self.repo / "base.py"
        direct = "def rate(cents): return (cents + 1) * 2\n"
        chain = "from base import unit\ndef rate(cents): return unit(cents) * 2\n"
        for use, implementation in (("from rates import rate\ndef price(cents): return rate(cents)\n", direct),
                                    ("from rates import rate as compute\ndef price(cents): return compute(cents)\n", chain),
                                    ("import rates as fees\ndef price(cents): return fees.rate(cents)\n", chain)):
            self.model.write_text(use)
            rate.write_text(implementation)
            base.write_text("def unit(cents): return cents + 1\n")
            caller.write_text("from pricing import price\nassert price(3) == 8\n")
            self.assertEqual(self.execute(caller.name).returncode, 0)
            loc = "pricing.py:2:5"
            result = self.run_orquesta("rename", loc, "--to", "subtotal", "--apply", cwd=self.repo,
                                       env_extra={"ORQUESTA_PYTHON": sys.executable})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.execute(caller.name).returncode, 0)
        self.model.write_text("from rates import rate\ndef price(cents): return rate(cents)\n")
        caller.write_text("from pricing import price\nassert price(3) == 8\n")
        for program in ("import inspect\ndef unit(cents): return len(inspect.currentframe().f_globals) + cents\n",
                        "from rates import rate\ndef unit(cents): return rate(cents)\n"):
            base.write_text(program)
            result = self.run_orquesta("rename", loc, "--to", "subtotal", "--apply", cwd=self.repo,
                                       env_extra={"ORQUESTA_PYTHON": sys.executable})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("pricing.py", result.stderr)
            self.assertIn("def price", self.model.read_text())

    def test_caller_frame_can_observe_module_bindings_through_a_helper(self):
        caller = self.repo / "consumer.py"
        frames = [
            "import sys\ndef names(): return sys._getframe(1).f_locals\n",
            "from inspect import currentframe\ndef names(): return currentframe().f_back.f_locals\n",
            "from sys import _getframe as capture\nfrom operator import attrgetter\n"
            "def names(): return attrgetter('f_locals')(capture(1))\n",
        ]
        for capture in frames:
            for separate in (False, True):
                with self.subTest(capture=capture, separate=separate):
                    helper = self.repo / "helper.py"
                    if separate:
                        helper.write_text(capture)
                    elif helper.exists():
                        helper.unlink()
                    caller.write_text(("from helper import names\n" if separate else capture) +
                                      "from pricing import price\nassert price() == 7\n"
                                      "print(sorted(n for n in names() if not n.startswith('_')))\n")
                    reference = self.execute(caller.name)
                    self.assertEqual(reference.returncode, 0, reference.stderr)
                    self.assertIn("price", reference.stdout)
                    result = self.rename("--apply")
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn((helper if separate else caller).name, result.stderr)
                    self.assertEqual(self.execute(caller.name).stdout, reference.stdout)

    def test_commonmark_html_termination_and_conservative_indented_fallback(self):
        import cmd_symbols
        import re
        from unittest.mock import patch
        renderer = sys.executable if importlib.util.find_spec("markdown_it") else os.environ.get("ORQUESTA_TEST_COMMONMARK_PYTHON")
        scope = cmd_symbols.PythonRenameScope(["pricing.py"], {"pricing": ["currency"]})
        heads = ["<!-- Here's an example. -->", "<?example?>", "<![CDATA[example]]>"]
        call = "    import pricing as model\n    assert model.price() == 7\n"
        for heading in heads:
            self.guide.write_text(heading + "\n" + call)
            if renderer:
                script = ("from markdown_it import MarkdownIt\nfrom pathlib import Path\n"
                          "t = [t for t in MarkdownIt('commonmark').parse(Path('README.md').read_text()) if t.type=='code_block']\n"
                          "assert len(t)==1\nexec(t[0].content)\n")
                subprocess.run([renderer, "-B", "-c", script], cwd=self.repo, capture_output=True, check=True)
            with self.subTest(heading=heading):
                with patch.dict(sys.modules, {"markdown_it": None}):
                    example = cmd_symbols.markdown_python_examples(self.guide.read_text(), None)
                    self.assertTrue(cmd_symbols.python_code_uses_names(example, re.compile(r"\b(price|subtotal)\b"), scope, declared=True))
                for host in {sys.executable, renderer} - {None}:
                    result = self.rename("--apply", host=host)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn(self.guide.name, result.stderr)
        self.guide.write_text(heads[0] + "\n    import pricing as model\n    assert model.currency == 'CLP'\n")
        result = self.rename("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(sys.version_info < (3, 10), "match statements require Python 3.10 or newer")
    def test_indentation_inside_a_complete_independent_program_preserves_its_match_subject(self):
        import cmd_symbols
        from unittest.mock import patch
        self.guide.write_text("from types import SimpleNamespace\nitem = SimpleNamespace(price=4)\nmatch item:\n"
                              "    case object(price=retrieved): assert retrieved == 4\n")
        self.assertEqual(self.execute(self.guide.name).returncode, 0)
        with patch.dict(sys.modules, {"markdown_it": None}):
            example = cmd_symbols.markdown_python_examples(self.guide.read_text(), None)
            self.assertNotIn("case object", example or "")
        applied = self.rename("--apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(self.execute(self.guide.name).returncode, 0)

    def test_src_layout_resolves_named_and_relative_project_imports_and_rejects_shadowing(self):
        self.model.unlink()
        src = self.repo / "src"
        src.mkdir()
        for packaged in (False, True):
            with self.subTest(packaged=packaged):
                folder = src / "shop" if packaged else src
                if packaged:
                    folder.mkdir()
                    (folder / "__init__.py").write_text("")
                model = folder / "pricing.py"
                model.write_text(("from .rates import rate" if packaged else "from rates import rate")
                                 + "\ndef price(cents): return rate(cents)\n")
                dependency = folder / "rates.py"
                dependency.write_text("def rate(cents): return cents + 1\n")
                caller = src / "consumer.py"
                caller.write_text(("from shop.pricing import price" if packaged else "from pricing import price") +
                                  "\nassert price(3) == 4\n")
                self.assertEqual(self.execute(str(caller)).returncode, 0)
                location = model.relative_to(self.repo).as_posix() + ":2:5"
                def apply():
                    return self.run_orquesta("rename", location, "--to", "subtotal", "--apply", cwd=self.repo,
                                             env_extra={"ORQUESTA_PYTHON": sys.executable})
                # Simulate a second Python import root with a different provider.
                shadow = self.repo / ("shop" if packaged else "")
                if packaged:
                    shadow.mkdir()
                    (shadow / "__init__.py").write_text("")
                wrong = shadow / "rates.py"
                wrong.write_text("def rate(cents): return cents * 10\n")
                declined = apply()
                self.assertNotEqual(declined.returncode, 0, declined.stdout)
                self.assertIn("def price(", model.read_text())
                self.assertEqual(self.execute(str(caller)).returncode, 0)
                wrong.unlink()
                if packaged:
                    shutil.rmtree(shadow)
                approved = apply()
                self.assertEqual(approved.returncode, 0, approved.stderr)
                self.assertIn("subtotal", caller.read_text())
                self.assertEqual(self.execute(str(caller)).returncode, 0)
                for file in (model, dependency, caller):
                    file.unlink()

    def test_traceback_snapshots_can_publish_the_renamed_consumer_binding(self):
        caller, helper = self.repo / "consumer.py", self.repo / "collectors.py"
        for reexport in (False, True):
            with self.subTest(reexport=reexport):
                if reexport:
                    helper.write_text("from traceback import TracebackException as Snapshot\n"
                                      "capture = Snapshot.from_exception\n")
                    source = "from collectors import capture\n"
                else:
                    source = "import traceback\ncapture = traceback.TracebackException.from_exception\n"
                caller.write_text(source + "from pricing import price\nassert price() == 7\n"
                                  "try:\n    raise ValueError()\nexcept ValueError as error:\n"
                                  "    snap = capture(error, capture_locals=True)\n"
                                  "    print(sorted(snap.stack[0].locals))\n")
                before = self.execute(caller.name)
                self.assertEqual(before.returncode, 0, before.stderr)
                self.assertIn("price", before.stdout)
                blocked = self.rename("--apply")
                self.assertNotEqual(blocked.returncode, 0, blocked.stdout)
                self.assertIn((helper if reexport else caller).name, blocked.stderr)
                self.assertEqual(self.execute(caller.name).stdout, before.stdout)

    def test_markup_cannot_hide_qualified_or_multiline_python_references(self):
        import cmd_symbols
        import re
        from unittest.mock import patch
        scope = cmd_symbols.PythonRenameScope(["pricing.py"], {"pricing": ["currency"]})
        names = re.compile(r"\b(price|subtotal)\b")
        renderer = sys.executable if importlib.util.find_spec("markdown_it") else os.environ.get("ORQUESTA_TEST_COMMONMARK_PYTHON")
        header = "<!-- Notes for maintainers\n```javascript\n-->\n\n~~~python\n"
        cases = [
            ("import pricing as model\nassert model.price() == 7", True),
            ("import pricing as model\nobserved = (\n    model\n    .price()\n)\nassert observed == 7", True),
            ("from pricing import (\n    price as calculate,\n)\nassert calculate() == 7", True),
            ("from pricing import currency\nassert currency == 'CLP'", False),
        ]
        for code, affected in cases:
            text = header + code + "\n~~~\n"
            with self.subTest(code=code):
                self.guide.write_text(text)
                if renderer:
                    script = ("from markdown_it import MarkdownIt\nfrom pathlib import Path\n"
                              "blocks = [t for t in MarkdownIt('commonmark').parse(Path('README.md').read_text()) if t.type == 'fence']\n"
                              "assert len(blocks) == 1 and blocks[0].info == 'python'\nexec(blocks[0].content)\n")
                    subprocess.run([renderer, "-B", "-c", script], cwd=self.repo, check=True, capture_output=True)
                with patch.dict(sys.modules, {"markdown_it": None}):
                    example = cmd_symbols.markdown_python_examples(text, None)
                    self.assertEqual(cmd_symbols.python_code_uses_names(example or "", names, scope, declared=True), affected)
                for host in {sys.executable, renderer} - {None}:
                    preview = self.rename("--json", host=host)
                    self.assertEqual(preview.returncode, 0, preview.stderr)
                    self.assertEqual(json.loads(preview.stdout)["incomplete"], affected, preview.stdout)
                if affected:
                    self.assertNotEqual(self.rename("--apply").returncode, 0)
        result = self.rename("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_uncertain_markup_preserves_static_receivers_in_newer_python_syntax(self):
        import cmd_symbols
        import re
        from unittest.mock import patch
        for expression in ("type(fees.price())", 'type(f"{fees.price()}")'):
            with self.subTest(expression=expression):
                source = ("<!--\n```js\n-->\n~~~\nimport pricing as fees\n"
                          f"type Value = {expression}\nassert Value.__value__ is not None\n~~~\n")
                with patch.dict(sys.modules, {"markdown_it": None}):
                    content = cmd_symbols.markdown_python_examples(source, None)
                self.assertTrue(cmd_symbols.python_code_uses_names(content, re.compile(r"\b(price|subtotal)\b"),
                                                                  cmd_symbols.PythonRenameScope(["pricing.py"]), declared=True))

    def test_observing_a_callable_that_contains_an_edited_binding_needs_preview(self):
        caller, reader = self.repo / "consumer.py", self.repo / "reader.py"
        base = "from pricing import price\ndef render(): return price()\n"
        for body in ("assert render.__code__.co_names[0].startswith('pr')\n",
                     "alias = render\nassert alias.__code__.co_names[0].startswith('pr')\n",
                     "def names(fn): return fn.__code__.co_names\nassert names(render)[0].startswith('pr')\n",
                     "from dis import get_instructions\nassert any(str(i.argval).startswith('pr') for i in get_instructions(render))\n"):
            with self.subTest(body=body):
                caller.write_text(base + body)
                self.assertEqual(self.execute(caller.name).returncode, 0)
                blocked = self.rename("--apply")
                self.assertNotEqual(blocked.returncode, 0, blocked.stdout)
                self.assertIn(caller.name, blocked.stderr)
        caller.write_text(base)
        reader.write_text("from consumer import render as show\nassert show.__code__.co_names[0].startswith('pr')\n")
        self.assertEqual(self.execute(reader.name).returncode, 0)
        blocked = self.rename("--apply")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn(reader.name, blocked.stderr)
        (self.repo / "bridge.py").write_text("from consumer import render as viewer\n")
        for source in ("from bridge import viewer as preview\n", "import bridge\n"):
            reader.write_text(source + "from dis import get_instructions\n"
                              f"assert any(str(i.argval).startswith('pr') for i in get_instructions({'preview' if ' as ' in source else 'bridge.viewer'}))\n")
            self.assertEqual(self.execute(reader.name).returncode, 0)
            blocked = self.rename("--apply")
            self.assertNotEqual(blocked.returncode, 0, blocked.stdout)
            self.assertIn(reader.name, blocked.stderr)
        reader.write_text("from consumer import render\nassert render() == 7\n")
        self.guide.write_text("```python\nfrom bridge import viewer as check\nfrom dis import get_instructions\n"
                              "assert any(str(i.argval).startswith('pr') for i in get_instructions(check))\n```\n")
        self.assertEqual(self.execute("-c", self.guide.read_text().split("```")[1].split("\n", 1)[1]).returncode, 0)
        blocked = self.rename("--apply")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn(self.guide.name, blocked.stderr)
        self.guide.unlink()
        caller.write_text("import pricing\nfrom dis import get_instructions\ndef render(): return pricing.price()\n"
                          "assert any(str(i.argval).startswith('pr') for i in get_instructions(globals()['render']))\n")
        self.assertEqual(self.execute(caller.name).returncode, 0)
        blocked = self.rename("--apply")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn(caller.name, blocked.stderr)
        caller.write_text(base + "def noise(): return 2\nassert noise.__code__.co_names == ()\n")
        result = self.rename("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.execute(reader.name).returncode, 0)

    def test_literal_exception_only_formatting_cannot_observe_the_renamed_code(self):
        caller, reporter = self.repo / "consumer.py", self.repo / "reporter.py"
        caller.write_text("from pricing import price\nassert price() == 7\n")
        for used, imported, name in ((False, "from traceback import format_exception_only as describe", "describe"),
                                     (True, "from traceback import format_exception_only as describe", "describe"),
                                     (True, "import traceback as tb", "tb.format_exception_only")):
            with self.subTest(used=used, imported=imported):
                reporter.write_text(imported + f"\ndef message(): return {name}(ValueError, ValueError('literal error'))\n")
                caller.write_text("from pricing import price\nassert price() == 7\n"
                                  + ("from reporter import message\nassert message() == ['ValueError: literal error\\n']\n" if used else ""))
                self.assertEqual(self.execute(caller.name).returncode, 0)
                preview = self.rename("--json")
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertFalse(json.loads(preview.stdout)["incomplete"], preview.stdout)
        reporter.write_text("from traceback import format_exception_only as format_error\n"
                            "def message():\n    error = ValueError('literal error')\n    return format_error(type(error), error)\n")
        result = self.rename("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.execute(caller.name).returncode, 0)

    def test_reexported_builtin_observers_use_the_callers_namespace(self):
        helpers, bridge, client = (self.repo / p for p in ("helpers.py", "bridge.py", "client.py"))
        for export, forward, use, call in (
                ("from builtins import globals as listing", "from helpers import listing as names",
                 "from bridge import names as observe", "observe()"),
                ("from builtins import locals as listing", "from helpers import listing as names",
                 "import bridge as support", "support.names()"),
                ("import builtins as namespace", "from helpers import namespace as names",
                 "from bridge import names as observe", "observe.vars()"),
                ("def observer(): return globals", "from helpers import observer",
                 "from bridge import observer", "observer()()")):
            with self.subTest(export=export, use=use):
                helpers.write_text(export + "\n")
                bridge.write_text(forward + "\n")
                original = use + "\nfrom pricing import price\nassert price() == 7\n"
                assertion = f"assert any(n.startswith('pri') for n in {call})\n"
                client.write_text(original + assertion)
                self.assertEqual(self.execute(client.name).returncode, 0)
                client.write_text(original.replace("import price", "import price as subtotal")
                                  .replace("assert price()", "assert subtotal()") + assertion)
                self.assertIn("AssertionError", self.execute(client.name).stderr)
                client.write_text(original + assertion)
                result = self.rename("--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(json.loads(result.stdout)["incomplete"], result.stdout)
                refused = self.rename("--apply")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("Runtime name lookup", refused.stderr)
                self.assertEqual(self.execute(client.name).returncode, 0)

        package = self.repo / "helpers_pkg"
        package.mkdir()
        (package / "__init__.py").write_text("")
        (package / "observe.py").write_text("from builtins import globals as listing\n")
        client.write_text("import helpers_pkg.observe\nfrom pricing import price\nassert price() == 7\n"
                          "assert any(n.startswith('pri') for n in helpers_pkg.observe.listing())\n")
        self.assertEqual(self.execute(client.name).returncode, 0)
        blocked = self.rename("--apply")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Runtime name lookup", blocked.stderr)

        helpers.write_text("from builtins import dir as listing\n")
        bridge.write_text("from helpers import listing as names\n")
        client.write_text("from pricing import price\nfrom bridge import names\n"
                          "assert price() == 7 and 'real' in names(2)\n")
        applied = self.rename("--apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(self.execute(client.name).returncode, 0)

    def test_dynamic_builtin_aliases_reexports_and_callbacks_are_traced(self):
        helper, bridge, client = (self.repo / p for p in ("helpers.py", "bridge.py", "client.py"))
        prefix = "from pricing import price\nassert price() == 7\n"
        for export, forward, use, assertion in (
                ("from builtins import eval as run", "from helpers import run as use",
                 "from bridge import use as perform", "assert perform('pri' + 'ce()') == 7"),
                ("from builtins import exec as run", "from helpers import run as use",
                 "import bridge", "bridge.use('assert pri' + 'ce() == 7')"),
                ("from builtins import eval as run", "from helpers import run\ndef callback(): return run",
                 "from bridge import callback", "assert callback()('pri' + 'ce()') == 7"),
                ("import builtins as api", "from helpers import api as engine",
                 "from bridge import engine", "assert engine.eval('pri' + 'ce()') == 7"),
                ("from builtins import __dict__ as bindings", "from helpers import bindings as objects",
                 "from bridge import objects", "assert objects['e'+'val']('pri'+'ce()') == 7")):
            with self.subTest(export=export, call=assertion):
                helper.write_text(export + "\n")
                bridge.write_text(forward + "\n")
                client.write_text(prefix + use + "\n" + assertion + "\n")
                self.assertEqual(self.execute(client.name).returncode, 0)
                original = client.read_text()
                client.write_text(original.replace("import price", "import price as subtotal")
                                  .replace("assert price()", "assert subtotal()"))
                self.assertIn("NameError", self.execute(client.name).stderr)
                client.write_text(original)
                preview = self.rename("--json")
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertTrue(json.loads(preview.stdout)["incomplete"], preview.stdout)
                blocked = self.rename("--apply")
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn("Runtime name lookup", blocked.stderr)
                self.assertEqual(self.execute(client.name).returncode, 0)
        # Both module and member are assembled at runtime, independently of the
        # static import graph. The real builtin still executes the expression.
        helper.write_text("from builtins import eval as run\n")
        bridge.write_text("from helpers import run as use\n")
        client.write_text("from bridge import use\nassert use(\"__import__('pric\"+\"ing').pri\"+\"ce()\") == 7\n")
        self.assertEqual(self.execute(client.name).returncode, 0)
        self.assertIn("Runtime name lookup", self.rename("--apply").stderr)
        helper.write_text("from builtins import sum as run\n")
        bridge.write_text("from helpers import run as use\n")
        client.write_text(prefix + "from bridge import use\nassert use([3, 4]) == 7\n")
        applied = self.rename("--apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(self.execute(client.name).returncode, 0)

    def test_reexported_dynamic_lookup_and_mutation_share_the_same_guard(self):
        helper, client = self.repo / "helpers.py", self.repo / "client.py"
        cases = [
            ("builtins", "compile", "action('1', '<fixture>', 'eval')"),
            ("builtins", "getattr", "assert action(2, 'real') == 2"),
            ("builtins", "hasattr", "assert action(2, 'real')"),
            ("builtins", "setattr", "action(Item, 'count', 2)"),
            ("builtins", "delattr", "action(Item, 'count')"),
            ("builtins", "__import__", "assert action('math').pi > 3"),
            ("builtins", "__getattribute__", "assert action('len')([2]) == 1"),
            ("importlib", "import_module", "assert action('math').pi > 3"),
        ]
        for provider, member, statement in cases:
            with self.subTest(provider=provider, member=member):
                helper.write_text(f"from {provider} import {member} as operate\n")
                client.write_text("from helpers import operate as action\nfrom pricing import price\n"
                                  "class Item: count = 1\nassert price() == 7\n" + statement + "\n")
                self.assertEqual(self.execute(client.name).returncode, 0)
                result = self.rename("--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertTrue(report["incomplete"], report)
                self.assertIn("Runtime name lookup", " ".join(report["warnings"]))
