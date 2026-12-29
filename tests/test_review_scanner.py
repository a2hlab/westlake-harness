"""Exercise both the installed command line and production-only source discovery."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from westlake_gap import deploy

ROOT = Path(__file__).resolve().parents[1]


class ScannerTests(unittest.TestCase):
    def test_v2_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertFalse(deploy.check(root, [], [])["summary"]["loads"])
            for directory in ["app-bridge/window", "oh-kit/pristine", "test"]:
                folder = root / "src/framework" / directory
                folder.mkdir(parents=True)
                (folder / "load.cpp").write_text(
                    '// dlopen("libold.so")\n/* dlopen("libdead.so")\n */\ndlopen("libfixture.so", RTLD_NOW);'
                )
            loads = deploy.expected_loads(root)
            self.assertEqual([row["site"] for row in loads], ["src/framework/app-bridge/window/load.cpp:4"])

    def test_installed_wheel_cli(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)
            src = dest / "source"
            shutil.copytree(ROOT / "harness", src / "harness")
            shutil.copy(ROOT / "pyproject.toml", src)
            env = dict(os.environ, PYTHONPATH=str(dest / "installed"), PIP_DISABLE_PIP_VERSION_CHECK="1")
            subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-build-isolation",
                            "--no-cache-dir", "--no-deps", "--target", env["PYTHONPATH"], str(src)],
                           cwd=dest, env=env, check=True, capture_output=True)
            command = dest / "installed/bin/westlake-apk-gap"
            result = subprocess.run([command, "--help"], cwd=dest, env=env, check=True, capture_output=True)
            self.assertIn(b"deploy-check", result.stdout)
