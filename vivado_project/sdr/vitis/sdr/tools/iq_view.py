"""PlutoSky RX1 TCP snapshot viewer: I/Q waveform, constellation, and FFT."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import queue
import threading
import time

import numpy as np
from iq_control import Snapshot, SnapshotClient
from iq_control import read_exact as read_exact, read_snapshot as read_snapshot
from rf_settings import RxConfigurationError, max_bw, mhz_text, resolve_rx


def spectrum(frame: Snapshot, remove_dc: bool = False, rx=0):
    data = frame.iq[:, rx*2].astype(np.float64) + 1j * frame.iq[:, rx*2+1].astype(np.float64)
    if remove_dc:
        data -= data.mean()
    window = np.hanning(len(data)) if len(data) > 2 else np.ones(len(data))
    amplitude = np.abs(np.fft.fftshift(np.fft.fft(data * window))) / window.sum()
    db = 20 * np.log10(np.maximum(amplitude, 1e-12))
    rf_mhz = (frame.lo_hz + np.fft.fftshift(np.fft.fftfreq(len(data), 1 / frame.fs_hz))) / 1e6
    return rf_mhz, db


class SnapshotWorker(threading.Thread):
    def __init__(self, host, port, fps, initial_lo=None):
        super().__init__(daemon=True)
        self.host, self.port, self.fps = host, port, fps
        self.frames = queue.Queue(maxsize=1)
        self.lo_requests = queue.Queue(maxsize=1)
        self.stop_event = threading.Event()
        self.message = 'Connecting...'
        self.client = None
        self.payload_bytes = 0
        self.started = time.monotonic()
        if initial_lo is not None:
            self.lo_requests.put(initial_lo)

    @staticmethod
    def replace_latest(destination, value):
        try:
            destination.get_nowait()
        except queue.Empty:
            pass
        destination.put_nowait(value)

    def request_lo(self, frequency):
        self.replace_latest(self.lo_requests, frequency)

    def stop(self):
        self.stop_event.set()
        if self.client is not None:
            self.client.interrupt()

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.client = SnapshotClient(self.host, self.port)
                self.message = f'Connected to {self.host}:{self.port}'
                print(self.message, flush=True)
                while not self.stop_event.is_set():
                    cycle = time.monotonic()
                    try:
                        requested = self.lo_requests.get_nowait()
                    except queue.Empty:
                        requested = None
                    if requested is not None:
                        try:
                            self.message = self.client.set_lo(requested)
                            print(self.message, flush=True)
                        except RuntimeError as error:
                            self.message = f'LO change failed: {error}'
                    frame = self.client.snapshot()
                    self.payload_bytes += frame.iq.nbytes
                    self.replace_latest(self.frames, frame)
                    self.stop_event.wait(max(0, 1 / self.fps - (time.monotonic() - cycle)))
            except (OSError, ValueError, RuntimeError, KeyError) as error:
                if not self.stop_event.is_set():
                    self.message = f'{error} | retrying in 2 s'
                    print(self.message, flush=True)
            finally:
                if self.client is not None:
                    self.client.close()
                    self.client = None
            self.stop_event.wait(2)


class SnapshotView:
    def __init__(self, worker=None, demo=False, continuous=False):
        import matplotlib.pyplot as plt
        from matplotlib.widgets import Button, CheckButtons, TextBox, RadioButtons
        self.worker, self.demo, self.continuous = worker, demo, continuous
        self.frame = None
        self.initialized_lo = False
        self.rx_mode = 1
        self.plot_rx = 0
        self.plot_both = False
        self.last_frame_channels = None
        self.legend_mode = None
        self.stats_prefix = ''
        self.figure = plt.figure(figsize=(12, 11 if continuous else 10))
        self.figure.canvas.manager.set_window_title('PlutoSky continuous I/Q' if continuous else 'PlutoSky I/Q snapshots')
        grid = self.figure.add_gridspec(2, 2, height_ratios=(1, 1.35),
            left=.075, right=.97, top=.83, bottom=.36 if continuous else .29, hspace=.52, wspace=.30)
        self.time_axes = self.figure.add_subplot(grid[0, 0])
        self.scatter_axes = self.figure.add_subplot(grid[0, 1])
        self.fft_axes = self.figure.add_subplot(grid[1, :])
        self.plot_grid = grid
        self.spectrum_grid = grid[1, :].subgridspec(2, 1, hspace=.75)
        self.fft_axes2 = self.figure.add_subplot(self.spectrum_grid[1, 0])
        self.fft_axes2.set_visible(False)
        self.figure.suptitle('PlutoSky RX1 | Continuous TCP I/Q | AD9361 internal rate control' if continuous else
                            'PlutoSky RX1 | TCP I/Q snapshots | gaps between blocks', fontsize=15, y=.98)
        self.info = self.figure.text(.075, .925, 'Waiting for I/Q...', fontsize=11)
        self.stats = self.figure.text(.075, .88, '', fontsize=10)
        self.message = self.figure.text(.075, .075, '', fontsize=10)
        self.figure.text(.075, .03,
            'All blocks are received; only the display is throttled. FFT levels are relative ADC counts.' if continuous else
            'FFT levels are relative ADC counts. Snapshot updates do not represent continuous I/Q streaming.',
            fontsize=9, color='#555555')
        self.i_line, = self.time_axes.plot([], [], color='#1671b8', lw=.8, label='I')
        self.q_line, = self.time_axes.plot([], [], color='#e48124', lw=.8, label='Q')
        self.i_line2, = self.time_axes.plot([], [], color='#239653', lw=.8, label='I2', visible=False)
        self.q_line2, = self.time_axes.plot([], [], color='#9955bb', lw=.8, label='Q2', visible=False)
        self.time_axes.set(title='Time waveform (first 2,048 samples)', xlabel='Time (us)', ylabel='ADC counts')
        self.time_axes.legend(loc='upper right', ncol=2, fontsize=8)
        self.points = self.scatter_axes.scatter([], [], s=2, color='#1671b8', alpha=.5)
        self.points2 = self.scatter_axes.scatter([], [], s=2, color='#e48124', alpha=.5, label='RX2', visible=False)
        self.scatter_axes.set(title='I/Q scatter (up to 4,096 points)', xlabel='I (ADC counts)', ylabel='Q (ADC counts)')
        self.fft_line, = self.fft_axes.plot([], [], color='#1671b8', lw=.8)
        self.fft_line2, = self.fft_axes2.plot([], [], color='#e48124', lw=.8, label='RX2', visible=False)
        for axes in (self.fft_axes, self.fft_axes2):
            axes.set(title='Hann FFT', xlabel='RF frequency (MHz)', ylabel='Amplitude (dB re 1 count)')
            axes.ticklabel_format(axis='x', useOffset=False, style='plain')
        for axes in (self.time_axes, self.scatter_axes, self.fft_axes, self.fft_axes2):
            axes.grid(True, alpha=.25)
        self.lo_box = TextBox(self.figure.add_axes([.15, .17, .20, .045]), 'LO (MHz) ', initial='1000')
        self.apply_button = Button(self.figure.add_axes([.38, .17, .13, .045]), 'Apply LO')
        self.dc_toggle = CheckButtons(self.figure.add_axes([.56, .145, .18, .085]), ['Remove DC'], [False])
        self.save_button = Button(self.figure.add_axes([.79, .17, .16, .045]),
                                  'Save block' if continuous else 'Save snapshot')
        self.apply_button.on_clicked(self.change_lo)
        self.lo_box.on_submit(self.change_lo)
        self.dc_toggle.on_clicked(self.redraw)
        self.save_button.on_clicked(self.save)
        self.rx_initialized = False
        if continuous:
            self.rx_notice = self.figure.text(.075, .115, '', fontsize=9, color='#b34c00')
            self.mode_choice = RadioButtons(self.figure.add_axes([.075, .25, .10, .06]), ('1 RX', '2 RX'))
            self.bw_box = TextBox(self.figure.add_axes([.30, .255, .16, .04]), 'RF BW (MHz) ', initial='20')
            self.fs_box = TextBox(self.figure.add_axes([.61, .255, .12, .04]), 'Fs (MSPS) ', initial='25.6')
            self.fs_box.set_active(False)
            self.rx_button = Button(self.figure.add_axes([.79, .255, .16, .04]), 'Apply Fs / BW')
            self.rx_button.on_clicked(self.change_rx)
            self.mode_choice.on_clicked(self.change_mode)
            self.bw_box.on_text_change(self.update_derived_fs)
            self.plot_choice = RadioButtons(self.figure.add_axes([.79, .10, .16, .06]), ('Plot RX1', 'Plot RX2', 'Plot Both'))
            self.plot_choice.on_clicked(self.change_plot_rx)
            self.figure.text(.30, .235, 'Fs = RF BW x 1.28; 1RX max 20 MHz, 2RX max 10 MHz/ch', fontsize=8, color='#555555')
        self.figure.canvas.mpl_connect('close_event', lambda event: self.worker and self.worker.stop())

    def change_lo(self, event=None):
        if self.worker is None:
            return
        try:
            text = self.lo_box.text.strip()
            if len(text) > 32:
                raise ValueError('LO value is too long')
            frequency = Decimal(text) * 1_000_000
            if not frequency.is_finite() or not 70_000_000 <= frequency <= 6_000_000_000:
                raise ValueError('LO must be between 70 and 6000 MHz')
            frequency = int(frequency.to_integral_value())
            self.worker.request_lo(frequency)
            self.message.set_text(f'LO request queued: {frequency} Hz')
        except (InvalidOperation, ValueError) as error:
            self.message.set_text(str(error))
        self.figure.canvas.draw_idle()

    def redraw(self, event=None):
        if self.frame is not None:
            self.draw_frame(self.frame)

    def change_rx(self, event=None):
        if self.worker is None:
            return
        try:
            bw = self.rx_hz(self.bw_box.text)
            fs, bw = resolve_rx(bw=bw, channels=self.rx_mode)
            self.set_rx_box(self.fs_box, fs)
            self.worker.request_profile(self.rx_mode, bw)
            self.message.set_text('Fs/BW request queued; capture will restart with a gap')
        except (InvalidOperation, ValueError) as error:
            self.message.set_text(str(error))
        self.figure.canvas.draw_idle()

    def update_derived_fs(self, text):
        try:
            fs, _ = resolve_rx(bw=self.rx_hz(text), channels=self.rx_mode)
            self.set_rx_box(self.fs_box, fs)
        except (InvalidOperation, ValueError):
            pass

    def change_mode(self, label):
        self.rx_mode = 2 if label == '2 RX' else 1
        try:
            bw = min(self.rx_hz(self.bw_box.text), max_bw(self.rx_mode))
            self.set_rx_box(self.bw_box, bw)
            self.update_derived_fs(self.bw_box.text)
        except (InvalidOperation, ValueError):
            pass

    def change_plot_rx(self, label):
        selected = 1 if label == 'Plot RX2' else 0
        both = label == 'Plot Both'
        if self.frame is not None and self.frame.channels < 2 and (selected == 1 or both):
            events = self.plot_choice.eventson
            self.plot_choice.eventson = False
            self.plot_choice.set_active(2 if self.plot_both else self.plot_rx)
            self.plot_choice.eventson = events
            self.message.set_text('RX2 is unavailable in the current capture session')
            return
        self.plot_rx = selected
        self.plot_both = both
        self.redraw()

    @staticmethod
    def rx_hz(text):
        text = text.strip()
        if len(text) > 32:
            raise ValueError('RX value is too long')
        value = Decimal(text) * 1_000_000
        if not value.is_finite() or value != value.to_integral_value():
            raise ValueError('Use a finite value with integer-Hz precision')
        return int(value)

    @staticmethod
    def set_rx_box(box, hz):
        events = box.eventson
        box.eventson = False
        try:
            box.set_val(mhz_text(hz))
        finally:
            box.eventson = events

    def draw_frame(self, frame):
        self.frame = frame
        if self.last_frame_channels != frame.channels:
            self.last_frame_channels = frame.channels
            self.plot_rx = 0
            self.plot_both = frame.channels == 2
            if self.continuous:
                events = self.plot_choice.eventson
                self.plot_choice.eventson = False
                self.plot_choice.set_active(2 if self.plot_both else 0)
                self.plot_choice.eventson = events
        iq = frame.iq[:, self.plot_rx*2:self.plot_rx*2+2]
        both = self.plot_both and frame.channels == 2
        for artist in (self.i_line2, self.q_line2, self.points2, self.fft_line2):
            artist.set_visible(both)
        if self.continuous and not self.rx_initialized:
            self.rx_initialized = True
            self.rx_mode = frame.channels
            events = self.mode_choice.eventson
            self.mode_choice.eventson = False
            self.mode_choice.set_active(frame.channels - 1)
            self.mode_choice.eventson = events
            for box, value in ((self.fs_box, frame.fs_hz), (self.bw_box, frame.bw_hz)):
                self.set_rx_box(box, value)
        if not self.initialized_lo:
            self.initialized_lo = True
            events = self.lo_box.eventson
            self.lo_box.eventson = False
            self.lo_box.set_val(f'{frame.lo_hz / 1e6:g}')
            self.lo_box.eventson = events
        count = min(2048, len(iq))
        us = np.arange(count) * (1e6 / frame.fs_hz)
        self.i_line.set_data(us, iq[:count, 0])
        self.q_line.set_data(us, iq[:count, 1])
        if both:
            self.i_line2.set_data(us, frame.iq[:count, 2])
            self.q_line2.set_data(us, frame.iq[:count, 3])
        self.time_axes.set_xlim(0, max(float(us[-1]), 1 / frame.fs_hz * 1e6))
        shown_iq = frame.iq if both else iq
        limit = max(1, float(np.max(np.abs(shown_iq.astype(np.int32))))) * 1.12
        self.time_axes.set_ylim(-limit, limit)
        self.points.set_offsets(iq[:4096])
        if both:
            self.points2.set_offsets(frame.iq[:4096, 2:4])
        self.scatter_axes.set_xlim(-limit, limit)
        self.scatter_axes.set_ylim(-limit, limit)
        frequency, db = spectrum(frame, self.dc_toggle.get_status()[0], self.plot_rx)
        self.fft_line.set_data(frequency, db)
        db2 = None
        if both:
            _, db2 = spectrum(frame, self.dc_toggle.get_status()[0], 1)
            self.fft_line2.set_data(frequency, db2)
        self.fft_axes.set_xlim(frequency[0], max(frequency[-1], frequency[0] + 1e-6))
        top = np.ceil(max(float(db.max()), float(db2.max()) if both else float(db.max())) / 10) * 10 + 10
        floor = min(float(db.min()), float(db2.min()) if both else float(db.min()))
        self.fft_axes.set_ylim(max(floor - 5, top - 110), top)
        if both:
            self.fft_axes2.set_xlim(self.fft_axes.get_xlim())
            self.fft_axes2.set_ylim(self.fft_axes.get_ylim())
        shown = 'RX1+RX2' if both else f'RX{self.plot_rx+1}'
        legend_mode = (frame.channels, self.plot_rx, both)
        if self.legend_mode != legend_mode:
            self.legend_mode = legend_mode
            self.plot_grid.set_height_ratios((1, 2.5) if both else (1, 1.35))
            self.time_axes.set_subplotspec(self.plot_grid[0, 0])
            self.scatter_axes.set_subplotspec(self.plot_grid[0, 1])
            self.fft_axes.set_subplotspec(self.spectrum_grid[0, 0] if both else self.plot_grid[1, :])
            self.fft_axes2.set_subplotspec(self.spectrum_grid[1, 0])
            self.fft_axes2.set_visible(both)
            self.fft_axes.set_title(f'RX{self.plot_rx+1} | Hann FFT')
            self.fft_axes2.set_title('RX2 | Hann FFT')
            self.i_line.set_label(f'I{self.plot_rx+1}')
            self.q_line.set_label(f'Q{self.plot_rx+1}')
            self.points.set_label(f'RX{self.plot_rx+1}')
            self.fft_line.set_label(f'RX{self.plot_rx+1}')
            self.time_axes.legend(handles=[self.i_line, self.q_line] + ([self.i_line2,self.q_line2] if both else []), loc='upper right', ncol=2, fontsize=8)
            self.scatter_axes.legend(handles=[self.points] + ([self.points2] if both else []), loc='upper right', fontsize=8)
            self.fft_axes.legend(handles=[self.fft_line], loc='upper right', fontsize=8)
            if both:
                self.fft_axes2.legend(handles=[self.fft_line2], loc='upper right', fontsize=8)
        self.info.set_text(f'{frame.channels}RX (plot {shown})   LO {frame.lo_hz / 1e6:.6f} MHz   Fs {mhz_text(frame.fs_hz)} MSPS/ch'
                           f'   BW span {mhz_text(frame.fs_hz)} MHz'
                           f'   (RF filter {mhz_text(frame.bw_hz)} MHz)')
        self.figure.suptitle(f'PlutoSky {frame.channels}RX | Continuous TCP I/Q' if self.continuous else 'PlutoSky | TCP I/Q snapshots', fontsize=15, y=.98)
        rms = np.sqrt(np.mean(iq.astype(float) ** 2) * 2)
        rms_text = f'{rms:.1f} counts'
        if both:
            rms2 = np.sqrt(np.mean(frame.iq[:,2:4].astype(float) ** 2) * 2)
            rms_text = f'RX1 {rms:.1f} / RX2 {rms2:.1f} counts'
        kind = 'Block' if self.continuous else 'Snapshot'
        self.stats_prefix = (f'{kind} #{frame.sequence}   {len(frame.iq):,} complex samples/ch'
            f'   capture window {len(frame.iq) / frame.fs_hz * 1000:.3f} ms'
            f'   FFT bin {frame.fs_hz / len(frame.iq):g} Hz   RMS {rms_text}')
        self.update_payload_rate(redraw=False)
        if self.demo:
            self.message.set_text('DEMO: synthetic test tone. No board connection.')
            self.message.set_color('#b34c00')
        self.figure.canvas.draw_idle()

    def update_payload_rate(self, redraw=True):
        if not self.stats_prefix:
            return
        rate = ''
        if self.worker:
            if self.continuous:
                value = getattr(self.worker, 'receive_1s_MBps', 0.0)
                rate = f'   PC payload (1 s) {value:.1f} MB/s'
            else:
                value = self.worker.payload_bytes / max(time.monotonic() - self.worker.started, .01) / 1000
                rate = f'   PC payload {value:.1f} kB/s'
        text = self.stats_prefix + rate
        if text != self.stats.get_text():
            self.stats.set_text(text)
            if redraw:
                self.figure.canvas.draw_idle()

    def save(self, event=None):
        if self.frame is None:
            return
        directory = Path.cwd() / 'captures'
        directory.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
        path = directory / f'rx{self.frame.channels}ch_{stamp}_snapshot{self.frame.sequence}.npz'
        np.savez(path, iq=self.frame.iq, fs_hz=self.frame.fs_hz, bw_hz=self.frame.bw_hz,
                 rx_channels=self.frame.channels, channel_order='I1,Q1,I2,Q2' if self.frame.channels == 2 else 'I1,Q1',
                 lo_hz=self.frame.lo_hz, sequence=self.frame.sequence, snapshot_gaps=not self.continuous,
                 capture_mode='continuous_block' if self.continuous else 'snapshot')
        self.message.set_text(f'Saved: {path}')
        print(f'Saved {path}', flush=True)
        self.figure.canvas.draw_idle()

    def update(self, event=None):
        if self.worker is None:
            return
        self.message.set_text(self.worker.message)
        self.message.set_color('#b3261e' if getattr(self.worker, 'failed', False) else 'black')
        if self.continuous:
            self.rx_notice.set_text(getattr(self.worker, 'settings_error', ''))
        try:
            frame = self.worker.frames.get_nowait()
        except queue.Empty:
            self.update_payload_rate()
            return
        self.draw_frame(frame)


def demo_snapshot(lo=1_000_000_000):
    generator = np.random.default_rng(0)
    n, fs = 16384, 25_600_000
    tone = 600 * np.exp(2j * np.pi * 2_000_000 * np.arange(n) / fs)
    tone += generator.normal(0, 15, n) + 1j * generator.normal(0, 15, n)
    return Snapshot(1, fs, 20_000_000, lo, np.column_stack((tone.real, tone.imag)).astype('<i2'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', nargs='?', default='192.168.10.2')
    parser.add_argument('--port', type=int, default=5001)
    parser.add_argument('--fps', type=float, default=5, help='Requested snapshot updates/s (0.2 to 10)')
    parser.add_argument('--lo', type=int, help='Set initial RX LO in integer Hz')
    parser.add_argument('--demo', action='store_true', help='Show a synthetic test tone without connecting')
    parser.add_argument('--preview', type=Path, help='Save a synthetic preview PNG and exit')
    args = parser.parse_args()
    if not .2 <= args.fps <= 10:
        parser.error('--fps must be between 0.2 and 10')
    if args.lo is not None and not 70_000_000 <= args.lo <= 6_000_000_000:
        parser.error('--lo must be between 70000000 and 6000000000 Hz')
    if args.preview:
        import matplotlib
        matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation
    worker = None if args.demo or args.preview else SnapshotWorker(args.host, args.port, args.fps, args.lo)
    view = SnapshotView(worker, demo=worker is None)
    if worker is None:
        view.draw_frame(demo_snapshot(args.lo or 1_000_000_000))
    else:
        worker.start()
        view.animation = FuncAnimation(view.figure, view.update, interval=100, cache_frame_data=False)
    if args.preview:
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        view.figure.savefig(args.preview, dpi=130)
        plt.close(view.figure)
        print(f'Preview saved: {args.preview}')
        return
    try:
        plt.show()
    finally:
        if worker is not None:
            worker.stop()
            worker.join(timeout=2)


if __name__ == '__main__':
    main()
