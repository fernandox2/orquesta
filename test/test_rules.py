import re
from pathlib import Path

from support import PLUGIN, OrquestaTestCase


PLUGIN_ROOT = Path(PLUGIN)
RULES = (PLUGIN_ROOT / "rules.md", PLUGIN_ROOT / "rules-codex.md")


class RulesTests(OrquestaTestCase):
    def test_mixed_rules_fit_the_session_start_budget(self):
        context = "\n".join(path.read_text(encoding="utf-8") for path in RULES)
        self.assertLessEqual(len(context), 10_000)

    def test_documented_commands_appear_in_help(self):
        result = self.run_orquesta("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = set(re.findall(r"(?m)^  ([a-z][\w-]*) {2,}\S", result.stdout))
        self.assertTrue(commands, "orquesta --help has no command list")
        help_words = {}
        for path in (*RULES, *sorted(PLUGIN_ROOT.glob("skills/*/SKILL.md"))):
            content = path.read_text(encoding="utf-8")
            citations = re.findall(r"`(orquesta[ \t]+[^`\n]+)`", content)
            for citation in sorted(set(citations)):
                _, command, *args = re.sub(r'"?<[^>]+>"?', "", citation).split()
                with self.subTest(file=str(path.relative_to(PLUGIN_ROOT)), citation=citation):
                    self.assertIn(command, commands)
                    if command not in help_words:
                        result = self.run_orquesta(command, "--help")
                        self.assertEqual(result.returncode, 0, result.stderr)
                        help_words[command] = set(re.findall(r"[\w-]+", result.stdout))

                    args = [arg.strip("[]") for arg in args if arg != "-"]
                    required_words = [arg.partition("=")[0] for arg in args
                                      if arg.startswith("--") and arg != "--"]
                    for arg in args:
                        if arg.startswith("-"):
                            break
                        if re.fullmatch(r"\w[\w-]*", arg):
                            required_words.append(arg)
                    for word in required_words:
                        self.assertIn(word, help_words[command])
        self.assertTrue(help_words, "No orquesta commands cited in rules or skills")
