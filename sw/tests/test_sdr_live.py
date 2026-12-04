"""python -m unittest discover -s sw/tests -p test_sdr_live.py -v"""
import contextlib
import gc
import importlib.util
from pathlib import Path
import queue
import select
import socket
import struct
import sys
import threading
import time
import tempfile
import unittest
from unittest import mock

if any(importlib.util.find_spec(name) is None for name in ("numpy", "matplotlib", "tkinter")):
    raise unittest.SkipTest("numpy, matplotlib and tkinter are required")

import numpy as np
from matplotlib.figure import Figure

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
from sdr_live import BLOCK, Frame, LiveApp, LivePlots, Receiver, Settings, decode_data

HEADER = struct.Struct("<IBBHII")
CONFIG = struct.Struct("<QIIBBhI")
DATA = struct.Struct("<QHHI")


class Board:
    def __init__(self, mode="normal"):
        self.mode = mode
        self.stop_event = threading.Event()
        self.configurations = []
        self.stops = 0
        self.errors = []
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.listener.listen()
        self.listener.settimeout(0.1)
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *unused):
        self.stop_event.set()
        self.listener.close()
        self.thread.join(3)
        assert not self.thread.is_alive(), "mock board did not stop"
        assert not self.errors, self.errors

    @staticmethod
    def exact(client, length):
        result = bytearray()
        while len(result) < length:
            chunk = client.recv(length - len(result))
            if not chunk:
                raise ConnectionError("client closed")
            result.extend(chunk)
        return result

    def run(self):
        while not self.stop_event.is_set():
            try:
                client, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                with client:
                    client.settimeout(2)
                    self.serve(client)
            except OSError:
                pass
            except Exception as exc:
                self.errors.append(str(exc))

    def serve(self, client):
        rx = tx = first = blocks = 0
        streaming = False
        count = 0
        raw = None

        def send(kind, payload):
            nonlocal tx
            seq = tx + (1 if self.mode == "bad-sequence" and kind == 0x30 else 0)
            client.sendall(HEADER.pack(0x50524453, 1, kind, 0, seq, len(payload)) + payload)
            tx += 1

        def ack(command, status=0):
            send(0x20, struct.pack("<B3xi", command, status))

        while not self.stop_event.is_set():
            if select.select([client], [], [], 0.005)[0]:
                header = HEADER.unpack(self.exact(client, 16))
                magic, version, kind, reserved, seq, size = header
                assert (magic, version, reserved, seq) == (0x50524453, 1, 0, rx)
                rx += 1
                payload = self.exact(client, size)
                if kind == 0x10:
                    configuration = CONFIG.unpack(payload)
                    self.configurations.append(configuration)
                    count = configuration[-1]
                    phase = np.arange(count) * (2 * np.pi / 16)
                    iq = np.column_stack((np.rint(1024 * np.cos(phase)),
                                          np.rint(1024 * np.sin(phase))))
                    if configuration[3] == 3:
                        iq = np.column_stack((iq, iq / 2))
                    raw = iq.astype("<i2").tobytes()
                    ack(kind)
                elif kind == 0x11:
                    assert struct.unpack("<I", payload) == (0,)
                    ack(kind, -5 if self.mode == "reject-start" else 0)
                    streaming = self.mode != "reject-start"
                elif kind == 0x12:
                    assert payload == b""
                    streaming = False
                    self.stops += 1
                    ack(kind)
                else:
                    raise AssertionError("unexpected command")
            if not streaming or self.mode == "idle":
                continue
            if self.mode == "disconnect":
                return
            if self.mode == "gap" and blocks == 1:
                first += count
            channels = 2 if self.mode == "bad-layout" or self.configurations[-1][3] == 3 else 1
            send(0x30, DATA.pack(first, channels, 1, count) + raw)
            first += count
            blocks += 1


def wait_until(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timeout")
        time.sleep(0.01)


def wait_frame(worker, predicate=lambda frame: True):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        try:
            frame = worker.frames.get(timeout=0.2)
        except queue.Empty:
            continue
        if predicate(frame):
            return frame
    raise AssertionError("no matching frame")


def finish(worker):
    worker.stop()
    worker.join(4)
    assert not worker.is_alive()
    events = []
    while not worker.events.empty():
        events.append(worker.events.get_nowait())
    return next(text for kind, text in events if kind == "done")


class ReceiverTests(unittest.TestCase):
    def test_dual_receive_selects_rx2_records_both_and_applies_agc(self):
        from iq_recording import IqRecording
        with tempfile.TemporaryDirectory() as temp, Board() as board:
            path = str(Path(temp) / "dual.cs16")
            worker = self.worker(board, channel=3, display_channel=2,
                                 gain_mode="slow_attack", record_path=path)
            frame = wait_frame(worker)
            self.assertAlmostEqual(frame.samples[0].real, 0.25)
            self.assertIsNone(finish(worker))
            recording = IqRecording(path)
            self.assertEqual(recording.channels, [1, 2])
            self.assertTrue(recording.metadata["complete"])
            self.assertGreaterEqual(recording.samples, frame.blocks * BLOCK)
            self.assertEqual(board.configurations[-1][4], 1)
            self.assertAlmostEqual(next(recording.chunks(1))[0].real, 0.5)
            self.assertAlmostEqual(next(recording.chunks(2))[0].real, 0.25)

    def worker(self, board, **changes):
        worker = Receiver(Settings(host="127.0.0.1", port=board.port, **changes))
        self.addCleanup(lambda: worker.is_alive() and finish(worker))
        worker.start()
        return worker

    def test_continuous_receive_stop_and_reconfigure(self):
        with Board() as board:
            worker = self.worker(board)
            frame = wait_frame(worker)
            self.assertEqual(frame.samples.shape, (BLOCK,))
            self.assertAlmostEqual(frame.samples[0].real, 0.5)
            self.assertAlmostEqual(frame.samples[0].imag, 0)
            self.assertEqual(frame.gaps, 0)
            self.assertGreater(frame.bytes_per_second, 0)
            time.sleep(0.3)
            self.assertLessEqual(worker.frames.qsize(), 1)
            self.assertIsNone(finish(worker))
            worker = self.worker(board, fc=89200000, channel=2)
            wait_frame(worker)
            self.assertIsNone(finish(worker))
            self.assertEqual(board.stops, 2)
            self.assertEqual(board.configurations[-1][0], 89200000)
            self.assertEqual(board.configurations[-1][3], 2)

    def test_stop_while_no_iq_data(self):
        with Board("idle") as board:
            worker = self.worker(board)
            wait_until(lambda: len(board.configurations) == 1)
            time.sleep(0.05)
            self.assertIsNone(finish(worker))
            self.assertEqual(board.stops, 1)

    def test_sample_counter_gap_is_reported(self):
        with Board("gap") as board:
            worker = self.worker(board)
            self.assertEqual(wait_frame(worker, lambda frame: frame.gaps > 0).gaps, 1)
            self.assertIsNone(finish(worker))

    def test_errors_reach_ui_and_release_connection(self):
        for mode, expected in (("reject-start", "0x11"), ("bad-layout", "DATA 채널/형식"),
                               ("bad-sequence", "seq 불일치"), ("disconnect", "연결을 끊음")):
            with self.subTest(mode=mode), Board(mode) as board:
                worker = self.worker(board)
                worker.join(4)
                self.assertFalse(worker.is_alive())
                self.assertIn(expected, finish(worker))

    def test_fm_processes_every_block_and_closes_on_stop_or_disconnect(self):
        class Audio:
            def __init__(self, *args):
                self.blocks = self.resets = 0
                self.closed = False
            def process(self, samples, volume):
                assert samples.shape == (BLOCK,)
                self.blocks += 1
            def reset(self):
                self.resets += 1
            def status(self):
                return "FM test"
            def close(self):
                self.closed = True

        for mode in ("normal", "gap", "disconnect"):
            with self.subTest(mode=mode), Board(mode) as board:
                audio = Audio()
                worker = Receiver(Settings(host="127.0.0.1", port=board.port,
                                           fs=2400000, fm_hz=89100000),
                                  audio_factory=lambda *args: audio)
                self.addCleanup(lambda: worker.is_alive() and finish(worker))
                worker.start()
                if mode == "disconnect":
                    worker.join(4)
                    self.assertIn("연결을 끊음", finish(worker))
                else:
                    wait_until(lambda: audio.blocks >= 25)
                    frame = wait_frame(worker)
                    self.assertEqual(frame.audio_status, "FM test")
                    self.assertGreaterEqual(audio.blocks, frame.blocks)
                    self.assertIsNone(finish(worker))
                self.assertTrue(audio.closed)
                self.assertEqual(audio.resets, 1 if mode == "gap" else 0)

    def test_fm_device_failure_is_reported_before_connecting(self):
        def unavailable(*args):
            raise RuntimeError("no speakers")
        worker = Receiver(Settings(fs=2400000, fm_hz=89100000), audio_factory=unavailable)
        worker.start()
        worker.join(2)
        self.assertIn("no speakers", finish(worker))


class PlotTests(unittest.TestCase):
    def test_fft_frequency_level_reference_and_dc(self):
        plots = LivePlots(Figure())
        settings = Settings()
        plots.reset(settings, 2000000)
        samples = 0.5 * np.exp(2j * np.pi * np.arange(BLOCK) / 16)
        info = plots.update(samples, False)
        self.assertIn("89.725000", info)
        self.assertIn("-6.0 dB", info)
        self.assertTrue(plots.capture_reference())
        for _ in range(30):
            info = plots.update(samples * 2, False)
        self.assertIn("+6.0 dB", info)
        self.assertTrue(np.isfinite(plots.history[:31]).all())
        plots.reset(settings, 2000000)
        plots.update(samples + 0.75, True)
        self.assertLess(plots.average[BLOCK // 2], 1e-12)
        plots.clear_reference()
        self.assertIsNone(plots.reference)

    def test_invalid_configuration_and_data(self):
        for settings in (Settings(fs=0), Settings(bw=20000000), Settings(channel=4)):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                settings.validate()
        for settings in (Settings(fm_hz=89100000),
                         Settings(fs=2400000, fm_hz=89100000, fc=89500000),
                         Settings(volume=float("nan"))):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                settings.validate()
        with self.assertRaises(ValueError):
            decode_data(b"")


class GuiTests(unittest.TestCase):
    def test_target_buttons_select_settings_without_starting_reception(self):
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(lambda: self.destroy(root))
        app = LiveApp(root)
        for name, channel, fs, bw, span, iq_bytes in (
                ("rx2-10m", 3, 10000000, 8000000, 8000000, 80000000),
                ("rx1-20m", 1, 20000000, 16000000, 16000000, 80000000),
                ("rx2-bw10m", 3, 12800000, 12800000, 10000000, 102400000),
                ("rx1-bw10m", 1, 25600000, 12800000, 10000000, 102400000)):
            app.fm_enabled.set(True)
            app.select_profile(name)
            settings, actual_span = app.read_settings()
            self.assertEqual((settings.channel, settings.fs, settings.bw, actual_span), (channel, fs, bw, span))
            self.assertEqual(settings.fs * bin(channel).count("1") * 4, iq_bytes)
            self.assertFalse(app.fm_enabled.get())
            self.assertIsNone(app.worker)
        # RF BW can be narrowed independently of the target Fs.
        app.values["bw"].set("2")
        settings, _ = app.read_settings()
        self.assertEqual((settings.fs, settings.bw), (25600000, 2000000))

    def test_start_apply_stop_and_close(self):
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(lambda: self.destroy(root))

        def pump(predicate):
            deadline = time.monotonic() + 6
            timed_out = []
            def check():
                if predicate():
                    root.quit()
                elif time.monotonic() > deadline:
                    timed_out.append(True)
                    root.quit()
                else:
                    root.after(10, check)
            root.after(0, check)
            root.mainloop()
            self.assertFalse(timed_out, "GUI timeout: " + app.status.get())
            self.assertTrue(predicate())

        with Board() as board:
            app = LiveApp(root, "127.0.0.1", board.port)
            capture_temp = tempfile.TemporaryDirectory()
            self.addCleanup(capture_temp.cleanup)
            original_path = str(Path(capture_temp.name) / "session.cs16")
            app.values["record"].set(original_path)
            app.start()
            pump(lambda: app.last_frame is not None)
            self.assertEqual(str(app.start_button["state"]), "disabled")
            app.capture_reference()
            self.assertIsNotNone(app.plots.reference)
            app.values["fc"].set("89.2")
            app.apply()
            pump(lambda: len(board.configurations) == 2 and app.last_frame is not None)
            self.assertNotEqual(app.worker.settings.record_path, original_path)
            self.assertTrue(Path(original_path).with_suffix(".json").exists())
            self.assertEqual(app.plots.settings.fc, 89200000)
            self.assertIsNone(app.plots.reference)
            app.stop()
            pump(lambda: app.worker is None)
            self.assertEqual(board.stops, 2)
            self.assertEqual(str(app.start_button["state"]), "normal")
            app.start()
            pump(lambda: app.last_frame is not None)
            app.close()
            pump(lambda: app.worker is None)
            self.assertEqual(board.stops, 3)

    def test_fm_controls_retune_change_volume_and_close(self):
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(lambda: self.destroy(root))
        outputs = []

        class Audio:
            def __init__(self, center, station, volume):
                outputs.append((center, station, volume))
                self.closed = False
            def process(self, samples, volume):
                pass
            def status(self):
                return "FM 모노 테스트"
            def close(self):
                self.closed = True

        def pump(predicate):
            deadline = time.monotonic() + 6
            timed_out = []
            def check():
                if predicate():
                    root.quit()
                elif time.monotonic() > deadline:
                    timed_out.append(True)
                    root.quit()
                else:
                    root.after(10, check)
            root.after(0, check)
            root.mainloop()
            self.assertFalse(timed_out, app.status.get())

        with Board() as board, mock.patch("fm_audio.FmAudio", Audio):
            app = LiveApp(root, "127.0.0.1", board.port)
            app.fm_enabled.set(True)
            app.toggle_fm()
            pump(lambda: app.last_frame is not None)
            self.assertEqual(board.configurations[-1][:3], (89200000, 2400000, 600000))
            self.assertEqual(outputs[-1], (89200000, 89100000, 0.2))
            self.assertIn("FM 모노", app.audio_status.get())
            app.change_volume("0")
            self.assertEqual(app.worker.volume, 0)
            app.volume.set(35)
            app.values["fm"].set("91.9")
            app.apply()
            pump(lambda: len(outputs) == 2 and app.last_frame is not None)
            self.assertEqual(outputs[-1], (92000000, 91900000, 0.35))
            app.fm_enabled.set(False)
            app.toggle_fm()
            pump(lambda: len(board.configurations) == 3 and app.last_frame is not None)
            self.assertEqual(len(outputs), 2)
            self.assertEqual(app.audio_status.get(), "FM 듣기 꺼짐")
            app.close()
            pump(lambda: app.worker is None)
            self.assertEqual(board.stops, 3)

    @staticmethod
    def destroy(root):
        with contextlib.suppress(Exception):
            for timer in root.tk.call("after", "info"):
                root.after_cancel(timer)
            root.destroy()
        gc.collect()


if __name__ == "__main__":
    unittest.main()
