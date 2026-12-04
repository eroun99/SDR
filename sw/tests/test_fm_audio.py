"""Known FM signals, streaming boundaries and bounded audio playback."""
import importlib.util
from pathlib import Path
import sys
import unittest

if any(importlib.util.find_spec(name) is None for name in ("numpy", "scipy")):
    raise unittest.SkipTest("numpy and scipy are required")

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
from fm_audio import AUDIO_RATE, IQ_RATE, AudioBuffer, FmDemodulator


def fm_signal(seconds=0.25, offset=-100000, tone=1000, deviation=30000):
    t = np.arange(round(seconds * IQ_RATE)) / IQ_RATE
    phase = 2 * np.pi * offset * t - deviation / tone * np.cos(2 * np.pi * tone * t)
    return np.exp(1j * phase).astype(np.complex64)


def tone_amplitude(audio, tone=1000):
    audio = audio[AUDIO_RATE // 10:]
    t = np.arange(len(audio)) / AUDIO_RATE
    return 2 * abs(np.mean(audio * np.exp(-2j * np.pi * tone * t)))


class DemodulatorTests(unittest.TestCase):
    def test_offset_fm_recovers_tone_at_48khz(self):
        audio = FmDemodulator(-100000).process(fm_signal())
        self.assertEqual(len(audio), AUDIO_RATE // 4)
        self.assertEqual(audio.dtype, np.float32)
        self.assertTrue(np.isfinite(audio).all())
        window = np.hanning(len(audio[AUDIO_RATE // 10:]))
        spectrum = abs(np.fft.rfft(audio[AUDIO_RATE // 10:] * window))
        peak = np.fft.rfftfreq(len(window), 1 / AUDIO_RATE)[np.argmax(spectrum)]
        self.assertLess(abs(peak - 1000), 10)
        self.assertGreater(tone_amplitude(audio), 0.34)
        self.assertLess(tone_amplitude(audio), 0.42)

    def test_arbitrary_packet_boundaries_match_one_continuous_capture(self):
        samples = fm_signal()
        expected = FmDemodulator(-100000).process(samples)
        demod = FmDemodulator(-100000)
        chunks = []
        position = 0
        for length in (1, 7, 8192, 3, 10001, 51, 70000):
            chunks.append(demod.process(samples[position:position + length]))
            position += length
        while position < len(samples):
            chunks.append(demod.process(samples[position:position + 8192]))
            position += 8192
        np.testing.assert_allclose(np.concatenate(chunks), expected, atol=2e-6)

    def test_channel_filter_rejects_strong_out_of_band_carrier(self):
        samples = fm_signal()
        baseline = FmDemodulator(-100000).process(samples)
        t = np.arange(len(samples)) / IQ_RATE
        combined = samples + 20 * np.exp(2j * np.pi * 350000 * t)
        received = FmDemodulator(-100000).process(combined)
        self.assertLess(abs(tone_amplitude(received) / tone_amplitude(baseline) - 1), 0.02)

    def test_audio_filter_rejects_stereo_pilot_and_reset_restarts_cleanly(self):
        demod = FmDemodulator(-100000)
        pilot = demod.process(fm_signal(tone=19000, deviation=5000))
        reference = FmDemodulator(-100000).process(fm_signal(deviation=5000))
        self.assertLess(tone_amplitude(pilot, 19000) / tone_amplitude(reference), 0.03)
        demod.reset()
        samples = fm_signal(seconds=0.12)
        np.testing.assert_array_equal(demod.process(samples), FmDemodulator(-100000).process(samples))


class BufferTests(unittest.TestCase):
    def test_prebuffer_partial_reads_volume_mute_and_underrun(self):
        buffer = AudioBuffer(0.2)
        output = np.empty((960, 1), dtype=np.float32)
        buffer.push(np.ones(1000, dtype=np.float32))
        buffer.callback(output, 960, None, False)
        self.assertTrue((output == 0).all())
        buffer.push(np.ones(5000, dtype=np.float32))
        buffer.callback(output, 960, None, False)
        np.testing.assert_allclose(output, 0.2)
        self.assertEqual(buffer.queued, 5040)
        buffer.volume = 0
        buffer.callback(output, 960, None, False)
        self.assertTrue((output == 0).all())
        for _ in range(6):
            buffer.callback(output, 960, None, False)
        self.assertGreater(buffer.underruns, 0)
        self.assertFalse(buffer.ready)
        self.assertTrue(np.isfinite(output).all())

    def test_queue_is_bounded_and_clear_discards_old_audio(self):
        buffer = AudioBuffer(1)
        for _ in range(100):
            buffer.push(np.ones(960, dtype=np.float32))
        self.assertLessEqual(buffer.queued, AUDIO_RATE // 2)
        self.assertGreater(buffer.overruns, 0)
        buffer.clear()
        self.assertEqual(buffer.queued, 0)
        self.assertFalse(buffer.ready)
        output = np.ones((960, 1), dtype=np.float32)
        buffer.callback(output, 960, None, False)
        self.assertTrue((output == 0).all())


if __name__ == "__main__":
    unittest.main()
