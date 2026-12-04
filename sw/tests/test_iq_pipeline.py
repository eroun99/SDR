"""Recording provenance, channel isolation and packet-independent DSP."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

if any(importlib.util.find_spec(x) is None for x in ("numpy", "scipy")):
    raise unittest.SkipTest("numpy and scipy required")

import numpy as np
from scipy import signal

HOST = Path(__file__).resolve().parents[1] / "host"
sys.path.insert(0, str(HOST))
from channel_dsp import ChannelProcessor, RationalResampler
from iq_recording import IqRecorder, IqRecording
from sdr_client import DATA_HDR


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "capture.cs16"
        self.config = dict(fc_hz=100000000, fs_hz=2400000, bw_hz=2000000,
                           ch_mask=3, gain_mode="manual", gain_db=30, pkt_samples=4)
        self.iq = np.array([[1024, 0, 0, -512]] * 4, dtype="<i2")

    def packet(self, first=0):
        return DATA_HDR.pack(first, 2, 1, 4) + self.iq.tobytes()

    def test_both_file_formats_preserve_channel_order_and_metadata(self):
        for extension in (".cs16", ".cf32"):
            path = self.path.with_suffix(extension)
            # Use distinct stems because each recording owns its .json sidecar.
            path = path.with_name("raw" + path.name if extension == ".cs16" else "float" + path.name)
            recorder = IqRecorder(path, self.config)
            recorder.write(self.packet())
            recorder.close(complete=True)
            recording = IqRecording(path)
            self.assertTrue(recording.metadata["complete"])
            self.assertIsNone(recording.metadata["applied"])
            np.testing.assert_allclose(np.concatenate(list(recording.chunks(1, 3))), 0.5)
            np.testing.assert_allclose(np.concatenate(list(recording.chunks(2, 1))), -0.25j)
            self.assertEqual(recording.samples, 4)

    def test_gaps_and_failed_capture_remain_explicit(self):
        recorder = IqRecorder(self.path, self.config)
        recorder.write(self.packet())
        recorder.write(self.packet(12))
        recorder.close(error="network disconnected")
        m = IqRecording(self.path).metadata
        self.assertFalse(m["complete"])
        self.assertEqual(m["gap_events"], 1)
        self.assertEqual(m["discontinuities"][0], dict(file_sample=4, expected=4, received=12))
        self.assertIn("unknown", m["hardware_loss"])

    def test_existing_recording_is_never_overwritten(self):
        recorder = IqRecorder(self.path, self.config)
        recorder.write(self.packet())
        recorder.close()
        original = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            IqRecorder(self.path, self.config)
        self.assertEqual(self.path.read_bytes(), original)

    def test_bad_packet_and_truncated_file_are_rejected(self):
        recorder = IqRecorder(self.path, self.config)
        with self.assertRaises(ValueError):
            recorder.write(self.packet()[:-1])
        recorder.write(self.packet())
        recorder.close(complete=True)
        self.path.write_bytes(self.path.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            IqRecording(self.path)

    def test_replay_cli_and_channel_extraction(self):
        self.config.update(pkt_samples=8192, fs_hz=2400000)
        phase = np.arange(8192) * 2 * np.pi / 16
        iq = np.column_stack((1024 * np.cos(phase), 1024 * np.sin(phase),
                              512 * np.cos(phase), 512 * np.sin(phase))).astype("<i2")
        recorder = IqRecorder(self.path, self.config)
        recorder.write(DATA_HDR.pack(0, 2, 1, 8192) + iq.tobytes())
        recorder.close(complete=True)
        extracted = Path(self.temp.name) / "channel.cf32"
        wav = Path(self.temp.name) / "audio.wav"
        result = subprocess.run([sys.executable, str(HOST / "sdr_replay.py"), str(self.path),
                                 "--channel", "2", "--signal-hz", "100150000", "--demod", "fm",
                                 "--extract", str(extracted), "--wav", str(wav)],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"100150000.000 Hz", result.stdout)
        self.assertTrue(wav.stat().st_size > 44)
        self.assertTrue(extracted.stat().st_size > 0)
        metadata = json.loads(Path(str(extracted) + ".json").read_text())
        self.assertTrue(metadata["complete"])
        self.assertEqual(metadata["sample_rate_hz"], 600000)


class DspTests(unittest.TestCase):
    def test_resampler_arbitrary_boundaries_match_causal_polyphase_reference(self):
        rng = np.random.default_rng(12)
        for up, down in ((1, 5), (3, 125), (6, 5), (1, 1)):
            with self.subTest(up=up, down=down):
                data = rng.normal(size=10003)
                resampler = RationalResampler(up, down)
                actual = np.concatenate([resampler.process(data[i:i+37]) for i in range(0, len(data), 37)])
                expected = signal.upfirdn(resampler.filter, data, up, down)[:len(actual)]
                np.testing.assert_allclose(actual, expected, atol=1e-12)

    def test_am_fm_tone_at_multiple_input_rates_and_packet_boundaries(self):
        for mode, fs, bw in (("am", 1000000, 20000), ("fm", 2400000, 200000),
                             ("fm", 5000000, 200000)):
            with self.subTest(mode=mode, fs=fs):
                time = np.arange(int(fs * 0.25)) / fs
                phase = 2 * np.pi * 100000 * time
                if mode == "fm":
                    samples = np.exp(1j * (phase - 30 * np.cos(2 * np.pi * 1000 * time)))
                else:
                    samples = (1 + 0.5 * np.cos(2 * np.pi * 1000 * time)) * np.exp(1j * phase)
                processor = ChannelProcessor(fs, 100000, bw, mode)
                expected = processor.process(samples)[1]
                processor = ChannelProcessor(fs, 100000, bw, mode)
                actual = np.concatenate([processor.process(samples[i:i+8191])[1]
                                         for i in range(0, len(samples), 8191)])
                np.testing.assert_allclose(actual, expected, atol=3e-6)
                audio = actual[4800:]
                spectrum = abs(np.fft.rfft(audio * np.hanning(len(audio))))
                peak = np.fft.rfftfreq(len(audio), 1/48000)[np.argmax(spectrum)]
                self.assertLess(abs(peak - 1000), 10)
                self.assertTrue(11500 < len(actual) <= 12001)

    def test_channel_filter_rejects_adjacent_carrier(self):
        fs = 1000000
        time = np.arange(fs // 5) / fs
        samples = np.exp(2j * np.pi * 100000 * time) + 10 * np.exp(2j * np.pi * 300000 * time)
        channel, _ = ChannelProcessor(fs, 100000, 20000, "iq").process(samples)
        # After tuning, desired carrier is DC. Rejected carrier leaves <1% residual.
        self.assertLess(np.std(channel[1000:]), 0.01)
        self.assertGreater(abs(np.mean(channel[1000:])), 0.9)


if __name__ == "__main__":
    unittest.main()
