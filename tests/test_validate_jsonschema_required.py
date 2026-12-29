import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestValidateJsonschemaRequired(unittest.TestCase):
    def test_NEGCTL_missing_jsonschema_fails_once(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "jsonschema.py").write_text("raise ImportError('blocked')\n")
            env = dict(os.environ)
            env["PYTHONPATH"] = td + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, "validate.py"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertEqual(proc.stderr.count("jsonschema is required"), 1)
            self.assertIn("python3 -m pip install jsonschema", proc.stderr)
            self.assertNotIn("NOTE:", proc.stderr)


if __name__ == "__main__":
    unittest.main()
