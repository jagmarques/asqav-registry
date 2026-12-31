"""Tests for tools/check_workflow_pins.py using real YAML workflows and negative controls."""

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_workflow_pins as cwp  # noqa: E402

GOOD_SHA = "11d5960a326750d5838078e36cf38b85af677262"


class WorkflowPinsTest(unittest.TestCase):
    def _run_yaml(self, text: str) -> list[str]:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "wf.yml"
            p.write_text(text, encoding="utf-8")
            return cwp.check_workflow_file(p)

    def test_repo_workflows_pass(self):
        self.assertEqual(cwp.main([]), 0)

    def test_rejects_tag_ref_and_short_sha(self):
        for ref in ("actions/checkout@v4", f"actions/checkout@{GOOD_SHA[:12]}"):
            with self.subTest(ref=ref):
                errs = self._run_yaml(
                    f"permissions:\n  contents: read\njobs:\n  a:\n    steps:\n      - uses: {ref}\n"
                )
                self.assertTrue(any(ref in e for e in errs), errs)

    def test_rejects_flow_mapping_quoted_key_and_job_uses(self):
        cases = [
            f"permissions:\n  contents: read\njobs:\n  a:\n    steps:\n      - {{uses: actions/x@v4}}\n",
            f"permissions:\n  contents: read\njobs:\n  a:\n    steps:\n      - \"uses\": actions/x@v4\n",
            f"permissions:\n  contents: read\njobs:\n  a:\n    uses: org/repo/.github/workflows/r.yml@main\n",
        ]
        for text in cases:
            with self.subTest(text=text):
                errs = self._run_yaml(text)
                self.assertTrue(any("unpinned action ref" in e for e in errs), errs)

    def test_rejects_missing_extra_and_job_write_permissions(self):
        cases = [
            f"jobs:\n  a:\n    steps:\n      - uses: actions/checkout@{GOOD_SHA}\n",
            f"permissions: write-all\njobs:\n  a:\n    steps:\n      - uses: actions/checkout@{GOOD_SHA}\n",
            f"permissions:\n  contents: read\n  id-token: write\njobs:\n  a:\n    steps:\n      - uses: actions/checkout@{GOOD_SHA}\n",
            f"permissions:\n  contents: read\njobs:\n  a:\n    permissions: write-all\n    steps:\n      - uses: actions/checkout@{GOOD_SHA}\n",
            f"permissions:\n  contents: read\njobs:\n  a:\n    permissions:\n      packages: write\n    steps:\n      - uses: actions/checkout@{GOOD_SHA}\n",
        ]
        for text in cases:
            with self.subTest(text=text):
                errs = self._run_yaml(text)
                self.assertTrue(any("permissions" in e for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
