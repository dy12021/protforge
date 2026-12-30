"""No-model, local-only contracts for the two optional annotation skills."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
REVIEW = ROOT / "skills/protforge-antibody-reference/local/run.py"
IMAGE = ROOT / "skills/protforge-microscopy/local/run.py"


class AnnotationTests(unittest.TestCase):
    def cli(self, path, *args, env):
        return subprocess.run([sys.executable, "-I", "-X", "utf8", str(path), *args],
                              env=env, text=True, encoding="utf8", capture_output=True,
                              timeout=20)

    def test_reference_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PROTFORGE_REFERENCE_ROOT=tmp)
            result = self.cli(REVIEW, "--list", env=env)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout.splitlines()[0]), [])
            source = Path(tmp) / "paper.txt"
            source.write_text("A synthetic text fragment.", encoding="utf8")
            result = self.cli(REVIEW, "--model", "abag", "--input", str(source), env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PROTFORGE_STATUS: FAIL", result.stdout)

    def test_microscopy_missing_manifest_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PROTFORGE_IMAGE_ROOT=tmp)
            result = self.cli(IMAGE, "--list", env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PROTFORGE_STATUS: FAIL", result.stdout)
            (Path(tmp) / "available.json").write_text("{}", encoding="utf8")
            result = self.cli(IMAGE, "--list", env=env)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout.splitlines()[0]), [])

    def test_nonempty_output_refused_before_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(os.environ, PROTFORGE_IMAGE_ROOT=tmp)
            (root / "available.json").write_text('{"stardist-he":true}', encoding="utf8")
            out = root / "output"
            out.mkdir()
            marker = out / "keep.txt"
            marker.write_text("keep")
            result = self.cli(IMAGE, "--model", "stardist-he", "--input", "fake.png",
                              "--output", str(out), env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(marker.read_text(), "keep")

if __name__ == "__main__":
    unittest.main()
