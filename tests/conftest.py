"""Shared fixtures of the registry gate tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from registry_support import later_release, scratch_tree


@pytest.fixture(params=["as-released", "releases-later"])
def tree(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    """The later tree keeps the next release from breaking a probe."""
    root = scratch_tree(tmp_path)
    if request.param == "releases-later":
        later_release(root)
    return root
