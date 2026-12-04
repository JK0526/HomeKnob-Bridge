"""Build the versioned Bridge installation ZIP from tracked release files."""
import json
import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = "custom_components/homeknob"
version = json.loads((ROOT / COMPONENT / "manifest.json").read_text())["version"]
output = Path(sys.argv[1]) / f"HomeKnob-Bridge-{version}.zip"
output.parent.mkdir(parents=True, exist_ok=True)
files = subprocess.check_output(
    ["git", "ls-files", "-z", "--", "LICENSE", "README.md", "CHANGELOG.md", COMPONENT],
    cwd=ROOT,
).decode().split("\0")
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for name in filter(None, files):
        path = Path(name)
        if any(part.startswith(".") or part in {"__MACOSX", "__pycache__"} for part in path.parts):
            continue
        if path.suffix in {".pyc", ".pyo", ".tmp", ".swp"} or name.endswith("~"):
            continue
        archive.write(ROOT / path, name)
print(output)
