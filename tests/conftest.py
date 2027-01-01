"""Shared fixtures of the registry gate tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from registry_support import REGISTRIES, advance, rewrite, scratch_tree


@pytest.fixture(params=["as-released", "one-release-later"])
def tree(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    """The later tree keeps the next release from breaking a probe."""
    root = scratch_tree(tmp_path)
    if request.param == "one-release-later":
        advance(root)
        for name in REGISTRIES:
            rewrite(root, name, lambda doc: doc.update(updated="2027-02-01"))
    return root
