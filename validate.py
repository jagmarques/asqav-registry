#!/usr/bin/env python3
"""Validate both registry files against their schemas and the invariants a verifier relies on.

Run: python3 validate.py
Exit code is non-zero on any violation, so CI can gate a registration PR on it.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from vocabulary.validate import load as load_strict_json

ROOT = Path(__file__).resolve().parent
REGISTRY = ROOT / "registry"

VALID_SCOPES = {"signed-payload", "envelope-level", "signing-time declaration"}
RESERVED_ROOT = "protectmcp"
# Maintainer-owned allowlist; new protectmcp entries require a code change.
RESERVED_NAMESPACES = frozenset({
    "protectmcp:acknowledgment",
    "protectmcp:decision",
    "protectmcp:lifecycle",
    "protectmcp:lifecycle:code_authorship",
    "protectmcp:lifecycle:configuration_change",
    "protectmcp:lifecycle:risk_acceptance",
    "protectmcp:observation",
    "protectmcp:observation:result_bound",
    "protectmcp:restraint",
})
SNAPSHOT_RULES = (
    ("extension-fields.json", "field_name", ("scope", "change_controller")),
    ("type-namespaces.json", "namespace", ("change_controller",)),
)
VERSION_PATTERN = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)$")
FENCE = re.compile(r" {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$")
RAW_TEXT_TAG = r"(?:pre|script|style|textarea)"
# How the HTML blocks of CommonMark 4.6 begin and end, the first match wins
HTML_BLOCKS = (
    (re.compile(r" {0,3}<!--"), re.compile(r"-->")),
    (
        re.compile(rf" {{0,3}}<{RAW_TEXT_TAG}(?:[\s>]|$)", re.IGNORECASE),
        re.compile(rf"</{RAW_TEXT_TAG}>", re.IGNORECASE),
    ),
    (re.compile(r" {0,3}<\?"), re.compile(r"\?>")),
    (re.compile(r" {0,3}<!\[CDATA\["), re.compile(r"\]\]>")),
    (re.compile(r" {0,3}<![A-Za-z]"), re.compile(r">")),
    (re.compile(r" {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:[\s/>]|$)"), re.compile(r"^\s*$")),
)
CHANGELOG_HEADING = re.compile(r"^## \[([^\]\s]+)\](?:\s+-\s+.*)?\s*$")


def _load(name: str) -> dict:
    return load_strict_json(REGISTRY / name)


def _version_tuple(version: object) -> tuple[int, int, int] | None:
    match = VERSION_PATTERN.fullmatch(version) if isinstance(version, str) else None
    if match is None:
        return None
    return tuple(int(part) for part in match.groups())


def check_schema(doc: dict, schema_name: str, errors: list[str]) -> None:
    try:
        import jsonschema
    except ImportError:
        errors.append(
            "jsonschema is required; install it with python3 -m pip install jsonschema "
            f"(skipped schema check for {schema_name})"
        )
        return
    try:
        schema = _load(schema_name)
    except (OSError, UnicodeError, ValueError) as exc:
        errors.append(f"{schema_name}: cannot read schema: {exc}")
        return
    validator = jsonschema.Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(doc), key=str):
        errors.append(f"{schema_name}: {list(err.path)}: {err.message}")


def check_fields(doc: dict, errors: list[str]) -> None:
    seen: set[str] = set()
    for e in doc["entries"]:
        name = e["field_name"]
        if name in seen:
            errors.append(f"extension-fields: duplicate field_name {name!r}")
        seen.add(name)
        if e["scope"] not in VALID_SCOPES:
            errors.append(f"extension-fields: {name}: bad scope {e['scope']!r}")
        if not e.get("description", "").strip():
            errors.append(f"extension-fields: {name}: empty description")


def check_namespaces(doc: dict, errors: list[str]) -> None:
    seen: set[str] = set()
    entries = {e["namespace"]: e for e in doc["entries"]}
    root_controllers: dict[str, tuple[str, str]] = {}
    for e in doc["entries"]:
        ns = e["namespace"]
        controller = e["change_controller"]
        if ns in seen:
            errors.append(f"type-namespaces: duplicate namespace {ns!r}")
        seen.add(ns)
        # A bare root is optional, so a parent is required from the third level
        # down, where an orphan would have no controller to inherit
        if ns.count(":") >= 2:
            parent = ns.rsplit(":", 1)[0]
            parent_entry = entries.get(parent)
            if parent_entry is None:
                errors.append(
                    f"type-namespaces: {ns!r} is a sub-namespace whose parent {parent!r} "
                    "is not registered; a sub-namespace inherits its parent's change controller, "
                    "so an orphan has no controller"
                )
            elif parent_entry["change_controller"] != controller:
                errors.append(
                    f"type-namespaces: {ns!r} change_controller {controller!r} does not match "
                    f"parent {parent!r} controller {parent_entry['change_controller']!r}"
                )
        root = ns.split(":", 1)[0]
        known = root_controllers.setdefault(root, (ns, controller))
        if known[1] != controller:
            errors.append(
                f"type-namespaces: {ns!r} under root {root!r} change_controller "
                f"{controller!r} conflicts with {known[0]!r} controller {known[1]!r}"
            )


def check_reserved_namespace_is_ours(doc: dict, errors: list[str]) -> None:
    """protectmcp is reserved to the defining document. A third-party controller on any
    protectmcp entry would mean the reservation had been given away by accident."""
    for e in doc["entries"]:
        ns = e["namespace"]
        if ns.split(":")[0] != RESERVED_ROOT:
            continue
        if ns not in RESERVED_NAMESPACES:
            errors.append(
                f"type-namespaces: {ns!r} is under the reserved {RESERVED_ROOT!r} "
                "root but is not an allowlisted defining-document entry"
            )
        elif e["change_controller"] != "Asqav":
            errors.append(
                f"type-namespaces: {ns!r} is under the reserved {RESERVED_ROOT!r} "
                f"root but its change_controller is {e['change_controller']!r}"
            )


def _previous_snapshot(errors: list[str]) -> dict | None:
    path = REGISTRY / "previous.json"
    try:
        prev = load_strict_json(path)
    except (OSError, UnicodeError, ValueError) as exc:
        errors.append(f"compat: cannot read registry/previous.json: {exc}")
        return None
    if not isinstance(prev, dict):
        errors.append("compat: registry/previous.json must be a JSON object")
        return None
    return prev


def _baseline_entries(entries: list, key: str, where: str, errors: list[str]) -> dict[str, dict]:
    """Index a snapshot; a second entry of the same name must not hide the first."""
    found: dict[str, dict] = {}
    for entry in entries:
        identity = entry.get(key) if isinstance(entry, dict) else None
        if not isinstance(identity, str):
            errors.append(f"{where}: baseline entry without {key}")
        elif identity in found:
            errors.append(f"{where}: baseline lists {key} {identity!r} twice")
        else:
            found[identity] = entry
    return found


def compare_snapshot(
    previous: dict, fields: dict, namespaces: dict, errors: list[str], label: str = "compat"
) -> None:
    """Every snapshotted field/namespace must survive with scope+controller."""
    current = {
        "extension-fields.json": fields,
        "type-namespaces.json": namespaces,
    }
    for name, key, attrs in SNAPSHOT_RULES:
        snap = previous.get(name)
        if not isinstance(snap, dict) or not isinstance(snap.get("entries"), list) or not snap["entries"]:
            errors.append(f"{label}: baseline snapshot for {name} is missing or empty")
            continue
        old = _baseline_entries(snap["entries"], key, f"{label}: {name}", errors)
        new = {e.get(key): e for e in current[name].get("entries", [])}
        for k, oe in old.items():
            ne = new.get(k)
            if ne is None:
                errors.append(f"{label}: {name}: {key} {k!r} removed or renamed")
                continue
            for attr in attrs:
                if oe.get(attr) != ne.get(attr):
                    errors.append(
                        f"{label}: {name}: {k!r}: {attr} changed "
                        f"{oe.get(attr)!r} -> {ne.get(attr)!r}"
                    )


def _entries_changed(snap: dict, doc: dict) -> bool:
    return json.dumps(snap.get("entries"), sort_keys=True) != json.dumps(
        doc.get("entries"), sort_keys=True
    )


def check_version_advance(
    previous: dict, fields: dict, namespaces: dict, errors: list[str]
) -> None:
    """Version advances whenever entries change and never moves backwards."""
    current = fields["version"]
    current_tuple = _version_tuple(current)
    if current_tuple is None:
        errors.append(f"version: {current!r} is not a numeric major.minor.patch version")
        return
    current_docs = {"extension-fields.json": fields, "type-namespaces.json": namespaces}
    previous_tuples: list[tuple[tuple[int, int, int], str]] = []
    changed = False
    for name, _key, _attrs in SNAPSHOT_RULES:
        snap = previous.get(name)
        if not isinstance(snap, dict):
            continue  # compare_snapshot reports the missing registry
        prev_tuple = _version_tuple(snap.get("version"))
        if prev_tuple is None:
            errors.append(f"compat: baseline {name} has no valid version: {snap.get('version')!r}")
            continue
        previous_tuples.append((prev_tuple, snap["version"]))
        if _entries_changed(snap, current_docs[name]):
            changed = True
    if not previous_tuples:
        return
    highest = max(previous_tuples, key=lambda item: item[0])
    if current_tuple < highest[0]:
        errors.append(
            f"version: {current} is lower than previous release {highest[1]}"
        )
    elif changed and current_tuple == highest[0]:
        errors.append(
            f"version: entries changed but version stayed at {current}"
        )


def _hidden_block_end(line: str) -> re.Pattern[str] | None:
    """What ends the code or HTML block that this line leaves open, if it does."""
    fence = FENCE.match(line)
    if fence is not None:
        mark = fence.group(1) or fence.group(2)
        return re.compile(rf"^ {{0,3}}{mark}{mark[0]}*[ \t]*$")
    for start, end in HTML_BLOCKS:
        if start.match(line):
            return None if end.search(line) else end
    return None


def _changelog_versions(text: str) -> set[str]:
    """The versions whose heading a reader of the rendered CHANGELOG sees."""
    versions: set[str] = set()
    end: re.Pattern[str] | None = None
    # Markdown ends a line at a newline only, splitlines() at more characters
    for line in text.split("\n"):
        if end is not None:
            end = None if end.search(line) else end
            continue
        heading = CHANGELOG_HEADING.match(line)
        if heading is None:
            end = _hidden_block_end(line)
        else:
            versions.add(heading.group(1))
    return versions


def check_changelog_version(fields: dict, errors: list[str]) -> None:
    """The shipped version must have its own line-anchored CHANGELOG heading."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if fields["version"] not in _changelog_versions(text):
        errors.append(f"CHANGELOG has no ## [{fields['version']}] heading")


def _report(errors: list[str]) -> int:
    for e in errors:
        print("FAIL " + e, file=sys.stderr)
    print(f"\n{len(errors)} problem(s)", file=sys.stderr)
    return 1


def main() -> int:
    errors: list[str] = []
    try:
        fields = _load("extension-fields.json")
        namespaces = _load("type-namespaces.json")
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"FAIL registry JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(fields, dict) or not isinstance(namespaces, dict):
        print("FAIL registry files must be JSON objects", file=sys.stderr)
        return 1

    check_schema(fields, "extension-fields.schema.json", errors)
    check_schema(namespaces, "type-namespaces.schema.json", errors)
    if errors:
        return _report(errors)  # the checks below read members the schema requires
    check_fields(fields, errors)
    check_namespaces(namespaces, errors)
    check_reserved_namespace_is_ours(namespaces, errors)
    previous = _previous_snapshot(errors)
    if previous is not None:
        compare_snapshot(previous, fields, namespaces, errors)
        check_version_advance(previous, fields, namespaces, errors)
    check_changelog_version(fields, errors)

    if fields["version"] != namespaces["version"]:
        errors.append(
            f"the two registries version together, but extension-fields is "
            f"{fields['version']} and type-namespaces is {namespaces['version']}"
        )

    if errors:
        return _report(errors)
    print(
        f"OK: {len(fields['entries'])} extension fields, "
        f"{len(namespaces['entries'])} type namespaces, version {fields['version']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
