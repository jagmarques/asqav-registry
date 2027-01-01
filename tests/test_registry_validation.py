"""Registry validation hardening probes for duplicate keys, baseline and version gates."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from registry_support import (
    FIELDS,
    NAMESPACES,
    REGISTRIES,
    REPO_ROOT,
    advance,
    append_changelog,
    read,
    rewrite,
    run_validator,
    set_version,
    snapshot,
)

UNCHANGED_VERSION = "entries changed but version stayed"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "validate.yml"


def _replace_text(root: Path, name: str, old: str, new: str) -> None:
    path = root / "registry" / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _refused(root: Path, *words: str) -> None:
    proc = run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    for word in words:
        assert word in proc.stderr


def _accepted(root: Path) -> None:
    proc = run_validator(root)
    assert proc.returncode == 0, proc.stderr


def _git(root: Path, *args: str) -> None:
    config = ["-c", "user.name=probe", "-c", "user.email=probe@example.invalid",
              "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), *config, *args], check=True, capture_output=True)


def _commit(root: Path) -> None:
    _git(root, "init", "-q")
    _git(root, "add", *[f"registry/{name}" for name in REGISTRIES])
    _git(root, "commit", "-q", "-m", "base")


def _check_base(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "tools/check_base_compat.py", "HEAD"],
        cwd=root, capture_output=True, text=True,
    )


@pytest.mark.parametrize(
    ("name", "old", "new", "member"),
    [
        (
            FIELDS,
            '"scope": "signed-payload"',
            '"scope": "bogus-scope", "scope": "signed-payload"',
            "scope",
        ),
        (
            NAMESPACES,
            '"change_controller": "Asqav"',
            '"change_controller": "ThirdParty", "change_controller": "Asqav"',
            "change_controller",
        ),
    ],
)
def test_duplicate_json_member_fails_naming_member(
    tree: Path, name: str, old: str, new: str, member: str
) -> None:
    _replace_text(tree, name, old, new)
    _refused(tree, f"duplicate JSON member: {member}")


def test_nonstandard_json_constant_fails(tree: Path) -> None:
    _replace_text(tree, FIELDS, "{", '{"note_extra": NaN,')
    _refused(tree, "invalid JSON constant: NaN")


def test_missing_controller_reports_the_schema_error(tree: Path) -> None:
    rewrite(tree, NAMESPACES, lambda doc: doc["entries"][0].pop("change_controller"))
    proc = run_validator(tree)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "'change_controller' is a required property" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_duplicate_member_in_previous_baseline_fails(tree: Path) -> None:
    _replace_text(
        tree,
        "previous.json",
        '"change_controller": "Asqav"',
        '"change_controller": "ThirdParty", "change_controller": "Asqav"',
    )
    _refused(tree, "duplicate JSON member: change_controller")


@pytest.mark.parametrize(
    ("name", "key"), [(FIELDS, "field_name"), (NAMESPACES, "namespace")],
    ids=["fields", "namespaces"],
)
def test_duplicate_entry_in_previous_baseline_fails(tree: Path, name: str, key: str) -> None:
    advance(tree)
    _accepted(tree)

    def conflict(doc: dict) -> None:
        entries = doc[name]["entries"]
        entries.insert(0, {**entries[0], "change_controller": "Mallory"})

    rewrite(tree, "previous.json", conflict)
    identity = read(tree, name)["entries"][0][key]
    _refused(tree, f"compat: {name}: baseline lists {key} {identity!r} twice")


def test_baseline_entry_without_a_name_fails(tree: Path) -> None:
    advance(tree)
    rewrite(tree, "previous.json", lambda doc: doc[FIELDS]["entries"].append({"scope": "x"}))
    _refused(tree, f"compat: {FIELDS}: baseline entry without field_name")


@pytest.mark.parametrize(
    "names", [(FIELDS,), (NAMESPACES,), REGISTRIES], ids=["fields", "namespaces", "both"]
)
def test_baseline_without_version_fails(tree: Path, names: tuple[str, ...]) -> None:
    snapshot(tree)
    for name in names:
        rewrite(tree, name, lambda doc: doc["entries"][0].update(deprecated=True))
        rewrite(tree, "previous.json", lambda doc: doc[name].pop("version"))
    _refused(tree, *[f"baseline {name} has no valid version: None" for name in names])


def test_missing_previous_baseline_fails_closed(tree: Path) -> None:
    (tree / "registry" / "previous.json").unlink()
    _refused(tree, "previous.json")


@pytest.mark.parametrize("baseline", ["{}", "null", "[]"])
def test_empty_or_malformed_previous_baseline_fails_closed(tree: Path, baseline: str) -> None:
    (tree / "registry" / "previous.json").write_text(baseline + "\n", encoding="utf-8")
    proc = run_validator(tree)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "previous.json" in proc.stderr or "baseline snapshot" in proc.stderr


def test_removal_of_post_initial_release_entry_fails(tree: Path) -> None:
    def drop(doc: dict) -> None:
        doc["entries"] = [e for e in doc["entries"] if e["field_name"] != "invocation_ref"]

    rewrite(tree, FIELDS, drop)
    _refused(tree, "field_name 'invocation_ref' removed or renamed")


@pytest.mark.parametrize(
    ("name", "key"), [(FIELDS, "field_name"), (NAMESPACES, "namespace")],
    ids=["fields", "namespaces"],
)
def test_base_ref_gate_rejects_removed_entry_when_baseline_is_edited(
    tree: Path, name: str, key: str
) -> None:
    _commit(tree)
    removed = read(tree, name)["entries"][-1][key]
    rewrite(tree, name, lambda doc: doc["entries"].pop())
    snapshot(tree)
    advance(tree)
    proc = _check_base(tree)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"base HEAD: {name}: {key} {removed!r} removed or renamed" in proc.stderr


def test_base_ref_gate_rejects_scope_change(tree: Path) -> None:
    _commit(tree)

    def rescope(doc: dict) -> None:
        for entry in doc["entries"]:
            if entry["field_name"] == "anchors":
                entry["scope"] = "signed-payload"

    rewrite(tree, FIELDS, rescope)
    advance(tree)
    proc = _check_base(tree)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"{FIELDS}: 'anchors': scope changed" in proc.stderr


def test_base_ref_gate_rejects_an_addition_without_version_bump(tree: Path) -> None:
    _commit(tree)
    rewrite(tree, FIELDS, lambda doc: doc["entries"].append(_new_field()))
    snapshot(tree)
    # NEGCTL: previous.json agrees with the edit, only the base commit does not
    _accepted(tree)
    proc = _check_base(tree)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert UNCHANGED_VERSION in proc.stderr
    assert "1 problem(s)" in proc.stderr
    advance(tree)
    proc = _check_base(tree)
    assert proc.returncode == 0, proc.stderr


def test_version_rollback_fails(tree: Path) -> None:
    set_version(tree, "0.0.1")
    _refused(tree, "lower than previous release")


def _new_field() -> dict:
    return {
        "field_name": "sneaky_field",
        "scope": "envelope-level",
        "description": "Probe entry",
        "reference": "https://example.invalid/spec",
        "change_controller": "Mallory",
    }


def test_new_entry_without_version_bump_fails(tree: Path) -> None:
    snapshot(tree)
    rewrite(tree, FIELDS, lambda doc: doc["entries"].append(_new_field()))
    _refused(tree, UNCHANGED_VERSION)


def test_deprecation_without_version_bump_fails(tree: Path) -> None:
    snapshot(tree)
    rewrite(tree, FIELDS, lambda doc: doc["entries"][0].update(deprecated=True))
    _refused(tree, UNCHANGED_VERSION)


def test_new_entry_with_bump_and_heading_passes(tree: Path) -> None:
    snapshot(tree)
    rewrite(tree, FIELDS, lambda doc: doc["entries"].append(_new_field()))
    advance(tree)
    _accepted(tree)


@pytest.mark.parametrize(
    "text",
    [
        "prose mentioning ## [9.9.9] inline",
        "```markdown\n## [9.9.9] - 2027-01-01\n```",
        "~~~~\n~~~\n## [9.9.9]\n~~~~",
        "```\n## [9.9.9]",
        "<!--\n## [9.9.9]\n-->",
        "<!-- note -->## [9.9.9]",
    ],
    ids=["inline", "fence", "long-fence", "open-fence", "comment", "after-comment"],
)
def test_changelog_text_that_is_no_heading_does_not_count(tree: Path, text: str) -> None:
    set_version(tree, "9.9.9")
    append_changelog(tree, text)
    _refused(tree, "CHANGELOG has no ## [9.9.9] heading")


@pytest.mark.parametrize("before", ["", "```\ncode\n```\n", "<!-- note -->\n"])
def test_changelog_real_heading_passes(tree: Path, before: str) -> None:
    set_version(tree, "9.9.9")
    append_changelog(tree, f"{before}## [9.9.9] - 2027-01-01")
    _accepted(tree)


def _namespace(name: str, controller: str) -> dict:
    return {
        "namespace": name,
        "description": "Probe",
        "reference": "https://example.invalid/spec",
        "change_controller": controller,
    }


def _register(root: Path, *entries: dict) -> None:
    rewrite(root, NAMESPACES, lambda doc: doc["entries"].extend(entries))
    advance(root)


def test_new_reserved_namespace_rejected_even_with_asqav_controller(tree: Path) -> None:
    _register(tree, _namespace("protectmcp:impersonate", "Asqav"))
    _refused(tree, "'protectmcp:impersonate' is under the reserved", "not an allowlisted")


def test_allowlisted_reserved_namespace_with_foreign_controller_rejected(tree: Path) -> None:
    def change(doc: dict) -> None:
        for entry in doc["entries"]:
            if entry["namespace"] == "protectmcp:restraint":
                entry["change_controller"] = "Mallory"

    rewrite(tree, NAMESPACES, change)
    _refused(
        tree,
        "'protectmcp:restraint' is under the reserved 'protectmcp' root "
        "but its change_controller is 'Mallory'",
    )


def test_sub_namespace_controller_mismatch_fails(tree: Path) -> None:
    _register(tree, _namespace("acme:widget", "Acme"), _namespace("acme:widget:sub", "Mallory"))
    _refused(tree, "'acme:widget:sub' change_controller 'Mallory' does not match parent")


@pytest.mark.parametrize(
    "names",
    [("acme:widget", "acme:other"), ("acme", "acme:widget"), ("acme:widget", "acme")],
    ids=["two-children", "root-first", "root-last"],
)
def test_root_controller_conflict_fails(tree: Path, names: tuple[str, str]) -> None:
    first, second = names
    registered = read(tree, NAMESPACES)["entries"]
    _register(tree, _namespace(first, "Acme"), _namespace(second, "Mallory"))
    _refused(tree, f"{second!r} under root 'acme'", f"conflicts with {first!r}")
    rewrite(tree, NAMESPACES, lambda doc: doc.update(entries=registered))
    _register(tree, _namespace(first, "Acme"), _namespace(second, "Acme"))
    _accepted(tree)


def test_matching_sub_namespace_controller_passes(tree: Path) -> None:
    _register(tree, _namespace("acme:widget", "Acme"), _namespace("acme:widget:sub", "Acme"))
    _accepted(tree)


def test_manifest_covers_previous_baseline() -> None:
    lines = (REPO_ROOT / "registry" / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    entries = {}
    for line in lines:
        digest, rel = line.split("  ", 1)
        entries[rel] = digest
    assert "registry/previous.json" in entries
    actual = hashlib.sha256(
        (REPO_ROOT / "registry" / "previous.json").read_bytes()
    ).hexdigest()
    assert entries["registry/previous.json"] == actual


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_workflow_does_not_run_pull_request_code_on_self_hosted_runner() -> None:
    workflow = _workflow()
    triggers = workflow.get("on", workflow.get(True, {}))
    assert "pull_request" in triggers
    for job in workflow["jobs"].values():
        runs_on = job.get("runs-on")
        assert runs_on == "ubuntu-latest", runs_on


def _base_gate(workflow: dict) -> list:
    """What decides the base comparison: the checkout depth, when it runs, what it runs."""
    steps = workflow["jobs"]["validate"]["steps"]
    checkout = [s.get("with") for s in steps if s.get("uses", "").startswith("actions/checkout@")]
    gate = [s for s in steps if "check_base_compat.py" in s.get("run", "")]
    return [checkout, [(s.get("if"), s["run"], s.get("continue-on-error")) for s in gate]]


def test_workflow_checks_against_base_branch_on_pull_request() -> None:
    wanted = [
        [{"fetch-depth": 2}],
        [("github.event_name == 'pull_request'",
          'python3 tools/check_base_compat.py "HEAD^1"', None)],
    ]
    assert _base_gate(_workflow()) == wanted
    text = WORKFLOW.read_text(encoding="utf-8")
    for old, new in [
        ("== 'pull_request'", "!= 'pull_request'"),
        ('"HEAD^1"', '"HEAD"'),
        ('"HEAD^1"', '"origin/main"'),
        ("fetch-depth: 2", "fetch-depth: 1"),
    ]:
        # NEGCTL: one word apart, and the gate compares nothing or a moving branch
        assert text.count(old) == 1, old
        assert _base_gate(yaml.safe_load(text.replace(old, new))) != wanted, new
