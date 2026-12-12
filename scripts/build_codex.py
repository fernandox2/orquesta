import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "codex-plugin"
COMMON_LIBRARIES = (
    "orquesta_main.py", "orquesta_platform.py", "orquesta_registro.py", "orquesta_policy.py",
    "orquesta_ledger.py", "orquesta_usage.py", "orquesta_route.py", "orquesta_workflow.py",
    "cmd_follow.py", "cmd_symbols.py", "orquesta_rename_verify.py", "orquesta_typescript.cjs", "orquesta_review_evidence.py",
    "orquesta_feedback.py", "cmd_workflow.py", "orquesta_benchmark.py", "cmd_tasks.py", "cmd_clean.py", "cmd_wait_ci.py",
)


def ignored_files(directory, names):
    ignored = {"__pycache__"}
    # Codex 0.174 skips bundled hooks when the portable root manifest is present.
    if Path(directory) == SOURCE:
        ignored.add("plugin.json")
    return ignored.intersection(names)


def build(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    plugin = output / "orquesta-codex"
    shutil.copytree(SOURCE, plugin, dirs_exist_ok=True, ignore=ignored_files)
    (plugin / "plugin.json").unlink(missing_ok=True)
    for name in COMMON_LIBRARIES:
        shutil.copy2(ROOT / "plugin" / "lib" / name, plugin / "lib" / name)
    (plugin / "bin").mkdir(exist_ok=True)
    for name in ("orquesta", "orquesta.cmd"):
        shutil.copy2(ROOT / "plugin" / "bin" / name, plugin / "bin" / name)
    shutil.copy2(ROOT / "LICENSE", plugin / "LICENSE")
    manifest = {
        "name": "orquesta-native",
        "interface": {"displayName": "Orquesta"},
        "plugins": [{
            "name": "orquesta-codex",
            "source": {"source": "local", "path": "./orquesta-codex"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Productivity",
        }],
    }
    marketplace = output / ".agents" / "plugins" / "marketplace.json"
    marketplace.parent.mkdir(parents=True, exist_ok=True)
    marketplace.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return plugin


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a self-contained Orquesta marketplace for Codex.")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "codex")
    args = parser.parse_args()
    print(build(args.output))
