"""Spawned receiver tests: a stalled plotting interpreter must not stop TCP RX."""
import ctypes
import multiprocessing as mp
import os
import queue
import socket
import time
import unittest

import numpy as np

from iq_stream import FLAG_END, HEADER, ProcessReceiver, SharedDisplayFrames
from iq_view import Snapshot


def send_fixture(connection, sequence, samples=65536):
    header = HEADER.pack(b'IQC1', 1, 64, 7, 1, 25_600_000, 20_000_000,
                         1_000_000_000, sequence, sequence * samples,
                         samples * 4, samples, 0, 0)
    data = np.full((samples, 2), sequence, dtype='<i2')
    connection.sendall(header)
    connection.sendall(data.tobytes())


def fixture_sender(address, done, port, terminal=False):
    """Independent source paced at 102.4 MB/s; not an SDR board benchmark."""
    with socket.socket() as listener:
        listener.bind(address)
        listener.listen(1)
        listener.settimeout(8)
        with port.get_lock():
            port.value = listener.getsockname()[1]
        with listener.accept()[0] as connection:
            connection.settimeout(.15)
            time.sleep(.2)  # Verify that setup/first-byte delay is excluded from RX rate.
            count = 3 if terminal else 400
            start = time.monotonic()
            for sequence in range(count):
                send_fixture(connection, sequence)
                remaining = start + (sequence + 1) * .00256 - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
            if terminal:
                connection.sendall(HEADER.pack(b'IQC1', 1, 64, 7, FLAG_END | 32,
                    25_600_000, 20_000_000, 1_000_000_000, count, count * 65536, 0, 0, 0, 0))
            done.wait(8)


def hold_plotting_gil(seconds):
    # PyDLL deliberately retains the caller's GIL. A normal time.sleep would
    # release it and would not reproduce the original thread-coupling problem.
    if os.name == 'nt':
        function = ctypes.PyDLL('kernel32').Sleep
        function.argtypes, function.restype = [ctypes.c_ulong], None
        function(round(seconds * 1000))
    else:
        function = ctypes.PyDLL(None).usleep
        function.argtypes, function.restype = [ctypes.c_uint], ctypes.c_int
        function(round(seconds * 1e6))


class ProcessTests(unittest.TestCase):
    def test_shared_frame_replaces_old_without_mutating_consumed_frame(self):
        display = SharedDisplayFrames(mp.get_context('spawn'))
        with self.assertRaises(queue.Empty):
            display.get_nowait()
        for sequence in (1, 2):
            display.put_nowait(Snapshot(sequence, 25_600_000, 20_000_000, 1_000_000_000,
                                        np.full((65536, 2), sequence, dtype='<i2')))
        first = display.get_nowait()
        self.assertEqual(first.sequence, 2)
        display.put_nowait(Snapshot(3, 25_600_000, 20_000_000, 1_000_000_000,
                                    np.full((65536, 2), 3, dtype='<i2')))
        self.assertTrue(np.all(first.iq == 2))
        self.assertTrue(np.all(display.get_nowait().iq == 3))
        with display._lock:
            with self.assertRaises(queue.Empty):
                display.get_nowait()
            with self.assertRaises(queue.Full):
                display.put_nowait(first)

    def start_source(self, terminal=False):
        context = mp.get_context('spawn')
        done, port = context.Event(), context.Value('I', 0)
        source = context.Process(target=fixture_sender, args=(('127.0.0.1', 0), done, port, terminal))
        source.start()
        deadline = time.monotonic() + 8
        while not port.value and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertNotEqual(port.value, 0)
        return source, done, port.value

    def test_receive_continues_during_250ms_plotting_gil_stall(self):
        source, done, port = self.start_source()
        receiver = ProcessReceiver('127.0.0.1', port, fps=20)
        receiver.start()
        try:
            deadline = time.monotonic() + 8
            while receiver.blocks < 3 and receiver.is_alive() and time.monotonic() < deadline:
                receiver.refresh()
                time.sleep(.005)
            before = receiver.blocks
            self.assertGreaterEqual(before, 3, receiver.message)
            hold_plotting_gil(.25)
            receiver.refresh()
            self.assertGreater(receiver.blocks, before + 10, receiver.message)
            # Never consume display frames while the complete TCP stream flows.
            while receiver.blocks < 400 and receiver.is_alive() and time.monotonic() < deadline:
                receiver.refresh()
                time.sleep(.01)
            self.assertGreater(receiver.receive_1s_MBps, 0)
            # The source stays connected without sending. A blocked recv must
            # not freeze the GUI's last-second rate at the previous value.
            deadline = time.monotonic() + 2
            while receiver.receive_1s_MBps and receiver.is_alive() and time.monotonic() < deadline:
                time.sleep(.05)
                receiver.refresh()
            self.assertEqual(receiver.receive_1s_MBps, 0)
            self.assertEqual(receiver.blocks, 400)
            self.assertGreater(receiver.receive_MBps, 0)
        finally:
            receiver.stop()
            receiver.join(timeout=8)
            done.set()
            source.join(timeout=8)
        report = receiver.report()
        self.assertFalse(receiver.is_alive())
        self.assertEqual(source.exitcode, 0)
        self.assertFalse(report['failed'], report['message'])
        self.assertTrue(report['final_report_received'])
        self.assertEqual(report['blocks'], 400)
        self.assertEqual(report['payload_bytes'], 400 * 65536 * 4)
        self.assertGreater(report['receive_MBps'], report['payload_MBps'])
        latest = receiver.frames.get_nowait()
        self.assertTrue(np.all(latest.iq == latest.sequence))

    def test_board_fault_reaches_gui_and_final_report(self):
        source, done, port = self.start_source(terminal=True)
        receiver = ProcessReceiver('127.0.0.1', port)
        receiver.start()
        try:
            receiver.join(timeout=8)
        finally:
            receiver.stop()
            receiver.join(timeout=8)
            done.set()
            source.join(timeout=8)
        report = receiver.report()
        self.assertFalse(receiver.is_alive())
        self.assertEqual(source.exitcode, 0)
        self.assertTrue(report['failed'])
        self.assertTrue(report['final_report_received'])
        self.assertIn('ring full', receiver.message)
        self.assertEqual(report['blocks'], 3)


if __name__ == '__main__':
    mp.freeze_support()
    unittest.main(verbosity=2)
