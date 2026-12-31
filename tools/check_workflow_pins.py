#!/usr/bin/env python3
"""Validate that GitHub Actions workflows pin every ref to a full SHA and stay read-only."""

from pathlib import Path
import re
import sys
import yaml

PINNED_REF = re.compile(r"[^@\s]+@[0-9a-f]{40}")
ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"


def _collect_uses(doc: dict) -> list[str]:
    refs: list[str] = []
    jobs = doc.get("jobs")
    if not isinstance(jobs, dict):
        return refs
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        job_uses = job.get("uses")
        if isinstance(job_uses, str):
            refs.append(job_uses)
        steps = job.get("steps")
        if isinstance(steps, list):
            for step in steps:
                if isinstance(step, dict) and isinstance(step.get("uses"), str):
                    refs.append(step["uses"])
    return refs


def check_workflow_data(doc: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["workflow must be a YAML mapping"]
    perms = doc.get("permissions")
    if perms != {"contents": "read"}:
        errors.append(f"top-level permissions must be {{'contents': 'read'}}, got {perms!r}")
    jobs = doc.get("jobs")
    if isinstance(jobs, dict):
        for jname, job in jobs.items():
            if not isinstance(job, dict) or "permissions" not in job:
                continue
            jperms = job["permissions"]
            if jperms == "write-all":
                errors.append(f"job {jname} grants permissions: write-all")
            elif isinstance(jperms, dict):
                bad = {k: v for k, v in jperms.items() if v != "read" and v != "none"}
                if bad:
                    errors.append(f"job {jname} grants non-read permissions: {bad!r}")
            elif jperms not in ("read-all", {}):
                errors.append(f"job {jname} has disallowed permissions: {jperms!r}")
    for ref in _collect_uses(doc):
        if not PINNED_REF.fullmatch(ref):
            errors.append(f"unpinned action ref: {ref}")
    return errors


def check_workflow_file(path: Path) -> list[str]:
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"{path.name}: failed to parse YAML: {exc}"]
    return [f"{path.name}: {err}" for err in check_workflow_data(doc)]


def main(argv: list[str] | None = None) -> int:
    paths = [Path(p) for p in argv] if argv else sorted(
        list(WORKFLOWS_DIR.glob("*.yml")) + list(WORKFLOWS_DIR.glob("*.yaml"))
    )
    if not paths:
        print("no workflow files found", file=sys.stderr)
        return 1
    errors: list[str] = []
    for p in paths:
        errors.extend(check_workflow_file(p))
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
