"""Scratch copies of this repository for the registry gate tests."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FIELDS = "extension-fields.json"
NAMESPACES = "type-namespaces.json"
REGISTRIES = (FIELDS, NAMESPACES)


def scratch_tree(tmp_path: Path) -> Path:
    """A runnable copy: validator plus everything it reads."""
    root = tmp_path / "registry-copy"
    shutil.copytree(
        REPO_ROOT, root, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules")
    )
    return root


def run_validator(root: Path, env=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "validate.py"], cwd=root, capture_output=True, text=True, env=env
    )


def read(root: Path, name: str) -> dict:
    return json.loads((root / "registry" / name).read_text(encoding="utf-8"))


def write(root: Path, name: str, doc: object) -> None:
    (root / "registry" / name).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def rewrite(root: Path, name: str, mutate) -> None:
    doc = read(root, name)
    mutate(doc)
    write(root, name, doc)


def set_version(root: Path, version: str) -> None:
    for name in REGISTRIES:
        rewrite(root, name, lambda doc: doc.update(version=version))


def append_changelog(root: Path, text: str) -> None:
    with (root / "CHANGELOG.md").open("a", encoding="utf-8") as handle:
        handle.write(f"\n{text}\n")


def advance(root: Path) -> None:
    """Move both registries to the next minor version, with its heading."""
    major, minor, _patch = read(root, FIELDS)["version"].split(".")
    version = f"{major}.{int(minor) + 1}.0"
    set_version(root, version)
    append_changelog(root, f"## [{version}] - 2027-01-01")


def snapshot(root: Path) -> None:
    """Make previous.json the release that the tree holds now."""
    docs = {name: read(root, name) for name in REGISTRIES}
    write(root, "previous.json", {
        name: {"version": doc["version"], "entries": doc["entries"]}
        for name, doc in docs.items()
    })
