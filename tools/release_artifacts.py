#!/usr/bin/env python3
"""Build a deterministic complete public source candidate; never tag or publish."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ROOT_SUFFIXES = {".md", ".cff", ".json", ".toml", ".in", ".sh", ".txt"}
DIRECTORIES = {".github", "native", "pi", "tools", "tests", "firmware", "docs", "examples"}
SUFFIXES = ROOT_SUFFIXES | {".jsonl", ".py", ".cpp", ".h", ".map", ".ino", ".html", ".js", ".css", ".yml", ".jpeg"}
REQUIRED = ("LICENSE", "pyproject.toml", "setup.py", "native/capture_engine.cpp", "pi/version.py", "pi/static/index.html",
            "firmware/PulseBridgeESP32/PulseBridgeESP32.ino", "tests/test_protocol_v3.py")


def build(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output == root:
        raise ValueError("Release output must not be the source root")
    match = re.search(r'^__version__ = "([0-9]+(?:\.[0-9]+)*(?:\.dev[0-9]+)?)"$',
                      (root / "pi/version.py").read_text(), re.MULTILINE)
    if match is None:
        raise ValueError("Unsupported software version in pi/version.py")
    version = match.group(1)
    files = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if output in path.parents:
            continue
        if path.is_symlink() or not path.is_file():
            continue
        if any(part in {".git", ".venv", "venv", "__pycache__", "node_modules", "build", "dist"}
               or part.endswith(".egg-info") for part in relative.parts):
            continue
        if len(relative.parts) == 1:
            include = path.suffix in ROOT_SUFFIXES or path.name in {"LICENSE", ".gitignore", "setup.py"}
        else:
            include = relative.parts[0] in DIRECTORIES and path.suffix in SUFFIXES
        if include:
            files.append((relative.as_posix(), path.read_bytes()))
    names = {name for name, _ in files}
    missing = set(REQUIRED) - names
    if missing:
        raise ValueError("Incomplete source: " + ", ".join(sorted(missing)))
    output.mkdir(parents=True, exist_ok=True)
    manifest = {name: hashlib.sha256(data).hexdigest() for name, data in files}
    archive = output / ("PulseBridge-Community-" + version + ".zip")
    prefix = "PulseBridge-Community-" + version + "/"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name, data in files:
            entry = zipfile.ZipInfo(prefix + name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(entry, data)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (output / "SHA256SUMS.txt").write_text(digest + "  " + archive.name + "\n")
    return dict(version=version, files=len(files), archive=str(archive), sha256=digest,
                publication="NOT_PUBLISHED", manifest=str(output / "manifest.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(ROOT, args.out), indent=2))


if __name__ == "__main__":
    main()
