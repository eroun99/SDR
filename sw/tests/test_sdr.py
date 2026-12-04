"""Linux/WSL에서 실행: python3 -m unittest discover -s sw/tests -v

실제 TCP 서버와 ICD 바이트를 주고받는다. --fake는 스트림 시험용이며,
CONFIG의 sysfs 쓰기/읽기는 별도 임시 디렉터리로도 시험한다.
실제 IIO 드라이버와 RF 하드웨어의 동작을 검증하는 시험은 아니다.
"""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
# ICD에 정의된 wire format. 서버의 C 구조체를 참조하지 않는다.
HEADER = struct.Struct("<IBBHII")
CONFIG = struct.Struct("<QIIBBhI")
ACK = struct.Struct("<B3xi")
DATA = struct.Struct("<QHHI")
MAGIC = 0x50524453


class Wire:
    def __init__(self, sock):
        self.sock = sock
        self.tx = self.rx = 0

    def send(self, command, payload=b"", fragmented=False):
        packet = HEADER.pack(MAGIC, 1, command, 0, self.tx, len(payload)) + payload
        self.tx += 1
        if fragmented:
            for byte in packet:
                self.sock.sendall(bytes([byte]))
        else:
            self.sock.sendall(packet)

    def exact(self, size):
        result = bytearray()
        while len(result) < size:
            chunk = self.sock.recv(size - len(result))
            if not chunk:
                raise EOFError("server disconnected")
            result.extend(chunk)
        return bytes(result)

    def receive(self):
        magic, version, kind, reserved, seq, size = HEADER.unpack(self.exact(16))
        assert (magic, version, reserved, seq) == (MAGIC, 1, 0, self.rx)
        self.rx += 1
        assert size < 1024 * 1024
        return kind, self.exact(size)

    def ack(self, command, status=0):
        kind, payload = self.receive()
        assert kind == 0x20 and len(payload) == 8 and payload[1:4] == bytes(3)
        assert ACK.unpack(payload) == (command, status), ACK.unpack(payload)


@unittest.skipUnless(shutil.which("gcc") and sys.platform.startswith("linux"),
                     "Linux/WSL gcc is required")
class ServerICDTests(unittest.TestCase):
    sources = [ROOT / "sw/board/sdr_server.c"]

    def assert_profile_configuration(self, profile, fs, bw, mask, extra=(), iq_mb=80):
        with self.server(real=True) as (wire, port, _):
            wire.sock.close()
            result = subprocess.run(
                [sys.executable, str(ROOT / "sw/host/sdr_client.py"), "--host", "127.0.0.1",
                 "--port", str(port), "--profile", profile, "--config-only", *extra],
                capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.phy / "in_voltage_sampling_frequency").read_text(), str(fs))
            self.assertEqual((self.phy / "in_voltage_rf_bandwidth").read_text(), str(bw))
            self.assertIn(("ch_mask=%d" % mask).encode(), result.stdout)
            self.assertIn((f"{iq_mb:g} MB/s ({iq_mb * 8:g} Mb/s)").encode(), result.stdout)
            self.assertEqual((self.rx / "buffer/enable").read_text().strip(), "0")

    def test_rx2_target_profile_configures_10m_per_channel(self):
        self.assert_profile_configuration("rx2-10m", 10000000, 8000000, 3)

    def test_rx1_target_profile_configures_20m(self):
        self.assert_profile_configuration("rx1-20m", 20000000, 16000000, 1)

    def test_rx2_bw10_profile_configures_12p8m(self):
        self.assert_profile_configuration("rx2-bw10m", 12800000, 12800000, 3, iq_mb=102.4)

    def test_rx1_bw10_profile_configures_25p6m(self):
        self.assert_profile_configuration("rx1-bw10m", 25600000, 12800000, 1, iq_mb=102.4)

    def test_target_profile_allows_narrower_bw_at_the_same_sample_rate(self):
        self.assert_profile_configuration("rx2-10m", 10000000, 2000000, 3, ("--bw", "2000000"))

    def test_rf_bw_does_not_change_protocol_sample_count(self):
        lengths = []
        for bw in (8000000, 2000000):
            with self.server() as (wire, _, __):
                wire.send(0x10, self.config(fs=10000000, bw=bw, mask=3, samples=1024))
                wire.ack(0x10)
                wire.send(0x11, struct.pack("<I", 2))
                wire.ack(0x11)
                total = 0
                for first in (0, 1024):
                    kind, payload = wire.receive()
                    self.assertEqual(kind, 0x30)
                    self.assertEqual(DATA.unpack_from(payload), (first, 2, 1, 1024))
                    total += len(payload) - DATA.size
                wire.ack(0x12)
                lengths.append(total)
        self.assertEqual(lengths, [2 * 1024 * 2 * 4] * 2)

    def test_timed_capture_writes_dual_ci16_metadata_and_report(self):
        with self.server() as (wire, port, _), tempfile.TemporaryDirectory() as temp:
            wire.sock.close()
            output = Path(temp) / "capture.cs16"
            report = Path(temp) / "report.json"
            result = subprocess.run(
                [sys.executable, str(ROOT / "sw/host/sdr_client.py"), "--host", "127.0.0.1",
                 "--port", str(port), "--fs", "1000000", "--bw", "800000", "--ch", "3",
                 "--pkt-samples", "8192", "--blocks", "0", "--seconds", "0.1",
                 "--out", str(output), "--report-json", str(report)], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            metadata = json.loads(output.with_suffix(".json").read_text())
            metrics = json.loads(report.read_text())
            self.assertTrue(metadata["complete"])
            self.assertTrue(metrics["stop_ack"])
            self.assertEqual(metadata["channels"], [1, 2])
            self.assertEqual(output.stat().st_size, metadata["samples_per_channel"] * 8)
            self.assertEqual(metrics["iq_bytes"], output.stat().st_size)
            self.assertEqual(metrics["gap_events"], 0)

    def test_benchmark_cli_records_only_transport_evidence(self):
        with self.server() as (wire, port, _), tempfile.TemporaryDirectory() as temp:
            wire.sock.close()
            output = Path(temp) / "bench.json"
            result = subprocess.run(
                [sys.executable, str(ROOT / "sw/host/sdr_benchmark.py"), "--host", "127.0.0.1",
                 "--port", str(port), "--rates", "1", "--channels", "1,3", "--seconds", "0.2",
                 "--out", str(output)], capture_output=True, timeout=8)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(output.read_text())
            self.assertTrue(all(row["transport_pass"] for row in report["rows"]), report)
            self.assertEqual(set(report["max_tested_transport_pass"]), {"1", "3"})
            self.assertIn("unverified", report["evidence"])

    def test_benchmark_target_profiles_select_one_mode(self):
        for profile, mask, fs, bw, iq_mb in (("rx2-10m", 3, 10000000, 8000000, 80),
                                            ("rx1-20m", 1, 20000000, 16000000, 80),
                                            ("rx2-bw10m", 3, 12800000, 12800000, 102.4),
                                            ("rx1-bw10m", 1, 25600000, 12800000, 102.4)):
            with self.subTest(profile=profile), self.server() as (wire, port, _), tempfile.TemporaryDirectory() as temp:
                wire.sock.close()
                output = Path(temp) / "target.json"
                result = subprocess.run(
                    [sys.executable, str(ROOT / "sw/host/sdr_benchmark.py"), "--host", "127.0.0.1",
                     "--port", str(port), "--profile", profile, "--seconds", "0.03",
                     "--rate-tolerance", "0.01", "--out", str(output)],
                    capture_output=True, timeout=8)
                # Fake generation speed is not a performance guarantee; test requested wire settings.
                self.assertIn(result.returncode, (0, 1), result.stderr)
                report = json.loads(output.read_text())
                rows = report["rows"]
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]["fs_hz"], rows[0]["ch_mask"]), (fs, mask))
                self.assertEqual(rows[0]["required_iq_MBps"], iq_mb)
                self.assertEqual(rows[0]["rf_bw_hz"], bw)
                self.assertIn("+/-0.01", report["criterion"])

    @classmethod
    def prepare_sources(cls):
        return cls.sources

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="sdr-icd-")
        cls.work = Path(cls.temp.name)
        cls.iio = cls.work / "iio"
        cls.iio.mkdir()
        cls.devices = cls.work / "dev"
        cls.devices.mkdir()
        cls.fake = cls.work / "sdr_server_fake"
        cls.real = cls.work / "sdr_server_sysfs"
        sources = [str(path) for path in cls.prepare_sources()]
        options = ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror"]
        try:
            subprocess.run(options + sources + ["-lm", "-o", str(cls.fake)], check=True)
            subprocess.run(options + ['-DIIO_SYSFS="' + str(cls.iio) + '"',
                                      '-DIIO_DEV_ROOT="' + str(cls.devices) + '"'] + sources + [
                                      "-lm", "-o", str(cls.real)], check=True)
        except Exception:
            cls.temp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.phy = self.iio / "iio:device0"
        self.rx = self.iio / "iio:device1"
        for folder in (self.phy, self.rx / "buffer", self.rx / "scan_elements"):
            folder.mkdir(parents=True, exist_ok=True)
        (self.phy / "name").write_text("ad9361-phy\n")
        (self.rx / "name").write_text("cf-ad9361-lpc\n")
        for name in ("out_altvoltage0_RX_LO_frequency", "in_voltage_sampling_frequency",
                     "in_voltage_rf_bandwidth"):
            (self.phy / name).write_text("0")
        for ch in range(2):
            (self.phy / ("in_voltage%d_gain_control_mode" % ch)).write_text("manual")
            (self.phy / ("in_voltage%d_hardwaregain" % ch)).write_text("22")
        (self.rx / "buffer/enable").write_text("0\n")
        (self.rx / "buffer/length").write_text("4096")
        for ch in range(4):
            (self.rx / ("scan_elements/in_voltage%d_en" % ch)).write_text("0")

    @staticmethod
    def config(**changes):
        values = dict(fc=89100000, fs=10000000, bw=300000, mask=1, mode=0,
                      gain=30, samples=2048)
        values.update(changes)
        return CONFIG.pack(*(values[key] for key in
                             ("fc", "fs", "bw", "mask", "mode", "gain", "samples")))

    @contextlib.contextmanager
    def server(self, real=False):
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        with tempfile.TemporaryFile(mode="w+") as log:
            command = [str(self.real if real else self.fake), "-p", str(port)]
            if not real:
                command.append("--fake")
            process = subprocess.Popen(command, stdout=log, stderr=log)
            self.addCleanup(lambda: process.poll() is None and process.kill())
            try:
                deadline = time.monotonic() + 5
                while True:
                    try:
                        sock = socket.create_connection(("127.0.0.1", port), timeout=2)
                        break
                    except OSError:
                        if process.poll() is not None or time.monotonic() > deadline:
                            log.seek(0)
                            self.fail("server did not start: " + log.read())
                        time.sleep(0.02)
                with sock:
                    yield Wire(sock), port, log
            finally:
                process.terminate()
                process.wait(timeout=5)

    def test_config_only_cli_applies_selected_channel_without_start(self):
        with self.server(real=True) as (wire, port, log):
            wire.sock.close()  # CLI가 새 연결을 소유한다.
            result = subprocess.run(
                [sys.executable, str(ROOT / "sw/host/sdr_client.py"),
                 "--host", "127.0.0.1", "--port", str(port), "--config-only",
                 "--fc", "89100000", "--fs", "10000000", "--bw", "300000",
                 "--ch", "1", "--gain-mode", "manual", "--gain", "30",
                 "--pkt-samples", "2048"], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"ACK cmd=0x10 status=0", result.stdout)
            for attr, value in (("out_altvoltage0_RX_LO_frequency", "89100000"),
                                ("in_voltage_sampling_frequency", "10000000"),
                                ("in_voltage_rf_bandwidth", "300000"),
                                ("in_voltage0_hardwaregain", "30")):
                self.assertEqual((self.phy / attr).read_text(), value)
            self.assertEqual((self.phy / "in_voltage1_hardwaregain").read_text(), "22")
            self.assertEqual((self.rx / "buffer/enable").read_text(), "0\n")
            self.assertEqual((self.rx / "buffer/length").read_text(), "4096")
            log.seek(0)
            self.assertIn("APPLIED in_voltage_sampling_frequency=10000000", log.read())

    def test_rx2_config_does_not_write_rx1_gain(self):
        with self.server(real=True) as (wire, _, __):
            wire.send(0x10, self.config(mask=2))
            wire.ack(0x10)
            self.assertEqual((self.phy / "in_voltage0_hardwaregain").read_text(), "22")
            self.assertEqual((self.phy / "in_voltage1_hardwaregain").read_text(), "30")

    def test_invalid_config_values_and_lengths_block_start(self):
        with self.server() as (wire, _, __):
            wire.send(0x10, self.config(), fragmented=True)
            wire.ack(0x10)
            cases = [b"", b"x", self.config(fc=0), self.config(fs=0),
                     self.config(bw=0), self.config(mask=0), self.config(mask=4),
                     self.config(mode=3), self.config(samples=0),
                     self.config(samples=0xFFFFFFFF)]
            for payload in cases:
                wire.send(0x10, payload)
                wire.ack(0x10, -22)
                wire.send(0x11, struct.pack("<I", 1))
                wire.ack(0x11, -22)

    def test_command_lengths_and_unsupported_command(self):
        with self.server() as (wire, _, __):
            wire.send(0x10, self.config())
            wire.ack(0x10)
            for payload in (b"", b"x", bytes(8)):
                wire.send(0x11, payload)
                wire.ack(0x11, -22)
            wire.send(0x12, b"x")
            wire.ack(0x12, -22)
            wire.send(0x7F)
            wire.ack(0x7F, -38)
            wire.send(0x12)
            wire.ack(0x12)

    def test_data_layout_finite_end_and_sample_reset(self):
        for mask, channels in ((1, 1), (2, 1), (3, 2)):
            with self.subTest(mask=mask), self.server() as (wire, _, __):
                wire.send(0x10, self.config(mask=mask))
                wire.ack(0x10)
                for count in (2, 1):
                    wire.send(0x11, struct.pack("<I", count))
                    wire.ack(0x11)
                    for block in range(count):
                        kind, payload = wire.receive()
                        self.assertEqual(kind, 0x30)
                        self.assertEqual(DATA.unpack_from(payload), (block * 2048, channels, 1, 2048))
                        self.assertEqual(len(payload), 16 + 2048 * channels * 4)
                        self.assertEqual(struct.unpack_from("<hh", payload, 16), (1000, 0))
                    wire.ack(0x12)

    def test_stop_and_reconfiguration_during_stream(self):
        with self.server() as (wire, _, __):
            wire.send(0x10, self.config())
            wire.ack(0x10)
            wire.send(0x11, struct.pack("<I", 0))
            wire.ack(0x11)
            for command, payload in ((0x10, self.config()), (0x11, bytes(4)),
                                     (0x12, b"bad"), (0x7F, b""), (0x12, b"")):
                wire.send(command, payload)
                while True:
                    kind, response = wire.receive()
                    if kind == 0x20:
                        self.assertEqual(ACK.unpack(response),
                                         (command, 0 if command == 0x12 and not payload
                                          else -38 if command == 0x7F else -22))
                        break
                    self.assertEqual(kind, 0x30)
            wire.send(0x10, self.config())
            wire.ack(0x10)

    def test_bad_common_headers_disconnect(self):
        for magic, version, reserved, seq, size in (
                (0, 1, 0, 0, 0), (MAGIC, 2, 0, 0, 0),
                (MAGIC, 1, 1, 0, 0), (MAGIC, 1, 0, 1, 0), (MAGIC, 1, 0, 0, 65)):
            with self.subTest(header=(magic, version, reserved, seq, size)), self.server() as (wire, _, __):
                wire.sock.sendall(HEADER.pack(magic, version, 0x10, reserved, seq, size))
                self.assertEqual(wire.sock.recv(1), b"")

    def test_busy_buffer_and_missing_sysfs_report_eio(self):
        with self.server(real=True) as (wire, _, __):
            (self.rx / "buffer/enable").write_text("1\n")
            wire.send(0x10, self.config())
            wire.ack(0x10, -5)
            self.assertEqual((self.phy / "out_altvoltage0_RX_LO_frequency").read_text(), "0")
            (self.rx / "buffer/enable").write_text("0\n")
            (self.phy / "in_voltage0_gain_control_mode").unlink()
            wire.send(0x10, self.config())
            wire.ack(0x10, -5)
            wire.send(0x11, struct.pack("<I", 1))
            wire.ack(0x11, -22)

    def test_start_failure_is_start_error_not_success_or_end_ack(self):
        with self.server(real=True) as (wire, _, __):
            wire.send(0x10, self.config())
            wire.ack(0x10)
            (self.rx / "scan_elements/in_voltage0_en").unlink()
            wire.send(0x11, struct.pack("<I", 1))
            wire.ack(0x11, -5)
            self.assertEqual((self.rx / "buffer/enable").read_text(), "0\n")
            wire.send(0x10, self.config())
            wire.ack(0x10)

    def test_client_receives_finite_end_ack(self):
        with self.server() as (wire, port, _):
            wire.sock.close()
            result = subprocess.run(
                [sys.executable, str(ROOT / "sw/host/sdr_client.py"),
                 "--host", "127.0.0.1", "--port", str(port), "--blocks", "2",
                 "--pkt-samples", "2048"], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"ACK cmd=0x12 status=0", result.stdout)
            self.assertIn(b"seq_err=0, gap=0", result.stdout)


class VitisServerICDTests(ServerICDTests):
    sources = sorted((ROOT / "vivado_project/sdr/vitis/my_sdr/src").glob("*.c"))

    @classmethod
    def prepare_sources(cls):
        standalone = cls.work / "standalone_app" / "src"
        standalone.mkdir(parents=True)
        for source in cls.sources[0].parent.iterdir():
            if source.suffix in (".c", ".h"):
                shutil.copy2(source, standalone / source.name)
        return sorted(standalone.glob("*.c"))

    def setUp(self):
        super().setUp()
        self.device = self.devices / "iio:device1"
        self.device.unlink(missing_ok=True)
        for voltage in range(4):
            (self.rx / ("scan_elements/in_voltage%d_index" % voltage)).write_text(str(voltage))
            (self.rx / ("scan_elements/in_voltage%d_type" % voltage)).write_text("le:S12/16>>0\n")
        (self.rx / "scan_elements/in_timestamp_en").write_text("1")

    def test_real_buffer_data_conversion_and_channel_selection(self):
        for mask, channels in ((1, 1), (2, 1), (3, 2)):
            with self.subTest(mask=mask), self.server(real=True) as (wire, _, __):
                components = (100, 0xFFF, 0x800, 0x7FF) if channels == 2 else (0xFFF, 0x800)
                expected = (100, -1, -2048, 2047) if channels == 2 else (-1, -2048)
                self.device.write_bytes(struct.pack("<" + "H" * len(components), *components) * 3)
                wire.send(0x10, self.config(mask=mask, samples=3))
                wire.ack(0x10)
                wire.send(0x11, struct.pack("<I", 1))
                wire.ack(0x11)
                kind, payload = wire.receive()
                self.assertEqual(kind, 0x30)
                self.assertEqual(DATA.unpack_from(payload), (0, channels, 1, 3))
                self.assertEqual(struct.unpack_from("<" + "h" * (channels * 2 * 3), payload, 16),
                                 expected * 3)
                wire.ack(0x12)
                self.assertEqual((self.rx / "buffer/enable").read_text().strip(), "0")
                self.assertEqual((self.rx / "scan_elements/in_timestamp_en").read_text(), "0")

    def test_signed_scan_formats_are_converted(self):
        for sign in ("s", "S"):
            for shift in (0, 4):
                with self.subTest(sign=sign, shift=shift), self.server(real=True) as (wire, _, __):
                    scan_type = "le:%s12/16>>%d" % (sign, shift)
                    for voltage in (0, 1):
                        (self.rx / ("scan_elements/in_voltage%d_type" % voltage)).write_text(scan_type)
                    self.device.write_bytes(struct.pack("<HH", 0xFFF << shift, 0x800 << shift))
                    wire.send(0x10, self.config(samples=1))
                    wire.ack(0x10)
                    wire.send(0x11, struct.pack("<I", 1))
                    wire.ack(0x11)
                    kind, payload = wire.receive()
                    self.assertEqual(kind, 0x30)
                    self.assertEqual(struct.unpack_from("<hh", payload, 16), (-1, -2048))
                    wire.ack(0x12)

    def test_unsupported_scan_format_and_order_fail_before_start_ack(self):
        self.device.write_bytes(bytes(16))
        for attribute, invalid, original in (
                ("in_voltage0_type", "be:s12/16>>0", "le:s12/16>>0"),
                ("in_voltage0_type", "le:u12/16>>0", "le:S12/16>>0"),
                ("in_voltage0_type", "le:U12/16>>0", "le:S12/16>>0"),
                ("in_voltage1_index", "0", "1")):
            with self.subTest(attribute=attribute), self.server(real=True) as (wire, _, __):
                (self.rx / ("scan_elements/" + attribute)).write_text(invalid)
                wire.send(0x10, self.config(samples=1))
                wire.ack(0x10)
                wire.send(0x11, struct.pack("<I", 1))
                wire.ack(0x11, -5)
                self.assertEqual((self.rx / "buffer/enable").read_text().strip(), "0")
                (self.rx / ("scan_elements/" + attribute)).write_text(original)

    def idle_iio_device(self):
        os.mkfifo(self.device)
        writer = os.open(self.device, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, writer)
        return writer

    def start_idle_stream(self, wire):
        wire.send(0x10, self.config(samples=2))
        wire.ack(0x10)
        wire.send(0x11, bytes(4))
        wire.ack(0x11)

    def wait_buffer_disabled(self):
        deadline = time.monotonic() + 2
        while (self.rx / "buffer/enable").read_text().strip() != "0":
            if time.monotonic() > deadline:
                self.fail("IIO buffer was not disabled")
            time.sleep(0.01)

    def test_stop_without_any_iio_data_keeps_connection(self):
        self.idle_iio_device()
        with self.server(real=True) as (wire, _, __):
            self.start_idle_stream(wire)
            wire.send(0x12)
            wire.ack(0x12)
            self.wait_buffer_disabled()
            wire.send(0x10, self.config())
            wire.ack(0x10)

    def test_partial_iio_block_then_stop(self):
        writer = self.idle_iio_device()
        with self.server(real=True) as (wire, _, __):
            self.start_idle_stream(wire)
            os.write(writer, struct.pack("<hh", 100, -100))
            wire.send(0x12)
            wire.ack(0x12)
            self.wait_buffer_disabled()

    def test_disconnect_disables_iio_buffer_and_accepts_next_client(self):
        self.idle_iio_device()
        with self.server(real=True) as (wire, port, _):
            self.start_idle_stream(wire)
            wire.sock.close()
            self.wait_buffer_disabled()
            with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                new_wire = Wire(sock)
                new_wire.send(0x11, bytes(4))
                new_wire.ack(0x11, -22)
                new_wire.send(0x10, self.config())
                new_wire.ack(0x10)

    def test_sigterm_disables_iio_buffer(self):
        self.idle_iio_device()
        with self.server(real=True) as (wire, _, __):
            self.start_idle_stream(wire)
        self.wait_buffer_disabled()

    def test_iio_eof_returns_stop_error_and_stays_connected(self):
        self.device.write_bytes(b"")
        with self.server(real=True) as (wire, _, __):
            wire.send(0x10, self.config(samples=1))
            wire.ack(0x10)
            wire.send(0x11, bytes(4))
            wire.ack(0x11)
            wire.ack(0x12, -5)
            self.wait_buffer_disabled()
            wire.send(0x10, self.config())
            wire.ack(0x10)


class ClientValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("sdr_client", ROOT / "sw/host/sdr_client.py")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def setUp(self):
        receiver, self.sender = socket.socketpair()
        receiver.settimeout(2)
        self.addCleanup(receiver.close)
        self.addCleanup(self.sender.close)
        self.link = self.module.Sdr.__new__(self.module.Sdr)
        self.link.sock = receiver
        self.link.rx_seq = 0
        self.link.max_payload = 32

    def packet(self, payload, seq=0, reserved=0):
        self.sender.sendall(HEADER.pack(MAGIC, 1, 0x20, reserved, seq, len(payload)) + payload)

    def test_ack_must_match_requested_command(self):
        self.packet(ACK.pack(0x11, 0))
        with self.assertRaisesRegex(ValueError, "ACK"):
            self.link.expect_ack(0x10)

    def test_error_ack_is_not_success(self):
        self.packet(ACK.pack(0x10, -22))
        with self.assertRaisesRegex(RuntimeError, "-22"):
            self.link.expect_ack(0x10)

    def test_ack_reserved_bytes_and_sequence_are_checked(self):
        for seq, reserved, payload in ((1, 0, ACK.pack(0x10, 0)),
                                       (0, 1, ACK.pack(0x10, 0)),
                                       (0, 0, b"\x10\x01" + bytes(6))):
            with self.subTest(seq=seq, reserved=reserved):
                self.link.rx_seq = 0
                self.packet(payload, seq, reserved)
                with self.assertRaises(ValueError):
                    self.link.recv()
                # 헤더 오류인 경우 남아 있는 Payload를 다음 시험 전에 제거한다.
                if seq or reserved:
                    self.assertEqual(self.link._recv_exact(len(payload)), payload)


if __name__ == "__main__":
    unittest.main()
