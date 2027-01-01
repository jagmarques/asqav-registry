"""Scratch copies of this repository for the registry gate tests."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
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
    """A minor version above the current one absent from the scratch changelog."""
    major, minor, _patch = (int(part) for part in read(root, FIELDS)["version"].split("."))
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    while True:
        minor += 1
        candidate = f"{major}.{minor}.0"
        if f"[{candidate}]" not in changelog:
            return candidate


def advance(root: Path) -> None:
    """Move both registries to the next minor version, with its heading."""
    version = next_version(root)
    set_version(root, version)
    append_changelog(root, f"## [{version}] - 2027-01-01")


def ensure_active(root: Path, name: str) -> None:
    """Guarantee at least one active (non-deprecated) entry exists in `name`."""
    def activate(doc: dict) -> None:
        if any(not e.get("deprecated") for e in doc["entries"]):
            return
        doc["entries"][0].pop("deprecated", None)

    rewrite(root, name, activate)


def retire_active(root: Path, name: str) -> None:
    """Deprecate the first entry that is still active."""
    def retire(doc: dict) -> None:
        entry = next(e for e in doc["entries"] if not e.get("deprecated"))
        entry["deprecated"] = True

    rewrite(root, name, retire)


def later_release(root: Path) -> None:
    """Releases that reorder entries, retire the first one and pass 9.9.9."""
    def publish(doc: dict) -> None:
        doc["entries"].reverse()
        doc["entries"][0]["deprecated"] = True
        doc["updated"] = "2027-02-01"

    for name in REGISTRIES:
        rewrite(root, name, publish)
    major = int(read(root, FIELDS)["version"].split(".")[0])
    for version in ("9.9.9", f"{major + 9}.0.0"):
        set_version(root, version)
        append_changelog(root, f"## [{version}] - 2027-02-01")


def snapshot(root: Path) -> None:
    """Make previous.json the release that the tree holds now."""
    docs = {name: read(root, name) for name in REGISTRIES}
    write(root, "previous.json", {
        name: {"version": doc["version"], "entries": doc["entries"]}
        for name, doc in docs.items()
    })
