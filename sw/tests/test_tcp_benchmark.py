"""Real TCP checks for the memory-only diagnostic source and receiver."""
import contextlib
import importlib.util
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("gcc"), "Linux gcc required")
class TcpBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[2]
        cls.temp = tempfile.TemporaryDirectory(prefix="sdr-tcp-only-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.executable = Path(cls.temp.name) / "tcp-source"
        subprocess.run(["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                        str(cls.root / "sw/tools/tcp_source.c"), "-o", str(cls.executable)],
                       check=True, timeout=30)
        spec = importlib.util.spec_from_file_location("tcp_benchmark", cls.root / "sw/host/tcp_benchmark.py")
        cls.receiver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.receiver)

    @contextlib.contextmanager
    def source(self):
        process = subprocess.Popen([str(self.executable), "-p", "0"], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        try:
            ready = process.stdout.readline().strip()
            self.assertTrue(ready.startswith("TCP source listening on port "), ready)
            yield int(ready.rsplit(" ", 1)[1])
            _, error = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0, error)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
            process.stdout.close()
            process.stderr.close()

    def test_precomputed_pattern_is_continuous(self):
        with self.source() as port:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as connection:
                received = bytearray()
                while len(received) < 65539:
                    received.extend(connection.recv(65539 - len(received)))
            self.assertEqual(received, bytes((i * 37 + 11) & 255 for i in range(65539)))

    def test_receiver_reports_completed_memory_transfer(self):
        with self.source() as port:
            report = self.receiver.measure("127.0.0.1", port, 0.2)
        self.assertTrue(report["complete"])
        self.assertIsNone(report["error"])
        self.assertGreater(report["received_bytes"], 0)
        self.assertGreaterEqual(report["receive_seconds"], 0.2)
        self.assertAlmostEqual(report["Mbps"], report["MBps"] * 8)
        self.assertIn("no ADC/IIO/IQ", report["evidence"])

    def test_connection_failure_cannot_report_complete(self):
        with mock.patch.object(self.receiver.socket, "create_connection", side_effect=OSError("unavailable")):
            report = self.receiver.measure("127.0.0.1", 5001, 0.2)
        self.assertFalse(report["complete"])
        self.assertEqual(report["received_bytes"], 0)
        self.assertEqual(report["MBps"], 0)
        self.assertEqual(report["error"], "unavailable")
