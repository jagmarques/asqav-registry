"""Scratch copies of this repository for the registry gate tests."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from itertools import count
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from validate import SNAPSHOT_RULES  # noqa: E402

ENTRY_KEYS = tuple((name, key) for name, key, _attrs in SNAPSHOT_RULES)
REGISTRIES = tuple(name for name, _key in ENTRY_KEYS)
FIELDS = next(name for name, key in ENTRY_KEYS if key == "field_name")
NAMESPACES = next(name for name, key in ENTRY_KEYS if key == "namespace")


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


def next_version(root: Path) -> str:
    """The next minor version that the changelog has no heading for."""
    major, minor, _patch = read(root, FIELDS)["version"].split(".")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    later = (f"{major}.{number}.0" for number in count(int(minor) + 1))
    return next(version for version in later if f"## [{version}]" not in changelog)


def advance(root: Path) -> None:
    """Move both registries to the next minor version, with its heading."""
    version = next_version(root)
    set_version(root, version)
    append_changelog(root, f"## [{version}] - 2027-01-01")


def set_first_deprecated(root: Path, name: str, deprecated: bool) -> None:
    rewrite(root, name, lambda doc: doc["entries"][0].update(deprecated=deprecated))


def later_release(root: Path) -> None:
    """Releases that reorder and retire all entries, pass 9.9.9 and plan one more."""
    def publish(doc: dict) -> None:
        doc["entries"].reverse()
        for entry in doc["entries"]:
            entry["deprecated"] = True
        doc["updated"] = "2027-02-01"

    for name in REGISTRIES:
        rewrite(root, name, publish)
    major = int(read(root, FIELDS)["version"].split(".")[0])
    for version in ("9.9.9", f"{major + 9}.0.0"):
        set_version(root, version)
        append_changelog(root, f"## [{version}] - 2027-02-01")
    append_changelog(root, f"## [{next_version(root)}] - planned")


def snapshot(root: Path) -> None:
    """Make previous.json the release that the tree holds now."""
    docs = {name: read(root, name) for name in REGISTRIES}
    write(root, "previous.json", {
        name: {"version": doc["version"], "entries": doc["entries"]}
        for name, doc in docs.items()
    })
