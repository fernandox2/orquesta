import json
import os
import unittest
from pathlib import Path

from support import OrquestaTestCase, ROOT, write_file

import orquesta_policy as policy


SCHEMA = Path(ROOT) / "schema" / "orquesta.schema.json"


class Recorder(dict):
    def __init__(self, value, seen):
        super().__init__(value)
        self.seen = seen

    def get(self, key, default=None):
        self.seen.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.seen.add(key)
        return super().__getitem__(key)

    def __contains__(self, key):
        self.seen.add(key)
        return super().__contains__(key)


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        self.check = self.schema["definitions"]["check"]
        self.benchmark = self.schema["definitions"]["benchmark"]

    def test_listed_keys_cover_everything_validation_reads(self):
        top, inner = set(), set()
        entry = {"command": ["true"], "paths": ["**"]}
        policy.validate_policy(Recorder({
            "version": 1,
            "checks": [Recorder({**entry, "id": "a"}, inner)],
            "benchmarks": [Recorder({**entry, "id": "b", "max_ratio": 1.1}, inner)],
        }, top))
        self.assertEqual(top, set(policy.POLICY_KEYS))
        self.assertEqual(inner, set(policy.CHECK_KEYS) | set(policy.BENCHMARK_KEYS))

    def test_schema_declares_exactly_the_keys_the_code_reads(self):
        for node, keys in ((self.schema, policy.POLICY_KEYS), (self.check, policy.CHECK_KEYS),
                           (self.benchmark, policy.BENCHMARK_KEYS)):
            self.assertEqual(set(node["properties"]), set(keys))
            self.assertIs(node["additionalProperties"], False)
            for name, value in node["properties"].items():
                self.assertTrue(value.get("description"), name)
                self.assertNotIn("\n", value["description"])

    def test_repository_policy_uses_only_declared_properties(self):
        data = json.loads((Path(ROOT) / ".orquesta.json").read_text(encoding="utf-8"))
        policy.validate_policy(data)
        self.assertEqual(data["$schema"], policy.SCHEMA_URL)
        self.assertLessEqual(set(data), set(self.schema["properties"]))
        for field, node in (("checks", self.check), ("benchmarks", self.benchmark)):
            for entry in data.get(field, []):
                self.assertLessEqual(set(entry), set(node["properties"]))


class DetectChecksTests(OrquestaTestCase):
    def detect(self, files):
        root = Path(self.tmp) / "project {}".format(len(os.listdir(self.tmp)))
        root.mkdir()
        for name, text in files.items():
            write_file(str(root / name), text)
        checks = policy.detect_checks(root)
        self.assertTrue(all(check["paths"] == ["**"] for check in checks))
        self.assertEqual(len(checks), len({check["id"] for check in checks}))
        return {check["id"]: check["command"] for check in checks}

    def test_dotnet(self):
        for marker in ("app.sln", "app.csproj", "app.fsproj"):
            self.assertEqual(self.detect({marker: ""}), {"dotnet": ["dotnet", "test"]})
        self.assertEqual(self.detect({"a.csproj": "", "b.csproj": ""}), {"dotnet": ["dotnet", "test"]})

    def test_deno(self):
        for marker in ("deno.json", "deno.jsonc"):
            self.assertEqual(self.detect({marker: "{}"}), {"deno": ["deno", "test"]})

    def test_ruby(self):
        self.assertEqual(self.detect({"Gemfile": "", "Rakefile": "", "spec/a_spec.rb": ""}),
                         {"rspec": ["bundle", "exec", "rspec"]})
        self.assertEqual(self.detect({"Gemfile": "", "Rakefile": ""}),
                         {"ruby": ["bundle", "exec", "rake", "test"]})
        self.assertEqual(self.detect({"Gemfile": ""}), {})

    def test_php(self):
        self.assertEqual(self.detect({"composer.json": '{"scripts": {"test": "phpunit"}}', "phpunit.xml": ""}),
                         {"composer": ["composer", "test"]})
        for marker in ("phpunit.xml", "phpunit.xml.dist"):
            self.assertEqual(self.detect({marker: ""}), {"phpunit": ["vendor/bin/phpunit"]})
        for content in ("{", "[]", '{"scripts": ["test"]}'):
            self.assertEqual(self.detect({"composer.json": content}), {})
            self.assertEqual(self.detect({"composer.json": content, "phpunit.xml": ""}),
                             {"phpunit": ["vendor/bin/phpunit"]})

    def test_make(self):
        expected = {"make": ["make", "test"]}
        for marker in ("Makefile", "makefile", "GNUmakefile"):
            self.assertEqual(self.detect({marker: "test:\n\ttrue\n"}), expected)
        for content in ("build test: deps\n", "test::\n\ttrue\n", "test : deps\n"):
            self.assertEqual(self.detect({"Makefile": content}), expected, content)
        for content in ("tests:\n", "unit-test:\n", ".PHONY: test\n", "test := 1\n", "test::= 1\n",
                        "all:\n\ttest: x\n", "# test:\n"):
            self.assertEqual(self.detect({"Makefile": content}), {}, content)

    def test_make_is_only_a_fallback(self):
        makefile = "test:\n\ttrue\n"
        self.assertEqual(list(self.detect({"Makefile": makefile, "go.mod": ""})), ["go"])
        self.assertEqual(list(self.detect({"Makefile": makefile, "deno.json": "{}"})), ["deno"])
        self.assertEqual(list(self.detect({"Makefile": makefile, "package.json": '{"scripts": {"lint": "x"}}'})),
                         ["lint"])

    def test_undecodable_markers_are_skipped(self):
        root = Path(self.tmp) / "binary"
        root.mkdir()
        for name in ("Makefile", "composer.json", "package.json"):
            (root / name).write_bytes(b"\xff\xfe\ntest:\n")
        self.assertEqual(policy.detect_checks(root), [])

    def test_prepare_writes_the_schema_first(self):
        root = Path(self.git_repo(os.path.join(self.tmp, "repo"), remote=False))
        with self.patched_environ():
            for local in (False, True):
                path, created = policy.prepare(root, local=local)
                self.assertTrue(created)
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(next(iter(data.items())), ("$schema", policy.SCHEMA_URL))
                if not local:
                    path.unlink()


if __name__ == "__main__":
    unittest.main()
