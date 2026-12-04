"""PC protocol and FFT tests; no board needed."""
import io
import socket
import threading
import unittest

import numpy as np

from iq_view import Snapshot, SnapshotClient, demo_snapshot, read_snapshot, spectrum


def packet(iq=None, **overrides):
    if iq is None:
        iq = np.array([[10, 13], [-1, -32768], [32767, 0]], dtype='<i2')
    values = dict(seq=12, fs_hz=25_600_000, bw_hz=25_600_000,
                  lo_hz=1_000_000_000, samples=len(iq), bytes=iq.nbytes, fmt='ci16le', gaps=1)
    values.update(overrides)
    header = 'IQ1 ' + ' '.join(f'{key}={value}' for key, value in values.items()) + '\n'
    return header.encode('ascii') + iq.tobytes()


class Fragmented(io.BytesIO):
    def read(self, count=-1):
        return super().read(min(count, 3))


class IQTests(unittest.TestCase):
    def test_two_rx_snapshot_keeps_interleaved_channels(self):
        iq=np.array([[1,2,101,102],[3,4,103,104]],dtype='<i2')
        frame=read_snapshot(io.BytesIO(packet(iq,rx_channels=2,fs_hz=12800000,bw_hz=10000000)))
        self.assertEqual(frame.channels,2)
        np.testing.assert_array_equal(frame.iq,iq)

    def test_fragmented_binary_and_following_reply(self):
        stream = Fragmented(packet() + b'OK lo_hz=1000000000\n')
        frame = read_snapshot(stream)
        np.testing.assert_array_equal(frame.iq, [[10, 13], [-1, -32768], [32767, 0]])
        self.assertEqual(frame.sequence, 12)
        self.assertEqual(stream.readline(), b'OK lo_hz=1000000000\n')

    def test_truncated_payload(self):
        with self.assertRaises(ConnectionError):
            read_snapshot(Fragmented(packet()[:-1]))

    def test_bad_metadata(self):
        for overrides in ({'bytes': 13}, {'samples': 65537}, {'fs_hz': 0},
                          {'fmt': 'float32'}, {'gaps': 0}, {'lo_hz': 0}, {'seq': -1}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                read_snapshot(io.BytesIO(packet(**overrides)))

    def test_missing_and_duplicate_metadata(self):
        for header in (b'IQ1 fmt=ci16le gaps=1\n',
                       b'IQ1 seq=1 seq=2 fmt=ci16le gaps=1\n'):
            with self.assertRaises(ValueError):
                read_snapshot(io.BytesIO(header))

    def test_old_firmware_error(self):
        with self.assertRaisesRegex(RuntimeError, 'updated sdr.elf'):
            read_snapshot(io.BytesIO(b'ERR status=-22 command=SET_LO_or_STATUS\n'))

    def test_fft_axis_and_counts(self):
        fs, n, lo, offset, amplitude = 25_600_000, 16384, 1_000_000_000, 2_000_000, 600
        tone = amplitude * np.exp(2j * np.pi * offset * np.arange(n) / fs)
        frame = Snapshot(1, fs, fs, lo, np.column_stack((tone.real, tone.imag)))
        frequency, db = spectrum(frame)
        peak = int(np.argmax(db))
        self.assertAlmostEqual(frequency[peak], (lo + offset) / 1e6, places=8)
        self.assertAlmostEqual(db[peak], 20 * np.log10(amplitude), places=4)

    def test_remove_dc(self):
        frame = Snapshot(1, 25_600_000, 25_600_000, 1_000_000_000,
                         np.full((256, 2), 100, dtype='<i2'))
        _, db = spectrum(frame, remove_dc=True)
        self.assertTrue(np.all(db <= -239))

    def test_persistent_tcp_client(self):
        failures = []
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(5)
        port = listener.getsockname()[1]

        def serve():
            try:
                with listener, listener.accept()[0] as connection:
                    connection.settimeout(5)
                    with connection.makefile('rb') as commands:
                        self.assertEqual(commands.readline(), b'SET_LO 1000000000\n')
                        connection.sendall(b'OK lo_hz=1000000000\n')
                        for sequence in (20, 21):
                            self.assertEqual(commands.readline(), b'IQ\n')
                            response = packet(seq=sequence)
                            for part in (response[:7], response[7:100], response[100:]):
                                connection.sendall(part)
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        client = SnapshotClient('127.0.0.1', port)
        try:
            self.assertEqual(client.set_lo(1_000_000_000), 'OK lo_hz=1000000000')
            self.assertEqual(client.snapshot().sequence, 20)
            self.assertEqual(client.snapshot().sequence, 21)
        finally:
            client.close()
        thread.join(timeout=6)
        self.assertFalse(thread.is_alive())
        if failures:
            raise failures[0]


if __name__ == '__main__':
    unittest.main(verbosity=2)
