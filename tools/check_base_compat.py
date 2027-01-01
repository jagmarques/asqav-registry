#!/usr/bin/env python3
"""Check registry compatibility against a git ref that the pull request cannot edit."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import validate as registry_validate  # noqa: E402
from vocabulary.validate import loads  # noqa: E402

SNAPSHOT_FILES = ("extension-fields.json", "type-namespaces.json")


def _git_show(ref: str, path: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{ref}:{path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ValueError(f"cannot read {path} at {ref}: {proc.stderr.strip()}")
    return proc.stdout


def check_ref(ref: str) -> list[str]:
    errors: list[str] = []
    try:
        base = {name: loads(_git_show(ref, f"registry/{name}")) for name in SNAPSHOT_FILES}
        current = {
            name: loads((ROOT / "registry" / name).read_text(encoding="utf-8"))
            for name in SNAPSHOT_FILES
        }
    except (OSError, UnicodeError, ValueError) as exc:
        return [f"base-compat: {exc}"]
    fields = current["extension-fields.json"]
    namespaces = current["type-namespaces.json"]
    registry_validate.compare_snapshot(base, fields, namespaces, errors, label=f"base {ref}")
    registry_validate.check_version_advance(base, fields, namespaces, errors)
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref")
    args = parser.parse_args(argv)
    errors = check_ref(args.ref)
    for err in errors:
        print("FAIL " + err, file=sys.stderr)
    if errors:
        print(f"\n{len(errors)} problem(s)", file=sys.stderr)
        return 1
    print(f"OK: registry compatible with {args.ref}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
