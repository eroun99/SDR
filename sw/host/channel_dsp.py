"""Stateful frequency selection, anti-alias filtering and AM/FM mono demodulation."""
from math import gcd, ceil
import numpy as np
from scipy import signal


class RationalResampler:
    """Causal polyphase FIR. Aligned history preserves phase across arbitrary packets."""
    def __init__(self, up, down):
        if up <= 0 or down <= 0:
            raise ValueError("Resampling factors must be positive integers")
        divisor = gcd(up, down)
        self.up, self.down = up // divisor, down // divisor
        if max(self.up, self.down) > 65536:
            raise ValueError("Sample rate requires an excessively large rational resampling filter")
        if self.up == self.down:
            self.filter = np.ones(1)
        else:
            size = max(self.up, self.down)
            self.filter = signal.firwin(20 * size + 1, 1 / size, window=("kaiser", 5)) * self.up
        # A multiple of down input samples gives an integer output time origin.
        keep = ceil((len(self.filter) - 1) / self.up / self.down) * self.down
        self.history = np.zeros(keep)
        self.pending = np.empty(0)

    def process(self, samples):
        data = np.concatenate((self.pending, samples))
        count = len(data) // self.down * self.down
        self.pending = data[count:]
        if not count:
            return np.empty(0)
        data = np.concatenate((self.history, data[:count]))
        filtered = signal.upfirdn(self.filter, data, self.up, self.down)
        start = len(self.history) * self.up // self.down
        output = filtered[start:start + count * self.up // self.down]
        if len(self.history):
            self.history = data[-len(self.history):].copy()
        return output


class ChannelProcessor:
    def __init__(self, fs, offset, bandwidth, mode="fm", audio_rate=48000, deviation=75000, deemphasis=50e-6):
        if (mode not in ("am", "fm", "iq") or fs <= 0 or not 0 < bandwidth < fs or
                abs(offset) + bandwidth / 2 > fs / 2 or audio_rate <= 0 or deviation <= 0):
            raise ValueError("Invalid channel rate, frequency, bandwidth or demodulation mode")
        self.fs, self.offset, self.mode = fs, offset, mode
        target = max(1, int(fs / (2.5 * bandwidth)))
        self.decimation = next(d for d in range(target, 0, -1) if fs % d == 0)
        self.channel_rate = fs / self.decimation
        self.phase = self.position = 0
        self.previous = None
        self.channel_filter = signal.ellip(10, 0.1, 80, bandwidth / 2, fs=fs, output="sos")
        self.channel_state = np.zeros((len(self.channel_filter), 2), dtype=complex)
        self.deviation = deviation
        self.audio_rate = audio_rate
        self.audio_filter = signal.butter(8, min(15000, audio_rate * 0.45, self.channel_rate * 0.45),
                                          fs=self.channel_rate, output="sos")
        self.audio_state = np.zeros((len(self.audio_filter), 2))
        self.resampler = RationalResampler(audio_rate * self.decimation, fs)
        self.dc_filter = signal.butter(2, 30, btype="highpass", fs=audio_rate, output="sos")
        self.dc_state = np.zeros((len(self.dc_filter), 2))
        self.pole = np.exp(-1 / (audio_rate * deemphasis)) if mode == "fm" and deemphasis else 0
        self.deemphasis_state = np.zeros(1)

    def process(self, samples):
        if not len(samples):
            return np.empty(0, dtype=np.complex64), np.empty(0, dtype=np.float32)
        step = -2 * np.pi * self.offset / self.fs
        mixed = samples * np.exp(1j * (self.phase + step * np.arange(len(samples))))
        self.phase = (self.phase + step * len(samples)) % (2 * np.pi)
        filtered, self.channel_state = signal.sosfilt(self.channel_filter, mixed, zi=self.channel_state)
        channel = filtered[(-self.position) % self.decimation::self.decimation]
        self.position = (self.position + len(samples)) % self.decimation
        if self.mode == "iq" or not len(channel):
            return channel.astype(np.complex64), np.empty(0, dtype=np.float32)
        if self.mode == "am":
            demodulated = np.abs(channel)
        else:
            previous = np.empty_like(channel)
            previous[0] = channel[0] if self.previous is None else self.previous
            previous[1:] = channel[:-1]
            self.previous = channel[-1]
            demodulated = np.angle(channel * np.conj(previous)) * self.channel_rate / (2 * np.pi * self.deviation)
        audio, self.audio_state = signal.sosfilt(self.audio_filter, demodulated, zi=self.audio_state)
        audio = self.resampler.process(audio)
        if len(audio):
            audio, self.dc_state = signal.sosfilt(self.dc_filter, audio, zi=self.dc_state)
            if self.pole:
                audio, self.deemphasis_state = signal.lfilter(
                    [1 - self.pole], [1, -self.pole], audio, zi=self.deemphasis_state)
        return channel.astype(np.complex64), audio.astype(np.float32)
