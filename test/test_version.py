import datetime
import json
import re
import unittest
from pathlib import Path

from support import ROOT

SEMVER = (
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?"
)


class VersionTests(unittest.TestCase):
    def read_manifest(self, path):
        return json.loads((Path(ROOT) / path).read_text(encoding="utf-8"))

    def version(self):
        version = self.read_manifest("plugin/.claude-plugin/plugin.json").get("version")
        self.assertIsInstance(version, str)
        self.assertIsNotNone(re.fullmatch(SEMVER, version), version)
        return version

    def test_plugin_declares_a_semver_version(self):
        self.version()

    def test_marketplace_leaves_the_version_to_the_plugin(self):
        marketplace = self.read_manifest(".claude-plugin/marketplace.json")
        entries = [entry for entry in marketplace.get("plugins", []) if entry.get("name") == "orquesta"]
        self.assertTrue(entries, "Orquesta entry missing from the marketplace")
        self.assertNotIn("version", entries[0])

    def test_changelog_has_a_dated_heading_for_the_plugin_version(self):
        version = self.version()
        changelog = (Path(ROOT) / "CHANGELOG.md").read_text(encoding="utf-8")
        heading = re.search(r"^## " + re.escape(version) + r" · (.*)$", changelog, re.MULTILINE)
        self.assertIsNotNone(heading, f"CHANGELOG.md has no heading for {version}")
        date = heading.group(1)
        self.assertRegex(date, r"^\d{4}-\d{2}-\d{2}$")
        datetime.date.fromisoformat(date)
