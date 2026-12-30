"""CI workflow must pin third-party actions and keep read-only permissions."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/validate.yml"
PINNED_REF = re.compile(r"[^@\s]+@[0-9a-f]{40}")
USES_LINE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")


class WorkflowPins(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_top_level_permissions_are_read_only(self):
        self.assertRegex(self.text, r"(?m)^permissions:\n  contents: read$")

    def test_every_action_uses_full_commit_sha(self):
        refs = [match.group(1) for line in self.text.splitlines()
                if (match := USES_LINE.match(line))]
        self.assertGreater(len(refs), 0)
        for ref in refs:
            with self.subTest(ref=ref):
                self.assertIsNotNone(PINNED_REF.fullmatch(ref), f"unpinned action ref: {ref}")

    def test_rejects_tag_ref_control(self):
        self.assertIsNone(PINNED_REF.fullmatch("actions/checkout@v4"))


if __name__ == "__main__":
    unittest.main()
