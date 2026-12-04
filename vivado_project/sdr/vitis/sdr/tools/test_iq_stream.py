"""Continuous PC receiver tests, including real local TCP fragmentation and receipt."""
import contextlib
import io
import socket
import threading
import time
import unittest

import numpy as np

from iq_stream import (ContinuousWorker, ProcessReceiver, FLAG_END, HEADER, StreamClient,
                       decode_header, receive_into)


def packet(sequence=0, samples=16, session=2, flags=1, overflows=0, starvation=0, channels=1, **changes):
    fields = dict(first_sample=sequence * samples, length=samples * 4 * channels, lo=1_000_000_000,
                  fs=25_600_000 if channels == 1 else 12_800_000,
                  bw=20_000_000 if channels == 1 else 10_000_000)
    fields.update(changes)
    header = HEADER.pack(b'IQC1' if channels == 1 else b'IQC2', channels, 64, session,
                         flags | (0x100 if channels == 2 else 0), fields['fs'], fields['bw'],
                         fields['lo'], sequence, fields['first_sample'], fields['length'],
                         samples, overflows, starvation)
    iq = np.full((samples, channels * 2), sequence + 10, dtype='<i2')
    if channels == 2:
        for lane in range(4):
            iq[:,lane] = sequence + (lane+1)*10
    return header + iq.tobytes()


class Fragments:
    def __init__(self, data):
        self.data = memoryview(data)
        self.offset = 0

    def recv_into(self, destination):
        count = min(len(destination), 3, len(self.data) - self.offset)
        destination[:count] = self.data[self.offset:self.offset + count]
        self.offset += count
        return count


class StreamTests(unittest.TestCase):
    def test_exact_fragmented_receive(self):
        target = bytearray(8)
        receive_into(Fragments(b'\x00\x0a\x0d\xffABCD'), target)
        self.assertEqual(target, b'\x00\x0a\x0d\xffABCD')
        with self.assertRaises(ConnectionError):
            receive_into(Fragments(b'ABC'), bytearray(4))

    def test_header_layout(self):
        self.assertEqual(HEADER.size, 64)
        header = decode_header(packet(9)[:64])
        self.assertEqual((header.session, header.sequence, header.first_sample), (2, 9, 144))
        self.assertEqual((header.fs, header.bw, header.lo, header.length),
                         (25_600_000, 20_000_000, 1_000_000_000, 64))

    def test_dual_channel_payload_and_metadata(self):
        with self.server([packet(channels=2), packet(1, channels=2)]) as client:
            try:
                for seq in (0,1):
                    header, payload = client.receive()
                    self.assertEqual((header.channels,header.fs,header.bw,header.samples),(2,12_800_000,10_000_000,16))
                    iq=np.frombuffer(payload,'<i2').reshape(16,4)
                    np.testing.assert_array_equal(iq[0], np.array([10,20,30,40])+seq)
            finally:
                client.close()

    def test_dual_channel_fault_and_limit(self):
        with self.server([packet(channels=2,samples=0,flags=FLAG_END|32)]) as client:
            try:
                with self.assertRaisesRegex(RuntimeError,'ring full'):
                    client.receive()
            finally:
                client.close()
        with self.assertRaises(ValueError):
            decode_header(packet(channels=2,fs=25_600_000,bw=20_000_000)[:64])

    def test_invalid_headers(self):
        for field, value in ((0, b'IQX1'), (1, 2), (2, 32), (4, 0), (5, 1), (6, 0), (7, 0), (11, 0)):
            fields = list(HEADER.unpack(packet()[:64]))
            fields[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                decode_header(HEADER.pack(*fields))
        with self.assertRaises(ValueError):
            decode_header(packet(flags=FLAG_END | 32)[:64])

    @contextlib.contextmanager
    def server(self, parts):
        errors = []
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(5)
        port = listener.getsockname()[1]

        def send():
            try:
                with listener, listener.accept()[0] as connection:
                    connection.settimeout(5)
                    for part in parts:
                        connection.sendall(part)
            except BaseException as error:
                errors.append(error)

        thread = threading.Thread(target=send, daemon=True)
        thread.start()
        try:
            yield StreamClient('127.0.0.1', port)
        finally:
            thread.join(timeout=6)
        self.assertFalse(thread.is_alive())
        if errors:
            raise errors[0]

    def test_tcp_fragmentation_multiple_blocks(self):
        data = packet(0) + packet(1)
        with self.server([data[:3], data[3:70], data[70:129], data[129:]]) as client:
            try:
                for sequence in range(2):
                    header, payload = client.receive()
                    self.assertEqual(header.sequence, sequence)
                    np.testing.assert_array_equal(np.frombuffer(payload, '<i2'), np.full(32, sequence + 10))
            finally:
                client.close()

    def test_sequence_and_session_faults(self):
        for second in (packet(2), packet(1, first_sample=99), packet(1, session=3),
                       packet(1, lo=1_100_000_000), packet(1, fs=12_800_000, bw=10_000_000),
                       packet(1, bw=10_000_000)):
            with self.subTest(second=second[:64]), self.server([packet(), second]) as client:
                try:
                    client.receive()
                    with self.assertRaises(ValueError):
                        client.receive()
                finally:
                    client.close()

    def test_board_fault_and_terminal(self):
        for data in (packet(overflows=1), packet(starvation=1)):
            with self.server([data]) as client:
                try:
                    with self.assertRaisesRegex(RuntimeError, 'continuity fault'):
                        client.receive()
                finally:
                    client.close()
        terminal = HEADER.pack(b'IQC1', 1, 64, 2, FLAG_END | 32, 25_600_000,
                               20_000_000, 1_000_000_000, 1, 16, 0, 0, 0, 0)
        with self.server([packet(), terminal]) as client:
            try:
                client.receive()
                with self.assertRaisesRegex(RuntimeError, 'ring full'):
                    client.receive()
            finally:
                client.close()

    def test_short_payload_fails(self):
        with self.server([packet()[:-1]]) as client:
            try:
                with self.assertRaises(ConnectionError):
                    client.receive()
            finally:
                client.close()

    def test_worker_receives_all_blocks_despite_slow_display(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(5)
        port = listener.getsockname()[1]
        finished = threading.Event()
        failures = []
        count, samples = 120, 65536

        def serve():
            try:
                with listener, listener.accept()[0] as connection:
                    connection.settimeout(5)
                    for sequence in range(count):
                        connection.sendall(packet(sequence, samples=samples))
                    finished.wait(5)
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=serve, daemon=True)
        worker = ContinuousWorker('127.0.0.1', port, fps=.2)
        with contextlib.redirect_stdout(io.StringIO()):
            thread.start()
            worker.start()
            deadline = time.monotonic() + 5
            while worker.blocks < count and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            worker.stop()
            worker.join(timeout=6)
            finished.set()
            thread.join(timeout=6)
        self.assertFalse(worker.is_alive())
        self.assertFalse(thread.is_alive())
        if failures:
            raise failures[0]
        self.assertFalse(worker.failed, worker.message)
        self.assertEqual(worker.blocks, count)
        self.assertEqual(worker.payload_bytes, count * samples * 4)
        self.assertLessEqual(worker.frames.qsize(), 1)
        self.assertEqual(worker.reports[0]['received_samples'], count * samples)

    def test_worker_retunes_between_data_sessions(self):
        self.check_retuning(ContinuousWorker)

    def test_process_receiver_retunes_between_data_sessions(self):
        self.check_retuning(ProcessReceiver)

    def check_retuning(self, receiver_class):
        data_listener, control_listener = socket.socket(), socket.socket()
        for listener in (data_listener, control_listener):
            listener.bind(('127.0.0.1', 0))
            listener.listen(2)
            listener.settimeout(5)
        done = threading.Event()
        data_active = threading.Event()
        frequencies = [1_000_000_000]
        operations, failures = [], []

        def control():
            try:
                with control_listener:
                    for attempt in range(3):
                        with control_listener.accept()[0] as connection:
                            with connection.makefile('rb') as command:
                                line = command.readline().decode().strip()
                            requested = int(line.split()[1])
                            if attempt == 1:
                                connection.sendall(b'ERR status=-16 operation=SET_LO\n')
                            else:
                                self.assertFalse(data_active.is_set(), 'LO must be changed outside an active data session')
                                frequencies[0] = requested
                                operations.append(requested)
                                connection.sendall(f'OK lo_hz={requested}\n'.encode())
            except BaseException as error:
                failures.append(error)

        def data():
            try:
                with data_listener:
                    for session in (1, 2):
                        with data_listener.accept()[0] as connection:
                            data_active.set()
                            frequency, sequence = frequencies[0], 0
                            try:
                                while not done.is_set():
                                    connection.sendall(packet(sequence, samples=128, session=session, lo=frequency))
                                    sequence += 1
                                    time.sleep(.001)
                            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                                pass
                            finally:
                                data_active.clear()
            except BaseException as error:
                failures.append(error)

        threads = [threading.Thread(target=control, daemon=True), threading.Thread(target=data, daemon=True)]
        worker = receiver_class('127.0.0.1', data_listener.getsockname()[1],
                                  control_listener.getsockname()[1], lo=1_000_000_000)
        with contextlib.redirect_stdout(io.StringIO()):
            for thread in threads:
                thread.start()
            worker.start()
            deadline = time.monotonic() + 5
            while worker.blocks < 3 and worker.is_alive() and time.monotonic() < deadline:
                if hasattr(worker, 'refresh'):
                    worker.refresh()
                time.sleep(.005)
            worker.request_lo(1_100_000_000)
            while (worker.last_header is None or worker.last_header.lo != 1_100_000_000) and worker.is_alive() and time.monotonic() < deadline:
                if hasattr(worker, 'refresh'):
                    worker.refresh()
                time.sleep(.005)
            worker.stop()
            worker.join(timeout=6)
            done.set()
            for thread in threads:
                thread.join(timeout=6)
        if failures:
            raise failures[0]
        self.assertFalse(worker.failed, worker.message)
        self.assertEqual(operations, [1_000_000_000, 1_100_000_000])
        self.assertEqual(worker.sessions, 2)
        self.assertEqual(worker.last_header.lo, 1_100_000_000)
        self.assertTrue(worker.report()['capture_sessions'][1]['intentional_gap_for_retune'])
        self.assertTrue(all(not thread.is_alive() for thread in threads))


if __name__ == '__main__':
    unittest.main(verbosity=2)
