"""Streaming mono broadcast-FM demodulation and speaker output."""
from collections import deque
import threading

import numpy as np
from scipy import signal

IQ_RATE = 2400000
AUDIO_RATE = 48000


class FmDemodulator:
    def __init__(self, offset=0, tau=50e-6):
        self.offset = offset
        self.channel_filter = signal.ellip(8, 0.1, 70, 100000, fs=IQ_RATE, output="sos")
        self.audio_filter = signal.ellip(8, 0.1, 70, 15000, fs=240000, output="sos")
        self.dc_filter = signal.butter(2, 30, btype="highpass", fs=AUDIO_RATE, output="sos")
        self.pole = np.exp(-1 / (AUDIO_RATE * tau))
        self.reset()

    def reset(self):
        self.phase = 0.0
        self.rf_position = self.audio_position = 0
        self.previous = None
        self.channel_state = np.zeros((len(self.channel_filter), 2), dtype=complex)
        self.audio_state = np.zeros((len(self.audio_filter), 2))
        self.dc_state = np.zeros((len(self.dc_filter), 2))
        self.deemphasis_state = np.zeros(1)
        self.warmup = AUDIO_RATE // 20

    def process(self, samples):
        if not len(samples):
            return np.empty(0, dtype=np.float32)
        step = -2 * np.pi * self.offset / IQ_RATE
        mixed = samples * np.exp(1j * (self.phase + step * np.arange(len(samples))))
        self.phase = (self.phase + step * len(samples)) % (2 * np.pi)
        filtered, self.channel_state = signal.sosfilt(
            self.channel_filter, mixed, zi=self.channel_state)
        channel = filtered[(-self.rf_position) % 10::10]
        self.rf_position = (self.rf_position + len(samples)) % 10
        if not len(channel):
            return np.empty(0, dtype=np.float32)
        previous = np.empty_like(channel)
        previous[0] = channel[0] if self.previous is None else self.previous
        previous[1:] = channel[:-1]
        self.previous = channel[-1]
        demodulated = np.angle(channel * np.conj(previous)) * (240000 / (2 * np.pi * 75000))
        filtered, self.audio_state = signal.sosfilt(
            self.audio_filter, demodulated, zi=self.audio_state)
        audio = filtered[(-self.audio_position) % 5::5]
        self.audio_position = (self.audio_position + len(channel)) % 5
        if not len(audio):
            return np.empty(0, dtype=np.float32)
        audio, self.dc_state = signal.sosfilt(self.dc_filter, audio, zi=self.dc_state)
        audio, self.deemphasis_state = signal.lfilter(
            [1 - self.pole], [1, -self.pole], audio, zi=self.deemphasis_state)
        muted = min(self.warmup, len(audio))
        audio[:muted] = 0
        self.warmup -= muted
        return audio.astype(np.float32)


class AudioBuffer:
    def __init__(self, volume=0.2):
        self.volume = volume
        self.lock = threading.Lock()
        self.chunks = deque()
        self.queued = 0
        self.ready = False
        self.underruns = self.overruns = 0

    def clear(self):
        with self.lock:
            self.chunks.clear()
            self.queued = 0
            self.ready = False

    def push(self, samples):
        if not len(samples):
            return
        with self.lock:
            self.chunks.append(samples)
            self.queued += len(samples)
            while self.queued > AUDIO_RATE // 2:
                self.queued -= len(self.chunks.popleft())
                self.overruns += 1

    def callback(self, output, frames, timing, status):
        output.fill(0)
        with self.lock:
            if status:
                self.underruns += 1
            if not self.ready:
                if self.queued < max(AUDIO_RATE // 10, frames):
                    return
                self.ready = True
            if self.queued < frames:
                self.underruns += 1
                self.ready = False
                return
            position = 0
            while position < frames:
                chunk = self.chunks.popleft()
                count = min(len(chunk), frames - position)
                output[position:position + count, 0] = chunk[:count]
                if count < len(chunk):
                    self.chunks.appendleft(chunk[count:])
                position += count
            self.queued -= frames
        output *= self.volume
        np.clip(output, -1, 1, out=output)

    def status(self):
        with self.lock:
            return (f"FM 모노 · 버퍼 {self.queued / AUDIO_RATE * 1000:.0f} ms · "
                    f"오디오 부족 {self.underruns} / 초과 {self.overruns}")


class FmAudio:
    def __init__(self, center, station, volume=0.2):
        import sounddevice as sd
        self.demodulator = FmDemodulator(station - center)
        self.buffer = AudioBuffer(volume)
        self.stream = sd.OutputStream(samplerate=AUDIO_RATE, channels=1, dtype="float32",
                                      latency="high", callback=self.buffer.callback)
        try:
            self.stream.start()
        except Exception:
            self.stream.close()
            raise

    def process(self, samples, volume):
        if not self.stream.active:
            raise RuntimeError("오디오 출력 장치가 중지되었습니다")
        self.buffer.volume = volume
        self.buffer.push(self.demodulator.process(samples))

    def reset(self):
        self.demodulator.reset()
        self.buffer.clear()

    def status(self):
        return self.buffer.status()

    def close(self):
        try:
            self.stream.abort()
        finally:
            self.stream.close()
