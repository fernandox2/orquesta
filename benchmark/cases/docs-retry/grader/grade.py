from pathlib import Path

assert Path("README.md").read_text(encoding="utf-8") == (
    "# Client\n\nThe client retries at most 2 times.\nEach attempt has a 10-second timeout.\n"
)
assert sorted(file.name for file in Path(".").iterdir()) == [".orquesta.json", "README.md", "grade.py"]
