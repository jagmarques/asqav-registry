"""Backward-compatibility gate probes (criterion 523).

Each probe copies the tree to a scratch dir, mutates one registry fact,
and runs that copy's validate.py: deletions and renames must fail loud
naming the entry, while a deprecation flip stays green. Run against a
validate.py without the gate, the exit-1 assertions fail — the red
proof the gate is what fires.
"""
from __future__ import annotations

import os
from pathlib import Path

from registry_support import (
    FIELDS,
    NAMESPACES,
    advance,
    rewrite,
    run_validator,
    set_first_deprecated,
    snapshot,
)


def test_missing_jsonschema_fails_loud(tree: Path, tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.mkdir()
    (blocker / "jsonschema.py").write_text('raise ImportError("blocked for test")\n')
    env = {**os.environ, "PYTHONPATH": str(blocker)}
    proc = run_validator(tree, env=env)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "jsonschema is required" in proc.stderr
    assert "NOTE:" not in proc.stderr


def test_clean_tree_passes(tree: Path) -> None:
    proc = run_validator(tree)
    assert proc.returncode == 0, proc.stderr


def test_deleted_field_fails_naming_it(tree: Path) -> None:
    def drop(doc: dict) -> None:
        doc["entries"] = [
            e for e in doc["entries"] if e["field_name"] != "authorized_under_mandate"
        ]

    rewrite(tree, FIELDS, drop)
    advance(tree)
    proc = run_validator(tree)
    assert proc.returncode == 1, proc.stderr
    assert "field_name 'authorized_under_mandate' removed or renamed" in proc.stderr


def test_renamed_namespace_fails(tree: Path) -> None:
    def rename(doc: dict) -> None:
        for e in doc["entries"]:
            if e["namespace"] == "protectmcp:restraint":
                e["namespace"] = "protectmcp:restraint2"

    rewrite(tree, NAMESPACES, rename)
    advance(tree)
    proc = run_validator(tree)
    assert proc.returncode == 1, proc.stderr
    assert "namespace 'protectmcp:restraint' removed or renamed" in proc.stderr


def test_deprecated_flip_stays_green(tree: Path) -> None:
    set_first_deprecated(tree, FIELDS, False)
    snapshot(tree)
    set_first_deprecated(tree, FIELDS, True)
    advance(tree)
    proc = run_validator(tree)
    assert proc.returncode == 0, proc.stderr
