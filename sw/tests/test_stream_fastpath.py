"""Numerical and partial-write regression checks for the streaming fast path."""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("gcc"), "Linux gcc required")
class StreamFastPathTests(unittest.TestCase):
    def test_conversion_and_partial_send(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory(prefix="sdr-fastpath-") as temp:
            executable = pathlib.Path(temp) / "selftest"
            subprocess.run([
                "gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                str(root / "sw/tests/native/test_stream_fastpath.c"),
                str(root / "vivado_project/sdr/vitis/my_sdr/src/iio_rx.c"),
                "-o", str(executable)], check=True, timeout=30)
            result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("PASS: scalar conversion", result.stdout)
