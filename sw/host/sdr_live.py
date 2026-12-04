#!/usr/bin/env python3
"""python sw/host/sdr_live.py --host 192.168.10.2"""
import argparse
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
import queue
import select
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
import numpy as np

from sdr_client import Sdr, CONFIG, START, DATA_HDR, CMD_CONFIG, CMD_START, CMD_STOP, RSP_ACK, DATA, GAIN_MODES, RX_PROFILES
from iq_recording import IqRecorder, parse_data

BLOCK = 8192
DISPLAY_INTERVAL = 0.1


@dataclass(frozen=True)
class Settings:
    host: str = "192.168.10.2"
    port: int = 5000
    fc: int = 89100000
    fs: int = 10000000
    bw: int = 300000
    gain: int = 30
    channel: int = 1
    fm_hz: int | None = None
    volume: float = 0.2
    gain_mode: str = "manual"
    record_path: str | None = None
    display_channel: int = 1

    def validate(self):
        if not self.host.strip() or not 0 < self.port < 65536:
            raise ValueError("보드 주소와 포트를 확인하세요")
        if not 0 < self.fc < 2**63 or not 0 < self.fs < 2**32 or not 0 < self.bw <= self.fs:
            raise ValueError("주파수와 Fs는 양수이고 대역폭은 Fs 이하여야 합니다")
        if (not -32768 <= self.gain <= 32767 or self.channel not in (1, 2, 3) or
                self.gain_mode not in GAIN_MODES or self.display_channel not in (1, 2)):
            raise ValueError("이득과 RX 채널을 확인하세요")
        if self.record_path and not self.record_path.lower().endswith((".cs16", ".cf32")):
            raise ValueError("녹화 파일은 .cs16 또는 .cf32")
        if not np.isfinite(self.volume) or not 0 <= self.volume <= 1:
            raise ValueError("음량은 0~100%이어야 합니다")
        if self.fm_hz is not None:
            if self.fs != 2400000:
                raise ValueError("FM 듣기는 Fs를 2.4 MS/s로 설정하세요")
            if not 0 < self.fm_hz < 2**63 or abs(self.fm_hz - self.fc) + 100000 > self.bw / 2:
                raise ValueError("FM 주파수의 좌우 0.1 MHz가 수신 대역폭 안에 있어야 합니다")


@dataclass
class Frame:
    samples: np.ndarray
    blocks: int
    gaps: int
    bytes_per_second: float
    timestamp: float
    audio_status: str = ""


def decode_data(payload, channels=1):
    return parse_data(payload, channels, BLOCK)


class Receiver(threading.Thread):
    def __init__(self, settings, audio_factory=None):
        super().__init__(daemon=True)
        settings.validate()
        self.settings = settings
        self.stop_event = threading.Event()
        self.frames = queue.Queue(maxsize=1)
        self.events = queue.SimpleQueue()
        self.audio_factory = audio_factory
        self.volume = settings.volume

    def stop(self):
        self.stop_event.set()

    def publish(self, frame):
        try:
            self.frames.get_nowait()
        except queue.Empty:
            pass
        self.frames.put_nowait(frame)

    def run(self):
        link = None
        audio = None
        recording = None
        started = ended = False
        error = None
        try:
            c = self.settings
            channels = bin(c.channel).count("1")
            display_index = c.display_channel - 1 if channels == 2 else 0
            config = dict(fc_hz=c.fc, fs_hz=c.fs, bw_hz=c.bw, ch_mask=c.channel,
                          gain_mode=c.gain_mode, gain_db=c.gain, pkt_samples=BLOCK)
            if c.record_path:
                recording = IqRecorder(c.record_path, config, {"host": c.host, "port": c.port})
            if c.fm_hz is not None:
                try:
                    factory = self.audio_factory
                    if factory is None:
                        from fm_audio import FmAudio
                        factory = FmAudio
                    audio = factory(c.fc, c.fm_hz, self.volume)
                except Exception as exc:
                    raise RuntimeError("FM 오디오 준비 실패: " + str(exc) +
                                       " (설치: python -m pip install scipy sounddevice)") from exc
            self.events.put(("state", "보드 연결 중"))
            link = Sdr(c.host, c.port, DATA_HDR.size + BLOCK * channels * 4, timeout=3)
            if self.stop_event.is_set():
                return
            self.events.put(("state", "수신 설정 중"))
            link.send(CMD_CONFIG, CONFIG.pack(c.fc, c.fs, c.bw, c.channel, GAIN_MODES[c.gain_mode], c.gain, BLOCK))
            link.expect_ack(CMD_CONFIG)
            if self.stop_event.is_set():
                return
            link.send(CMD_START, START.pack(0))
            link.expect_ack(CMD_START)
            started = True
            self.events.put(("state", f"{'RX1+RX2' if channels == 2 else 'RX' + str(c.channel)} 수신 중 · "
                                    f"{c.fc / 1e6:g} MHz · 설정은 요청값 기준"))
            expected = blocks = gaps = received_bytes = previous_bytes = 0
            previous_time = last_data = time.monotonic()
            last_display = 0.0
            while not self.stop_event.is_set():
                if not select.select([link.sock], [], [], 0.2)[0]:
                    if time.monotonic() - last_data > 5:
                        raise TimeoutError("START 후 5초 동안 I/Q 데이터가 없습니다")
                    continue
                kind, _, payload = link.recv()
                if kind == RSP_ACK:
                    link.check_ack(payload, CMD_STOP)
                    ended = True
                    raise RuntimeError("보드에서 연속 수신을 종료했습니다")
                if kind != DATA:
                    raise ValueError("수신 중 예상하지 못한 메시지")
                first = decode_data(payload, channels)
                if recording:
                    recording.write(payload)
                if first != expected:
                    gaps += 1
                    if audio is not None:
                        audio.reset()
                expected = first + BLOCK
                blocks += 1
                received_bytes += BLOCK * channels * 4
                last_data = now = time.monotonic()
                samples = None
                if audio is not None or now - last_display >= DISPLAY_INTERVAL:
                    iq = np.frombuffer(payload, dtype="<i2", offset=DATA_HDR.size).astype(np.float32)
                    iq = iq.reshape(BLOCK, channels, 2)[:, display_index]
                    samples = (iq[:, 0] + 1j * iq[:, 1]) / 2048.0
                if audio is not None:
                    audio.process(samples, self.volume)
                if now - last_display < DISPLAY_INTERVAL:
                    continue
                rate = (received_bytes - previous_bytes) / max(now - previous_time, 1e-6)
                self.publish(Frame(samples, blocks, gaps, rate, now,
                                   audio.status() if audio is not None else ""))
                last_display = previous_time = now
                previous_bytes = received_bytes
        except Exception as exc:
            error = str(exc)
        finally:
            if link is not None:
                try:
                    if started and not ended and error is None:
                        link.send(CMD_STOP)
                        deadline = time.monotonic() + 3
                        while True:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise TimeoutError("STOP 응답 시간 초과")
                            link.sock.settimeout(remaining)
                            kind, _, payload = link.recv()
                            if kind == RSP_ACK:
                                link.check_ack(payload, CMD_STOP)
                                break
                            if kind != DATA:
                                raise ValueError("STOP 대기 중 메시지 오류")
                            decode_data(payload, channels)
                            if recording:
                                recording.write(payload)
                except Exception as exc:
                    if error is None:
                        error = str(exc)
                finally:
                    link.close()
            if audio is not None:
                try:
                    audio.close()
                except Exception as exc:
                    error = error or str(exc)
            if recording:
                try:
                    recording.close(complete=started and error is None, error=error)
                except Exception as exc:
                    error = error or str(exc)
            self.events.put(("done", error))


class LivePlots:
    def __init__(self, figure):
        self.figure = figure
        self.iq_axis, self.fft_axis, self.water_axis = figure.subplots(
            3, 1, gridspec_kw={"height_ratios": [1, 1.3, 1.2]})
        self.i_line, = self.iq_axis.plot([], [], label="I", linewidth=0.8)
        self.q_line, = self.iq_axis.plot([], [], label="Q", linewidth=0.8, alpha=0.8)
        self.fft_line, = self.fft_axis.plot([], [], linewidth=0.9, label="Live")
        self.reference_line, = self.fft_axis.plot([], [], "--", color="gray", linewidth=0.8,
                                                 label="Reference")
        self.image = self.water_axis.imshow(np.zeros((100, 1)), aspect="auto", origin="upper",
                                            cmap="viridis", interpolation="nearest")
        self.iq_axis.set(xlabel="Time (us)", ylabel="I/Q amplitude", title="Live I/Q")
        self.fft_axis.set(xlabel="Frequency (MHz)", ylabel="Magnitude (dB re amplitude 1)",
                          title="Averaged FFT")
        self.water_axis.set(xlabel="Frequency (MHz)", ylabel="History (display frames)",
                            title="Waterfall: newest at top")
        self.water_axis.set_facecolor("#0a1220")
        for axis in (self.iq_axis, self.fft_axis):
            axis.grid(True, alpha=0.3)
            axis.legend(loc="upper right", fontsize=8)
        self.low, self.high = -130, -30
        self.settings = None
        self.average = self.reference = None
        self.scale(self.low, self.high)

    def reset(self, settings, span):
        if not np.isfinite(span) or not settings.fs / BLOCK * 4 <= span <= settings.fs:
            raise ValueError("표시폭은 FFT 4칸 이상, Fs 이하여야 합니다")
        self.settings = settings
        self.span = span
        self.window = np.hanning(BLOCK)
        self.frequency = np.fft.fftshift(np.fft.fftfreq(BLOCK, 1 / settings.fs))
        self.band = np.flatnonzero(np.abs(self.frequency) <= span / 2)
        self.x = (self.frequency + settings.fc) / 1e6
        columns = min(1024, len(self.band))
        self.group_starts = np.linspace(0, len(self.band), columns + 1, dtype=int)[:-1]
        bounds = [(settings.fc - span / 2) / 1e6, (settings.fc + span / 2) / 1e6]
        self.history = np.full((100, columns), np.nan)
        self.image.set_data(self.history)
        self.image.set_extent([*bounds, 100, 0])
        self.fft_axis.set_xlim(*bounds)
        self.water_axis.set_xlim(*bounds)
        self.iq_axis.set_xlim(0, 511 / settings.fs * 1e6)
        self.i_line.set_data([], [])
        self.q_line.set_data([], [])
        self.fft_line.set_data([], [])
        self.reference_line.set_data([], [])
        self.average = self.reference = None

    def scale(self, low, high):
        if not np.isfinite([low, high]).all() or low >= high:
            raise ValueError("표시 최소 dB는 최대 dB보다 작아야 합니다")
        self.low, self.high = low, high
        self.fft_axis.set_ylim(low, high)
        self.image.set_clim(low, high)

    def capture_reference(self):
        if self.average is None:
            return False
        self.reference = self.average.copy()
        self.reference_line.set_data(self.x, 10 * np.log10(np.maximum(self.reference, 1e-24)))
        return True

    def clear_reference(self):
        self.reference = None
        self.reference_line.set_data([], [])

    def update(self, samples, remove_dc):
        shown = samples[:512]
        times = np.arange(len(shown)) / self.settings.fs * 1e6
        self.i_line.set_data(times, shown.real)
        self.q_line.set_data(times, shown.imag)
        amplitude = max(float(np.max(np.abs([shown.real, shown.imag]))) * 1.15, 1e-4)
        self.iq_axis.set_ylim(-amplitude, amplitude)
        values = samples - samples.mean() if remove_dc else samples
        spectrum = np.fft.fftshift(np.fft.fft(values * self.window)) / self.window.sum()
        power = np.abs(spectrum) ** 2
        self.average = power if self.average is None else 0.75 * self.average + 0.25 * power
        db = 10 * np.log10(np.maximum(self.average, 1e-24))
        self.fft_line.set_data(self.x, db)
        self.history[1:] = self.history[:-1].copy()
        self.history[0] = np.maximum.reduceat(db[self.band], self.group_starts)
        self.image.set_data(self.history)
        peak = self.band[np.argmax(db[self.band])]
        info = f"피크 {self.x[peak]:.6f} MHz / {db[peak]:.1f} dB"
        if self.reference is not None:
            reference_db = 10 * np.log10(max(self.reference[peak], 1e-24))
            info += f" · 기준 대비 {db[peak] - reference_db:+.1f} dB"
        return info


class LiveApp:
    def __init__(self, root, host="192.168.10.2", port=5000):
        self.root = root
        root.title("SDR ICD 수신 · 녹화 · 스펙트럼")
        width = max(980, min(1180, root.winfo_screenwidth() - 60))
        height = max(640, min(850, root.winfo_screenheight() - 100))
        root.geometry(f"{width}x{height}")
        root.minsize(980, 640)
        self.worker = self.pending = self.last_frame = None
        self.closing = False
        self.values = {}
        panel = ttk.Frame(root, padding=6)
        panel.pack(fill="x")
        connection = ttk.Frame(panel)
        connection.pack(fill="x", pady=2)
        self.entry(connection, "보드 IP", "host", host, 16)
        self.entry(connection, "포트", "port", str(port), 6)
        ttk.Label(connection, text="채널").pack(side="left", padx=(8, 3))
        self.channel = tk.StringVar(value="RX1")
        ttk.Combobox(connection, textvariable=self.channel, values=("RX1", "RX2", "RX1+RX2"),
                     state="readonly", width=9).pack(side="left")
        self.start_button = ttk.Button(connection, text="시작", command=self.start)
        self.start_button.pack(side="left", padx=(12, 3))
        self.stop_button = ttk.Button(connection, text="중지", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=3)
        self.apply_button = ttk.Button(connection, text="수신 설정 적용", command=self.apply)
        self.apply_button.pack(side="left", padx=3)
        radio = ttk.Frame(panel)
        radio.pack(fill="x", pady=3)
        for label, key, default, width in (
                ("중심 MHz", "fc", "89.1", 10), ("Fs MS/s", "fs", "5", 7),
                ("대역폭 MHz", "bw", "4", 7), ("수동 이득 dB", "gain", "30", 5),
                ("표시폭 MHz", "span", "1", 7)):
            self.entry(radio, label, key, default, width)
        targets = ttk.Frame(panel)
        targets.pack(fill="x", pady=3)
        ttk.Label(targets, text="개발 목표").pack(side="left", padx=(8, 3))
        ttk.Button(targets, text="BW 10 MHz · 2 RX", command=lambda: self.select_profile("rx2-bw10m")).pack(side="left", padx=3)
        ttk.Button(targets, text="BW 10 MHz · 1 RX", command=lambda: self.select_profile("rx1-bw10m")).pack(side="left", padx=3)
        ttk.Label(targets, text="두 모드 모두 102.4 MB/s · RF 통과대역 미검증").pack(side="left", padx=8)
        capture = ttk.Frame(panel)
        capture.pack(fill="x", pady=3)
        ttk.Label(capture, text="이득 모드").pack(side="left", padx=(8, 3))
        self.gain_mode = tk.StringVar(value="manual")
        ttk.Combobox(capture, textvariable=self.gain_mode, values=tuple(GAIN_MODES),
                     state="readonly", width=12).pack(side="left")
        ttk.Label(capture, text="표시/오디오 RX").pack(side="left", padx=(8, 3))
        self.display_channel = tk.StringVar(value="RX1")
        ttk.Combobox(capture, textvariable=self.display_channel, values=("RX1", "RX2"),
                     state="readonly", width=5).pack(side="left")
        self.entry(capture, "녹화 파일", "record", "", 27)
        ttk.Button(capture, text="파일 선택", command=self.choose_recording).pack(side="left", padx=3)
        ttk.Label(capture, text="빈칸=녹화 안 함").pack(side="left", padx=3)
        display = ttk.Frame(panel)
        display.pack(fill="x", pady=3)
        self.remove_dc = tk.BooleanVar(value=False)
        ttk.Checkbutton(display, text="FFT DC 제거", variable=self.remove_dc,
                        command=self.reset_fft).pack(side="left", padx=3)
        ttk.Button(display, text="기준 저장", command=self.capture_reference).pack(side="left", padx=3)
        ttk.Button(display, text="기준 해제", command=self.clear_reference).pack(side="left", padx=3)
        self.entry(display, "최소 dB", "low", "-130", 6)
        self.entry(display, "최대 dB", "high", "-30", 6)
        ttk.Button(display, text="눈금 적용", command=self.apply_scale).pack(side="left", padx=3)
        sound = ttk.Frame(panel)
        sound.pack(fill="x", pady=3)
        self.fm_enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(sound, text="FM 듣기", variable=self.fm_enabled,
                        command=self.toggle_fm).pack(side="left", padx=3)
        self.entry(sound, "FM MHz", "fm", "89.1", 10)
        ttk.Label(sound, text="음량").pack(side="left", padx=(8, 3))
        self.volume = tk.DoubleVar(value=20)
        ttk.Scale(sound, from_=0, to=100, variable=self.volume, length=140,
                  command=self.change_volume).pack(side="left")
        ttk.Label(sound, text="모노 · FM 주파수 변경 후 수신 설정 적용").pack(side="left", padx=8)
        self.audio_status = tk.StringVar(value="FM 듣기: Fs 2.4 MS/s, 48 kHz 오디오")
        ttk.Label(root, textvariable=self.audio_status, padding=(8, 0)).pack(side="bottom", anchor="w")
        footer = ttk.Frame(root, padding=6)
        footer.pack(side="bottom", fill="x")
        self.status = tk.StringVar(value="대기 · 보드 서버를 실행한 뒤 시작을 누르세요")
        self.metrics = tk.StringVar(value="스펙트럼 단위: 파일 진폭 1 기준 dB")
        self.status_label = ttk.Label(footer, textvariable=self.status)
        self.status_label.pack(anchor="w")
        ttk.Label(footer, textvariable=self.metrics).pack(anchor="w")
        self.figure = Figure(figsize=(10, 6))
        self.figure.subplots_adjust(left=0.09, right=0.98, bottom=0.08, top=0.95, hspace=0.75)
        self.plots = LivePlots(self.figure)
        self.canvas = FigureCanvasTkAgg(self.figure, master=root)
        toolbar_frame = ttk.Frame(root)
        toolbar_frame.pack(side="bottom", fill="x")
        self.toolbar = NavigationToolbar2Tk(self.canvas, toolbar_frame, pack_toolbar=False)
        self.toolbar.pack(fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.plots.reset(Settings(host=host, port=port), 1000000)
        self.canvas.draw_idle()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

    def entry(self, parent, label, key, default, width):
        ttk.Label(parent, text=label).pack(side="left", padx=(8, 3))
        self.values[key] = tk.StringVar(value=default)
        ttk.Entry(parent, textvariable=self.values[key], width=width).pack(side="left")

    def read_settings(self):
        def hz(key):
            number = float(self.values[key].get()) * 1e6
            if not np.isfinite(number):
                raise ValueError("주파수에는 유한한 숫자를 입력하세요")
            return round(number)
        settings = Settings(self.values["host"].get().strip(), int(self.values["port"].get()),
                            hz("fc"), hz("fs"), hz("bw"), int(self.values["gain"].get()),
                            {"RX1": 1, "RX2": 2, "RX1+RX2": 3}[self.channel.get()],
                            hz("fm") if self.fm_enabled.get() else None, self.volume.get() / 100,
                            self.gain_mode.get(), self.values["record"].get().strip() or None,
                            1 if self.display_channel.get() == "RX1" else 2)
        settings.validate()
        span = hz("span")
        if not settings.fs / BLOCK * 4 <= span <= settings.fs:
            raise ValueError("표시폭은 FFT 4칸 이상, Fs 이하여야 합니다")
        return settings, span

    def choose_recording(self):
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".cs16",
                                          filetypes=(("Raw CI16", "*.cs16"), ("Complex float32", "*.cf32")))
        if path:
            self.values["record"].set(path)

    def select_profile(self, name):
        profile = RX_PROFILES[name]
        self.channel.set("RX1+RX2" if profile["ch"] == 3 else "RX1")
        for key in ("fs", "bw"):
            self.values[key].set(f"{profile[key] / 1e6:g}")
        self.values["span"].set("10" if "bw10m" in name else f"{profile['bw'] / 1e6:g}")
        self.fm_enabled.set(False)
        self.status.set("목표 설정 선택됨 · 수신 설정 적용을 누르면 적용합니다")

    def toggle_fm(self):
        if self.fm_enabled.get():
            try:
                station = float(self.values["fm"].get())
                if not np.isfinite(station) or station <= 0:
                    raise ValueError("FM 주파수를 확인하세요")
            except ValueError as exc:
                self.fm_enabled.set(False)
                messagebox.showerror("FM 주파수", str(exc), parent=self.root)
                return
            for key, value in (("fc", f"{station + 0.1:.6f}"), ("fs", "2.4"),
                               ("bw", "0.6"), ("span", "0.6")):
                self.values[key].set(value)
        self.apply()

    def change_volume(self, value):
        if self.worker is not None:
            self.worker.volume = float(value) / 100

    def start(self):
        if self.worker is not None or self.closing:
            return
        try:
            settings, span = self.read_settings()
            self.begin(settings, span)
        except ValueError as exc:
            messagebox.showerror("입력 확인", str(exc), parent=self.root)

    def begin(self, settings, span):
        if settings.record_path:
            path = Path(settings.record_path)
            if path.exists() or path.with_suffix(".json").exists():
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                path = path.with_name(f"{path.stem}_{stamp}{path.suffix}")
                settings = replace(settings, record_path=str(path))
                self.values["record"].set(str(path))
        self.plots.reset(settings, span)
        self.toolbar.update()
        self.last_frame = None
        self.status_label.configure(foreground="black")
        self.metrics.set("I/Q 데이터 대기 중")
        self.audio_status.set(f"FM {settings.fm_hz / 1e6:g} MHz · 오디오 준비 중"
                              if settings.fm_hz is not None else "FM 듣기 꺼짐")
        self.worker = Receiver(settings)
        self.worker.start()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.canvas.draw_idle()

    def stop(self):
        self.pending = None
        if self.worker is not None:
            self.status.set("중지 응답 대기 중")
            self.worker.stop()

    def apply(self):
        if self.closing:
            return
        try:
            previous = self.plots.settings
            if self.fm_enabled.get() and previous.fm_hz is not None:
                station = float(self.values["fm"].get())
                if not np.isfinite(station):
                    raise ValueError("FM 주파수를 확인하세요")
                if round(station * 1e6) != previous.fm_hz:
                    self.values["fc"].set(f"{station + 0.1:.6f}")
            settings, span = self.read_settings()
        except ValueError as exc:
            messagebox.showerror("입력 확인", str(exc), parent=self.root)
            return
        if self.worker is None:
            self.begin(settings, span)
        else:
            self.pending = (settings, span)
            self.status.set("기존 수신 중지 후 새 설정 적용 중")
            self.worker.stop()

    def apply_scale(self):
        try:
            self.plots.scale(float(self.values["low"].get()), float(self.values["high"].get()))
            self.canvas.draw_idle()
        except ValueError as exc:
            messagebox.showerror("눈금 확인", str(exc), parent=self.root)

    def reset_fft(self):
        self.plots.reset(self.plots.settings, self.plots.span)
        self.canvas.draw_idle()

    def capture_reference(self):
        if self.plots.capture_reference():
            self.status.set("기준 저장됨 · 같은 설정에서 신호 ON/OFF를 비교하세요")
            self.canvas.draw_idle()

    def clear_reference(self):
        self.plots.clear_reference()
        self.canvas.draw_idle()

    def poll(self):
        if self.worker is not None:
            while True:
                try:
                    kind, text = self.worker.events.get_nowait()
                except queue.Empty:
                    break
                if kind == "state":
                    self.status.set(text)
                elif kind == "done":
                    self.worker = None
                    self.start_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                    if self.closing:
                        self.root.destroy()
                        return
                    if text:
                        self.status.set("오류: " + text)
                        self.status_label.configure(foreground="#b91c1c")
                        self.pending = None
                        self.audio_status.set("수신/오디오 중지됨")
                    elif self.pending is not None:
                        settings, span = self.pending
                        self.pending = None
                        self.begin(settings, span)
                    else:
                        self.status.set("수신 중지됨 · 마지막 화면 유지")
                        self.audio_status.set("오디오 중지됨")
                    break
            if self.worker is not None:
                try:
                    self.last_frame = self.worker.frames.get_nowait()
                    frame = self.last_frame
                    peak = self.plots.update(frame.samples, self.remove_dc.get())
                    self.metrics.set(f"{frame.bytes_per_second / 1e6:.2f} MB/s · "
                                     f"전송 {frame.bytes_per_second / (4e6 * bin(self.worker.settings.channel).count('1')):.2f} MS/s/ch · "
                                     f"{frame.blocks} blocks · gap {frame.gaps} · DMA 유실 미확인 · {peak}")
                    self.audio_status.set(frame.audio_status or "FM 듣기 꺼짐")
                    self.canvas.draw_idle()
                except queue.Empty:
                    if self.last_frame and time.monotonic() - self.last_frame.timestamp > 1:
                        self.metrics.set(f"마지막 데이터 이후 {time.monotonic() - self.last_frame.timestamp:.1f}초")
        self.root.after(100, self.poll)

    def close(self):
        self.closing = True
        self.pending = None
        self.start_button.configure(state="disabled")
        self.apply_button.configure(state="disabled")
        if self.worker is not None:
            self.status.set("수신 정리 후 종료 중")
            self.worker.stop()
        else:
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="SDR 실시간 I/Q, FFT, 워터폴, FM 모노 듣기")
    parser.add_argument("--host", default="192.168.10.2")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    root = tk.Tk()
    LiveApp(root, args.host, args.port)
    root.mainloop()


if __name__ == "__main__":
    main()
