"""Registry validation hardening probes for duplicate keys, baseline and version gates."""

from __future__ import annotations

import hashlib
import importlib
import subprocess
import sys
from pathlib import Path

import pytest
import registry_support
import validate
import yaml
from registry_support import (
    ENTRY_KEYS,
    FIELDS,
    NAMESPACES,
    REGISTRIES,
    REPO_ROOT,
    advance,
    append_changelog,
    ensure_active,
    next_version,
    read,
    retire_active,
    rewrite,
    run_validator,
    set_version,
    snapshot,
    write,
)

UNCHANGED_VERSION = "entries changed but version stayed"
PER_REGISTRY = pytest.mark.parametrize(
    ("name", "key"), ENTRY_KEYS, ids=[key for _name, key in ENTRY_KEYS]
)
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


@PER_REGISTRY
def test_duplicate_entry_in_previous_baseline_fails(tree: Path, name: str, key: str) -> None:
    advance(tree)
    _accepted(tree)

    def conflict(doc: dict) -> None:
        entries = doc[name]["entries"]
        entries.insert(0, {**entries[0], "change_controller": "Mallory"})

    identity = read(tree, "previous.json")[name]["entries"][0][key]
    rewrite(tree, "previous.json", conflict)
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
        rewrite(tree, "previous.json", lambda doc: doc[name].pop("version"))
    _refused(tree, *[f"baseline {name} has no valid version: None" for name in names])


def test_scratch_snapshot_holds_every_registry_of_the_rules(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synthetic_name = "synthetic-registry.json"
    write(tree, synthetic_name, {"version": "1.0.0", "entries": [{"id": "alpha", "owner": "Test"}]})
    monkeypatch.setattr(
        validate,
        "SNAPSHOT_RULES",
        (*validate.SNAPSHOT_RULES, (synthetic_name, "id", ("owner",))),
    )
    try:
        importlib.reload(registry_support)
        registry_support.snapshot(tree)
        assert sorted(read(tree, "previous.json")) == sorted(
            rule[0] for rule in validate.SNAPSHOT_RULES
        )
        assert synthetic_name in read(tree, "previous.json")
    finally:
        monkeypatch.undo()
        importlib.reload(registry_support)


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


@PER_REGISTRY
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
    ensure_active(tree, FIELDS)
    snapshot(tree)
    retire_active(tree, FIELDS)
    _refused(tree, UNCHANGED_VERSION)


def test_all_deprecated_registry_setup_remains_testable(tree: Path) -> None:
    for name in REGISTRIES:
        rewrite(
            tree,
            name,
            lambda doc: [e.update(deprecated=True) for e in doc["entries"]],
        )
    # Missing-version probe needs no active entry at all
    snapshot(tree)
    rewrite(tree, "previous.json", lambda doc: doc[FIELDS].pop("version"))
    _refused(tree, f"baseline {FIELDS} has no valid version: None")

    # Deprecation probe establishes an active fixture entry before snapshotting
    ensure_active(tree, FIELDS)
    snapshot(tree)
    retire_active(tree, FIELDS)
    _refused(tree, UNCHANGED_VERSION)


def test_new_entry_with_bump_and_heading_passes(tree: Path) -> None:
    snapshot(tree)
    rewrite(tree, FIELDS, lambda doc: doc["entries"].append(_new_field()))
    advance(tree)
    _accepted(tree)


HIDDEN_HEADINGS = {
    "inline": "prose mentioning ## [{version}] inline",
    "fence": "~~~markdown\n## [{version}] - 2027-01-01\n~~~",
    "backtick-fence": "```markdown\n## [{version}] - 2027-01-01\n```",
    "long-fence": "~~~~\n~~~\n## [{version}]\n~~~~",
    "open-fence": "```\n## [{version}]",
    "comment": "<!--\n## [{version}]\n-->",
    "after-comment": "<!-- note -->## [{version}]",
    "split-by-comment": "##<!-- note -->[{version}]",
    "raw-text": "<pre>\n\n## [{version}]\n</pre>",
    "instruction": "<?note\n\n## [{version}]\n?>",
    "cdata": "<![CDATA[\n\n## [{version}]\n]]>",
    "declaration": "<!NOTE\n\n## [{version}]\n>",
    "tag": "<div>\n## [{version}]\n</div>",
    "tag-nbsp": "<div>\n\u00a0\n## [{version}]\n</div>",
    "fenced-after-inline-html": "<span>note</span>\n```\n\n## [{version}]\n```",
    "fenced-after-list-fence": "- ```\n  code\n  ```\n\n```\n## [{version}]\n```",
    "line-separator": "note\u2028## [{version}]",
}
TEXT_BEFORE_A_HEADING = {
    "nothing": "",
    "fence": "```\ncode\n```\n",
    "list-fence": "- ```\n  code\n  ```\n\n",
    "comment": "<!-- note -->\n",
    "comment-in-code": "Write `<!--` to open a comment.\n",
    "code-span": "```code``` in a line\n",
    "tag": "<details>\n\n",
    "tag-blank-line": "<div>\n\n",
    "inline-html": "<span>note</span>\n",
    "autolink": "<https://example.invalid>\n",
}


@pytest.mark.parametrize("text", HIDDEN_HEADINGS.values(), ids=HIDDEN_HEADINGS.keys())
def test_changelog_text_that_is_no_heading_does_not_count(tree: Path, text: str) -> None:
    version = next_version(tree)
    set_version(tree, version)
    append_changelog(tree, text.format(version=version))
    proc = run_validator(tree)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"CHANGELOG has no ## [{version}] heading" in proc.stderr


@pytest.mark.parametrize(
    "before", TEXT_BEFORE_A_HEADING.values(), ids=TEXT_BEFORE_A_HEADING.keys()
)
def test_changelog_real_heading_passes(tree: Path, before: str) -> None:
    snapshot(tree)
    version = next_version(tree)
    set_version(tree, version)
    _refused(tree, f"CHANGELOG has no ## [{version}] heading")
    append_changelog(tree, f"{before}## [{version}] - 2027-01-01")
    proc = run_validator(tree)
    assert proc.returncode == 0, proc.stderr


def test_changelog_heading_with_trailing_inline_comment_passes(tree: Path) -> None:
    snapshot(tree)
    version = next_version(tree)
    set_version(tree, version)
    append_changelog(tree, f"## [{version}] <!-- note -->")
    _accepted(tree)


def test_next_version_skips_prepared_next_minor_heading(tree: Path) -> None:
    snapshot(tree)
    prepared = next_version(tree)
    append_changelog(tree, f"## [{prepared}] - 2027-01-01")
    fresh = next_version(tree)
    assert fresh != prepared
    set_version(tree, fresh)
    # Hidden-heading probe still refuses the fresh version
    append_changelog(tree, f"<div>\n## [{fresh}]\n</div>")
    _refused(tree, f"CHANGELOG has no ## [{fresh}] heading")
    # Real-heading probe still passes once a real heading is added
    append_changelog(tree, f"\n## [{fresh}] - 2027-01-02")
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


def _triggers(workflow: dict) -> dict:
    # YAML 1.1 reads the bare key on as true
    return workflow.get("on", workflow.get(True))


def test_workflow_does_not_run_pull_request_code_on_self_hosted_runner() -> None:
    workflow = _workflow()
    assert "pull_request" in _triggers(workflow)
    for job in workflow["jobs"].values():
        runs_on = job.get("runs-on")
        assert runs_on == "ubuntu-latest", runs_on


def _base_gate(workflow: dict) -> dict:
    """All that decides whether and how the base comparison runs."""
    job = workflow["jobs"]["validate"]
    steps = job["steps"]
    return {
        "triggers": _triggers(workflow),
        "defaults": workflow.get("defaults"),
        "job": {key: value for key, value in job.items() if key != "steps"},
        "checkout": [
            s.get("with") for s in steps if s.get("uses", "").startswith("actions/checkout@")
        ],
        "gate": [
            {key: value for key, value in s.items() if key != "name"}
            for s in steps if "check_base_compat.py" in s.get("run", "")
        ],
    }


def test_workflow_checks_against_base_branch_on_pull_request() -> None:
    main_only = {"branches": ["main"]}
    wanted = {
        "triggers": {"push": main_only, "pull_request": main_only},
        "defaults": None,
        "job": {"runs-on": "ubuntu-latest"},
        "checkout": [{"fetch-depth": 2}],
        "gate": [{
            "if": "github.event_name == 'pull_request'",
            "run": 'python3 tools/check_base_compat.py "HEAD^1"',
        }],
    }
    assert _base_gate(_workflow()) == wanted
    text = WORKFLOW.read_text(encoding="utf-8")
    runner = "    runs-on: ubuntu-latest\n"
    for old, new in [
        ("== 'pull_request'", "!= 'pull_request'"),
        ('"HEAD^1"', '"HEAD"'),
        ('"HEAD^1"', '"origin/main"'),
        ("fetch-depth: 2", "fetch-depth: 1"),
        ("  pull_request:\n", "  pull_request:\n    paths: [docs/**]\n"),
        (runner, f"{runner}    if: github.event_name != 'pull_request'\n"),
        (runner, f"{runner}    continue-on-error: true\n"),
        ("permissions:\n", "defaults:\n  run:\n    shell: echo {0}\n\npermissions:\n"),
    ]:
        # NEGCTL: one word or line apart, and the gate is off or compares nothing
        assert text.count(old) == 1, old
        assert _base_gate(yaml.safe_load(text.replace(old, new))) != wanted, new
