"""Registry validation hardening probes for duplicate keys, baseline and version gates."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


def _scratch_tree(tmp_path: Path) -> Path:
    root = tmp_path / "registry-copy"
    shutil.copytree(
        REPO_ROOT,
        root,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"),
    )
    return root


def _run_validator(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "validate.py", *args], cwd=root, capture_output=True, text=True
    )


def _rewrite(root: Path, name: str, mutate) -> None:
    path = root / "registry" / name
    doc = json.loads(path.read_text(encoding="utf-8"))
    mutate(doc)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def _replace_text(root: Path, name: str, old: str, new: str) -> None:
    path = root / "registry" / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _set_version(root: Path, version: str) -> None:
    _rewrite(root, "extension-fields.json", lambda doc: doc.update(version=version))
    _rewrite(root, "type-namespaces.json", lambda doc: doc.update(version=version))


def _add_heading(root: Path, version: str, prefix: str = "##") -> None:
    with (root / "CHANGELOG.md").open("a", encoding="utf-8") as handle:
        handle.write(f"\n{prefix} [{version}] - 2027-01-01\n")


def _load_tool(root: Path):
    path = root / "tools" / "check_base_compat.py"
    assert path.is_file(), "tools/check_base_compat.py is missing"
    spec = importlib.util.spec_from_file_location("check_base_compat_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("name", "old", "new", "member"),
    [
        (
            "extension-fields.json",
            '"scope": "signed-payload"',
            '"scope": "bogus-scope", "scope": "signed-payload"',
            "scope",
        ),
        (
            "type-namespaces.json",
            '"change_controller": "Asqav"',
            '"change_controller": "ThirdParty", "change_controller": "Asqav"',
            "change_controller",
        ),
    ],
)
def test_duplicate_json_member_fails_naming_member(
    tmp_path: Path, name: str, old: str, new: str, member: str
) -> None:
    root = _scratch_tree(tmp_path)
    _replace_text(root, name, old, new)
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"duplicate JSON member: {member}" in proc.stderr


def test_nonstandard_json_constant_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _replace_text(
        root,
        "extension-fields.json",
        '"updated": "2026-10-24",',
        '"updated": "2026-10-24",\n  "note_extra": NaN,',
    )
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "invalid JSON constant: NaN" in proc.stderr


def test_duplicate_member_in_previous_baseline_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _replace_text(
        root,
        "previous.json",
        '"change_controller": "Asqav"',
        '"change_controller": "ThirdParty", "change_controller": "Asqav"',
    )
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "duplicate JSON member: change_controller" in proc.stderr


def test_missing_previous_baseline_fails_closed(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    (root / "registry" / "previous.json").unlink()
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "previous.json" in proc.stderr


@pytest.mark.parametrize("baseline", ["{}", "null", "[]"])
def test_empty_or_malformed_previous_baseline_fails_closed(
    tmp_path: Path, baseline: str
) -> None:
    root = _scratch_tree(tmp_path)
    (root / "registry" / "previous.json").write_text(baseline + "\n", encoding="utf-8")
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "previous.json" in proc.stderr or "baseline snapshot" in proc.stderr


def test_removal_of_post_initial_release_entry_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)

    def drop(doc: dict) -> None:
        doc["entries"] = [e for e in doc["entries"] if e["field_name"] != "invocation_ref"]

    _rewrite(root, "extension-fields.json", drop)
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "invocation_ref" in proc.stderr


def test_base_ref_gate_rejects_removed_entry_when_baseline_is_edited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _scratch_tree(tmp_path)
    base_fields = json.loads(
        (root / "registry" / "extension-fields.json").read_text(encoding="utf-8")
    )
    base_namespaces = json.loads(
        (root / "registry" / "type-namespaces.json").read_text(encoding="utf-8")
    )

    def drop(doc: dict) -> None:
        doc["entries"] = [
            e for e in doc["entries"] if e["field_name"] != "authorized_under_mandate"
        ]

    _rewrite(root, "extension-fields.json", drop)
    _rewrite(root, "previous.json", lambda doc: drop(doc["extension-fields.json"]))

    module = _load_tool(root)
    texts = {
        "registry/extension-fields.json": json.dumps(base_fields),
        "registry/type-namespaces.json": json.dumps(base_namespaces),
    }
    monkeypatch.setattr(module, "_git_show", lambda ref, path: texts[path])
    errors = module.check_ref("origin/main")
    assert any("authorized_under_mandate" in err for err in errors), errors


def test_base_ref_gate_rejects_scope_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _scratch_tree(tmp_path)
    base_fields = json.loads(
        (root / "registry" / "extension-fields.json").read_text(encoding="utf-8")
    )
    base_namespaces = json.loads(
        (root / "registry" / "type-namespaces.json").read_text(encoding="utf-8")
    )

    def rescope(doc: dict) -> None:
        for entry in doc["entries"]:
            if entry["field_name"] == "anchors":
                entry["scope"] = "signed-payload"

    _rewrite(root, "extension-fields.json", rescope)
    module = _load_tool(root)
    texts = {
        "registry/extension-fields.json": json.dumps(base_fields),
        "registry/type-namespaces.json": json.dumps(base_namespaces),
    }
    monkeypatch.setattr(module, "_git_show", lambda ref, path: texts[path])
    errors = module.check_ref("origin/main")
    assert any("anchors" in err and "scope changed" in err for err in errors), errors


def test_version_rollback_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _set_version(root, "1.1.0")
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "lower than previous release" in proc.stderr


def _new_field() -> dict:
    return {
        "field_name": "sneaky_field",
        "scope": "envelope-level",
        "description": "Probe entry",
        "reference": "https://example.invalid/spec",
        "change_controller": "Mallory",
    }


def test_new_entry_without_version_bump_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _rewrite(root, "extension-fields.json", lambda doc: doc["entries"].append(_new_field()))
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "entries changed but version stayed" in proc.stderr


def test_deprecation_without_version_bump_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _rewrite(
        root, "extension-fields.json", lambda doc: doc["entries"][0].update(deprecated=True)
    )
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "entries changed but version stayed" in proc.stderr


def test_new_entry_with_bump_and_heading_passes(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _rewrite(root, "extension-fields.json", lambda doc: doc["entries"].append(_new_field()))
    _set_version(root, "1.4.0")
    _add_heading(root, "1.4.0")
    proc = _run_validator(root)
    assert proc.returncode == 0, proc.stderr


def test_changelog_inline_prose_does_not_satisfy_heading(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _set_version(root, "9.9.9")
    with (root / "CHANGELOG.md").open("a", encoding="utf-8") as handle:
        handle.write("\nprose mentioning ## [9.9.9] inline\n")
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "CHANGELOG has no ## [9.9.9] heading" in proc.stderr


def test_changelog_real_heading_passes(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    _set_version(root, "9.9.9")
    _add_heading(root, "9.9.9")
    proc = _run_validator(root)
    assert proc.returncode == 0, proc.stderr


def test_new_reserved_namespace_rejected_even_with_asqav_controller(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    entry = {
        "namespace": "protectmcp:impersonate",
        "description": "Probe",
        "reference": "https://example.invalid/spec",
        "change_controller": "Asqav",
    }
    _rewrite(root, "type-namespaces.json", lambda doc: doc["entries"].append(entry))
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "protectmcp:impersonate" in proc.stderr
    assert "not an allowlisted" in proc.stderr


def test_allowlisted_reserved_namespace_with_foreign_controller_rejected(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)

    def change(doc: dict) -> None:
        for entry in doc["entries"]:
            if entry["namespace"] == "protectmcp:restraint":
                entry["change_controller"] = "Mallory"

    _rewrite(root, "type-namespaces.json", change)
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "protectmcp:restraint" in proc.stderr
    assert "Mallory" in proc.stderr


def test_sub_namespace_controller_mismatch_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    entries = [
        {
            "namespace": "acme:widget",
            "description": "Parent",
            "reference": "https://example.invalid/parent",
            "change_controller": "Acme",
        },
        {
            "namespace": "acme:widget:sub",
            "description": "Child",
            "reference": "https://example.invalid/child",
            "change_controller": "Mallory",
        },
    ]
    _rewrite(root, "type-namespaces.json", lambda doc: doc["entries"].extend(entries))
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "acme:widget:sub" in proc.stderr
    assert "does not match parent" in proc.stderr


def test_one_colon_root_controller_conflict_fails(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    entries = [
        {
            "namespace": "acme:widget",
            "description": "One",
            "reference": "https://example.invalid/one",
            "change_controller": "Acme",
        },
        {
            "namespace": "acme:other",
            "description": "Two",
            "reference": "https://example.invalid/two",
            "change_controller": "Mallory",
        },
    ]
    _rewrite(root, "type-namespaces.json", lambda doc: doc["entries"].extend(entries))
    proc = _run_validator(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "acme:other" in proc.stderr
    assert "conflicts with" in proc.stderr


def test_matching_sub_namespace_controller_passes(tmp_path: Path) -> None:
    root = _scratch_tree(tmp_path)
    entries = [
        {
            "namespace": "acme:widget",
            "description": "Parent",
            "reference": "https://example.invalid/parent",
            "change_controller": "Acme",
        },
        {
            "namespace": "acme:widget:sub",
            "description": "Child",
            "reference": "https://example.invalid/child",
            "change_controller": "Acme",
        },
    ]
    _rewrite(root, "type-namespaces.json", lambda doc: doc["entries"].extend(entries))
    _set_version(root, "1.4.0")
    _add_heading(root, "1.4.0")
    proc = _run_validator(root)
    assert proc.returncode == 0, proc.stderr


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


def test_workflow_does_not_run_pull_request_code_on_self_hosted_runner() -> None:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "validate.yml").read_text(encoding="utf-8")
    )
    triggers = workflow.get("on", workflow.get(True, {}))
    assert "pull_request" in triggers
    for job in workflow["jobs"].values():
        runs_on = job.get("runs-on")
        assert runs_on == "ubuntu-latest", runs_on


def test_workflow_checks_against_base_branch_on_pull_request() -> None:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "validate.yml").read_text(encoding="utf-8")
    )
    steps = [
        step
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
        if isinstance(step, dict)
    ]
    base_steps = [
        step for step in steps if "check_base_compat.py" in (step.get("run") or "")
    ]
    assert base_steps, "workflow must compare registry against the base branch"
    assert any("pull_request" in str(step.get("if", "")) for step in base_steps)
    assert any("git fetch" in str(step.get("run", "")) for step in base_steps)
