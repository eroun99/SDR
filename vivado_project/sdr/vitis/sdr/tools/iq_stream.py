"""Receive every continuous CI16LE block; plot only selected blocks at UI rate.

Port 5002 carries IQC1 (1RX) or IQC2 (2RX). Port 5001 controls LO/Fs/BW and STATUS.
GUI mode receives in a separate process and publishes only the latest display
frame through nonblocking shared memory; plotting cannot hold the RX GIL.
Sequence/first_sample are software-assigned descriptor ordinals, not FPGA
sample timestamps. Their continuity plus zero reported faults is necessary
evidence, but is not an independent proof of sample-exact continuity.
"""
from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass
import json
import multiprocessing as mp
from pathlib import Path
import queue
import socket
import struct
import threading
import time

import numpy as np
from iq_control import Snapshot, SnapshotClient
from rf_settings import (
    BW_MAX_HZ,
    BW_MIN_HZ,
    FS_MAX_HZ,
    FS_MIN_HZ,
    RxConfigurationError,
    fs_for_bw,
    reply_fields,
    resolve_rx,
    validate_rx,
)

HEADER = struct.Struct('<4sHHIIIIQQQIIII')
TARGET_FS = 25_600_000
FLAG_DATA = 1
FLAG_END = 0x80000000
FAULTS = {2: 'ADC overflow', 4: 'DMA queue starved', 8: 'DMA timeout',
          16: 'DMA/configuration error', 32: 'DDR ring full / TCP delivery stalled'}


@dataclass(frozen=True)
class Header:
    session: int
    flags: int
    fs: int
    bw: int
    lo: int
    sequence: int
    first_sample: int
    length: int
    samples: int
    overflows: int
    starvation: int

    @property
    def channels(self):
        return 2 if self.flags & 0x100 else 1


def decode_header(data: bytes | bytearray) -> Header:
    magic, version, size, *fields = HEADER.unpack(data)
    if (magic, version) not in ((b'IQC1', 1), (b'IQC2', 2)) or size != HEADER.size:
        raise ValueError('Expected IQC1 v1 or IQC2 v2 continuous firmware on port 5002')
    header = Header(*fields)
    if (magic == b'IQC2') != (header.channels == 2):
        raise ValueError('Channel flag disagrees with stream version')
    validate_rx(header.fs, header.bw, header.channels, readback=True)
    if not 70_000_000 <= header.lo <= 6_000_000_000:
        raise ValueError('Unexpected board LO in continuous stream')
    if header.flags & FLAG_END:
        if header.length or header.samples:
            raise ValueError('Terminal header must have no payload')
        return header
    if header.flags & ~0x100 != FLAG_DATA or not 1 <= header.samples <= 262144 or header.length != header.samples * 4 * header.channels:
        raise ValueError('Invalid continuous I/Q block size or flags')
    return header


def receive_into(connection, destination):
    view = memoryview(destination)
    offset = 0
    while offset < len(view):
        count = connection.recv_into(view[offset:])
        if not count:
            raise ConnectionError(f'Data connection closed ({len(view) - offset} bytes missing)')
        offset += count


class StreamClient:
    def __init__(self, host, port=5002):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
            self.socket.settimeout(5)
            self.socket.connect((host, port))
        except BaseException:
            self.socket.close()
            raise
        self.header_bytes = bytearray(HEADER.size)
        self.payload = bytearray()
        self.session = None
        self.expected_sequence = 0
        self.expected_sample = 0
        self.lo = None
        self.fs = self.bw = None

    def receive(self):
        receive_into(self.socket, self.header_bytes)
        header = decode_header(self.header_bytes)
        if self.session is None:
            self.session, self.lo, self.fs, self.bw = header.session, header.lo, header.fs, header.bw
            self.channels = header.channels
        if (header.session, header.lo, header.fs, header.bw, header.channels) != (self.session, self.lo, self.fs, self.bw, self.channels):
            raise ValueError('Capture session/RF settings changed without a new data connection')
        if header.sequence != self.expected_sequence or header.first_sample != self.expected_sample:
            raise ValueError(f'Block/sample sequence gap: expected {self.expected_sequence}/{self.expected_sample}, '
                             f'got {header.sequence}/{header.first_sample}')
        if header.flags & FLAG_END:
            reason = header.flags & ~(FLAG_END | 0x100)
            raise RuntimeError('Board stopped continuous capture: ' + FAULTS.get(reason, f'fault 0x{reason:x}'))
        if len(self.payload) != header.length:
            self.payload = bytearray(header.length)
        receive_into(self.socket, self.payload)
        self.expected_sequence += 1
        self.expected_sample += header.samples
        # Read the entire payload before reporting a sticky hardware
        # fault so framing can never be mistaken for a successful partial block.
        if header.overflows or header.starvation:
            raise RuntimeError(f'Board continuity fault: ADC overflow={header.overflows}, '
                               f'DMA starvation={header.starvation}')
        return header, self.payload

    def interrupt(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        self.interrupt()
        self.socket.close()


def apply_lo(host, port, frequency):
    # Closing the data connection and its FIN are asynchronous. Wait for the
    # board to release DMA ownership before retuning; do not retune mid-block.
    deadline = time.monotonic() + 3
    while True:
        client = SnapshotClient(host, port)
        try:
            return client.set_lo(frequency)
        except RuntimeError as error:
            if 'status=-16' not in str(error) or time.monotonic() >= deadline:
                raise
        finally:
            client.close()
        time.sleep(.05)


def apply_rx(host, port, fs=None, bw=None, channels=None):
    deadline = time.monotonic() + 3
    while True:
        client = SnapshotClient(host, port)
        try:
            current = client.status() if channels is None or bw is None else None
            selected_channels = channels if channels is not None else client.status_channels
            selected_fs, selected_bw = resolve_rx(fs, bw, current=current, channels=selected_channels)
            response = client.set_profile(selected_channels, selected_bw) if channels is not None else client.set_rx(selected_fs, selected_bw)
            values = reply_fields(response)
            return response, int(values['fs_hz']), int(values['bw_hz'])
        except RxConfigurationError as error:
            if 'status=-16' not in str(error) or time.monotonic() >= deadline:
                raise
        finally:
            client.close()
        time.sleep(.05)


class RecentPayloadRate:
    """I/Q payload bytes completed in (now - 1 second, now]."""
    def __init__(self):
        self._events = deque()
        self._bytes = 0
        self._lock = threading.Lock()

    def _expire(self, now):
        while self._events and self._events[0][0] <= now - 1.0:
            self._bytes -= self._events.popleft()[1]

    def add(self, size, now):
        with self._lock:
            self._events.append((now, size))
            self._bytes += size
            self._expire(now)

    def mbps(self, now=None):
        now = time.perf_counter() if now is None else now
        with self._lock:
            self._expire(now)
            return self._bytes / 1e6


class ContinuousWorker(threading.Thread):
    def __init__(self, host, port=5002, control_port=5001, fps=5, lo=None, seconds=None, fs=None, bw=None, channels=None):
        super().__init__(daemon=True)
        self.host, self.port, self.control_port, self.fps = host, port, control_port, fps
        self.seconds = seconds
        self.frames = queue.Queue(maxsize=1)
        self.lo_requests = queue.Queue(maxsize=1)
        self.rx_requests = queue.Queue(maxsize=1)
        if fs is not None or bw is not None or channels is not None:
            self.rx_requests.put((fs, bw, channels))
        if lo is not None:
            self.lo_requests.put(lo)
        self.stop_event = threading.Event()
        self.client = None
        self.message = 'Connecting continuous I/Q...'
        self.payload_bytes = self.blocks = self.sessions = 0
        self.started = self.ended = 0.0
        self.first_received = self.last_received = 0.0
        self.first_block_bytes = 0
        self.receive_MBps = 0.0
        self._recent_payload = RecentPayloadRate()
        self.failed = False
        self.last_header = None
        self.reports = []
        self.settings_error = ''
        self.initial_fs = fs or (fs_for_bw(bw) if bw is not None else TARGET_FS)
        self.initial_channels = channels or 1

    @property
    def receive_1s_MBps(self):
        return self._recent_payload.mbps()

    def current_channels(self):
        return self.last_header.channels if self.last_header is not None else self.initial_channels

    def request_rx(self, fs, bw):
        # SET_RX keeps the current RX mode, so check BW against that mode.
        validate_rx(fs, bw, self.current_channels())
        if not self.is_alive():
            raise ValueError('Receiver stopped; restart the viewer before applying Fs/BW')
        try:
            self.rx_requests.get_nowait()
        except queue.Empty:
            pass
        self.rx_requests.put_nowait((fs, bw, None))

    def request_profile(self, channels, bw):
        fs, bw = resolve_rx(bw=bw, channels=channels)
        if not self.is_alive():
            raise ValueError('Receiver stopped; restart before applying RX mode/BW')
        try:
            self.rx_requests.get_nowait()
        except queue.Empty:
            pass
        self.rx_requests.put_nowait((fs, bw, channels))

    def request_lo(self, frequency):
        if not self.is_alive():
            raise ValueError('Receiver stopped; restart the viewer before applying LO')
        try:
            self.lo_requests.get_nowait()
        except queue.Empty:
            pass
        self.lo_requests.put_nowait(frequency)

    def stop(self):
        self.stop_event.set()
        if self.client is not None:
            self.client.interrupt()

    def report(self):
        elapsed = max(0, (self.ended or time.perf_counter()) - self.started) if self.started else 0
        return dict(payload_bytes=self.payload_bytes, blocks=self.blocks, sessions=self.sessions,
                    elapsed_seconds=elapsed, payload_MBps=self.payload_bytes / max(elapsed, .001) / 1e6,
                    receive_elapsed_seconds=max(0, self.last_received - self.first_received),
                    receive_MBps=self.receive_MBps,
                    receive_1s_MBps=self.receive_1s_MBps,
                    last_receive_time=self.last_received,
                    target_MBps=(self.last_header.fs * self.last_header.channels if self.last_header else self.initial_fs * self.initial_channels) * 4 / 1e6,
                    failed=self.failed, message=self.message, settings_error=self.settings_error,
                    continuity_evidence='software ordinals and board faults; no FPGA sample timestamp',
                    capture_sessions=self.reports)

    def run(self):
        # Windows Python 3.11's monotonic clock can have 15.625 ms resolution.
        # QPC/perf_counter resolves the 2.56 ms block arrival interval accurately.
        deadline = time.perf_counter() + self.seconds if self.seconds else float('inf')
        self.started = time.perf_counter()
        last_display = last_report = self.started
        interval_bytes = 0
        try:
            while not self.stop_event.is_set() and time.perf_counter() < deadline:
                expected_rx = None
                try:
                    requested_rx = self.rx_requests.get_nowait()
                except queue.Empty:
                    requested_rx = None
                if requested_rx is not None:
                    try:
                        response, selected_fs, selected_bw = apply_rx(self.host, self.control_port, *requested_rx)
                        expected_rx = selected_fs, selected_bw
                        self.settings_error = ''
                        print(response, flush=True)
                    except RxConfigurationError as error:
                        if not error.recoverable or not self.sessions:
                            raise
                        self.settings_error = f'Fs/BW rejected; previous settings restored: {error}'
                        print(self.settings_error, flush=True)
                try:
                    requested = self.lo_requests.get_nowait()
                except queue.Empty:
                    requested = None
                if requested is not None:
                    print(apply_lo(self.host, self.control_port, requested), flush=True)
                self.client = StreamClient(self.host, self.port)
                self.sessions += 1
                self.message = f'Continuous RX connected to {self.host}:{self.port}'
                print(self.message, flush=True)
                self.reports.append(dict(pc_session=self.sessions, intentional_gap_for_retune=self.sessions > 1))
                while not self.stop_event.is_set() and time.perf_counter() < deadline:
                    if not self.lo_requests.empty() or not self.rx_requests.empty():
                        self.message = 'Retuning: closing capture session; new session will have a gap'
                        break
                    header, payload = self.client.receive()
                    self.last_header = header
                    if requested is not None and abs(header.lo - requested) > 10:
                        raise RuntimeError(f'LO readback mismatch: requested {requested}, got {header.lo}')
                    if expected_rx is not None and ((header.fs, header.bw) != expected_rx or
                           requested_rx[2] is not None and header.channels != requested_rx[2]):
                        raise RuntimeError(f'Fs/BW readback mismatch: requested {expected_rx}, got {(header.fs, header.bw)}')
                    self.payload_bytes += len(payload)
                    interval_bytes += len(payload)
                    self.blocks += 1
                    current = time.perf_counter()
                    self._recent_payload.add(len(payload), current)
                    if not self.first_received:
                        self.first_received = current
                        self.first_block_bytes = self.payload_bytes
                        last_report, interval_bytes = current, 0
                    self.last_received = current
                    duration = current - self.first_received
                    self.receive_MBps = ((self.payload_bytes - self.first_block_bytes) / duration / 1e6
                                         if duration > 0 else 0.0)
                    if current - last_display >= 1 / self.fps:
                        iq = np.frombuffer(payload, dtype='<i2').reshape(header.samples, header.channels * 2).copy()
                        frame = Snapshot(header.sequence, header.fs, header.bw, header.lo, iq)
                        try:
                            self.frames.get_nowait()
                        except queue.Empty:
                            pass
                        self.frames.put_nowait(frame)
                        last_display = current
                    if current - last_report >= 1:
                        mbps = interval_bytes / (current - last_report) / 1e6
                        self.message = f'RX {mbps:.2f} MB/s / target {header.fs * 4 * header.channels / 1e6:.2f} | {header.channels}RX | session {header.session} | '
                        self.message += f'block {header.sequence} | reported overflow=0 starvation=0'
                        print(self.message, flush=True)
                        interval_bytes = 0
                        last_report = current
                    self.reports[-1].update(board_session=header.session, fs_hz=header.fs, bw_hz=header.bw, rx_channels=header.channels,
                                             lo_hz=header.lo, last_sequence=header.sequence,
                                             received_samples=self.client.expected_sample,
                                             reported_overflows=header.overflows, reported_starvation=header.starvation)
                self.client.close()
                self.client = None
        except (OSError, ValueError, RuntimeError) as error:
            if not self.stop_event.is_set():
                self.failed = True
                self.message = f'STOPPED: {error}'
                print(self.message, flush=True)
        finally:
            if self.client is not None:
                self.client.close()
                self.client = None
            self.ended = time.perf_counter()
            if not self.failed:
                self.message = 'Receiver stopped; data connection closed'
            print(json.dumps(self.report(), ensure_ascii=False), flush=True)


class SharedDisplayFrames:
    """One replaceable display frame, with no pipe/queue feeder to block on.

    Both sides hold the lock only while copying a frame, never while plotting.
    The receiver uses a nonblocking lock and can skip a display update.
    """
    def __init__(self, context):
        self._lock = context.Lock()
        self._data = context.RawArray('b', 262144 * 4)
        self._meta = context.RawArray('Q', 6)  # seq, Fs, BW, LO, samples/channel, channels
        self._generation = context.RawValue('Q', 0)
        self._seen = 0

    def put_nowait(self, frame):
        if frame.iq.nbytes > len(self._data):
            raise ValueError('Display frame exceeds shared memory capacity')
        if not self._lock.acquire(block=False):
            raise queue.Full
        try:
            target = np.frombuffer(self._data, dtype='<i2', count=frame.iq.size)
            np.copyto(target, frame.iq.reshape(-1))
            self._meta[:] = (frame.sequence, frame.fs_hz, frame.bw_hz, frame.lo_hz, len(frame.iq), frame.channels)
            self._generation.value += 1
        finally:
            self._lock.release()

    def get_nowait(self):
        if not self._lock.acquire(block=False):
            raise queue.Empty
        try:
            generation = self._generation.value
            if generation == self._seen:
                raise queue.Empty
            sequence, fs, bw, lo, samples, channels = self._meta[:]
            iq = np.frombuffer(self._data, dtype='<i2', count=samples * channels * 2).reshape(samples, channels * 2).copy()
            self._seen = generation
            return Snapshot(sequence, fs, bw, lo, iq)
        finally:
            self._lock.release()


def _receiver_process(host, port, control_port, fps, lo, seconds,
                      frames, status, stop_event, lo_request, final_reports, rx_request=None, fs=None, bw=None, channels=None):
    """Receive outside the plotting interpreter/GIL; never wait for the GUI.

    Display publication is deliberately bounded and best effort. Only the display
    is skipped when busy; the worker continues consuming every TCP byte.
    Status is small shared memory, not a pipe that a paused GUI could fill.
    """
    worker = ContinuousWorker(host, port, control_port, fps, lo, seconds, fs, bw, channels)

    def publish():
        report = worker.report()
        report.pop('capture_sessions')
        report['message'] = report['message'][:1024]
        report['started'] = worker.started
        report['last_header'] = worker.last_header.__dict__ if worker.last_header is not None else None
        lock = status.get_lock()
        if lock.acquire(block=False):
            try:
                status.value = json.dumps(report).encode('ascii')
            finally:
                lock.release()

    worker.start()
    try:
        while worker.is_alive() and not stop_event.is_set():
            with lo_request.get_lock():
                requested, lo_request.value = lo_request.value, 0
            if requested:
                worker.request_lo(requested)
            if rx_request is not None:
                with rx_request.get_lock():
                    requested_rx = tuple(rx_request[:])
                    rx_request[:] = (0, 0, 0)
                if requested_rx[0]:
                    if requested_rx[2]:
                        worker.request_profile(requested_rx[2], requested_rx[1])
                    else:
                        worker.request_rx(*requested_rx[:2])
            try:
                frame = worker.frames.get(timeout=.02)
            except queue.Empty:
                frame = None
            if frame is not None:
                try:
                    frames.put_nowait(frame)
                except queue.Full:
                    pass
            publish()
    except BaseException as error:
        worker.failed = True
        worker.message = f'STOPPED: receiver process: {error}'
    finally:
        worker.stop()
        worker.join(timeout=6)
        publish()
        final_reports.put(worker.report())


class ProcessReceiver:
    """SnapshotView adapter for an independent Windows-spawned RX process."""
    def __init__(self, host, port=5002, control_port=5001, fps=5, lo=None, seconds=None, fs=None, bw=None, channels=None):
        context = mp.get_context('spawn')
        self.frames = SharedDisplayFrames(context)
        self._status = context.Array('c', 8192)
        self._stop = context.Event()
        self._lo_request = context.Value('q', 0)
        self._rx_request = context.Array('q', [0, 0, 0])
        self._final_reports = context.Queue(maxsize=1)
        self._final_report = None
        self._cached = {}
        self.payload_bytes = self.blocks = self.sessions = 0
        self.receive_MBps = 0.0
        self.receive_1s_MBps = 0.0
        self.started = time.perf_counter()
        self.failed = False
        self.settings_error = ''
        self.last_header = None
        self.initial_channels = channels or 1
        self._message = 'Starting independent I/Q receiver process...'
        self.process = context.Process(target=_receiver_process,
            args=(host, port, control_port, fps, lo, seconds, self.frames,
                  self._status, self._stop, self._lo_request, self._final_reports, self._rx_request, fs, bw, channels),
            name='PlutoSky-IQ-receiver', daemon=True)

    @property
    def ident(self):
        return self.process.pid

    def start(self):
        self.process.start()

    def is_alive(self):
        return self.process.is_alive()

    def refresh(self):
        raw = b''
        lock = self._status.get_lock()
        if lock.acquire(block=False):
            try:
                raw = self._status.value
            finally:
                lock.release()
        if raw:
            self._cached = json.loads(raw)
            self.payload_bytes = self._cached['payload_bytes']
            self.blocks = self._cached['blocks']
            self.sessions = self._cached['sessions']
            self.receive_MBps = self._cached['receive_MBps']
            self.receive_1s_MBps = self._cached.get('receive_1s_MBps', 0.0)
            self.started = self._cached['started']
            self.failed = self._cached['failed']
            self._message = self._cached['message']
            self.settings_error = self._cached.get('settings_error', '')
            header = self._cached.get('last_header')
            self.last_header = Header(**header) if header is not None else None
        if self._final_report is None:
            try:
                self._final_report = self._final_reports.get_nowait()
            except queue.Empty:
                pass
        if self._final_report is not None:
            self.payload_bytes = self._final_report['payload_bytes']
            self.blocks = self._final_report['blocks']
            self.sessions = self._final_report['sessions']
            self.receive_MBps = self._final_report['receive_MBps']
            self.receive_1s_MBps = self._final_report.get('receive_1s_MBps', 0.0)
            self.failed = self._final_report['failed']
            self._message = self._final_report['message']
            self.settings_error = self._final_report.get('settings_error', '')
        latest = self._final_report or self._cached
        if time.perf_counter() - latest.get('last_receive_time', 0.0) >= 1.0:
            self.receive_1s_MBps = 0.0
        if self.ident is not None and not self.is_alive() and self.process.exitcode:
            self.failed = True
            self._message = f'STOPPED: receiver process exited with code {self.process.exitcode}'

    @property
    def message(self):
        self.refresh()
        return self._message

    def request_lo(self, frequency):
        self.refresh()
        if not self.is_alive() or self._stop.is_set() or self.failed or self._final_report is not None:
            raise ValueError('Receiver stopped; restart the viewer before applying LO')
        with self._lo_request.get_lock():
            self._lo_request.value = frequency

    def stop(self):
        self._stop.set()

    def current_channels(self):
        self.refresh()
        return self.last_header.channels if self.last_header is not None else self.initial_channels

    def request_rx(self, fs, bw):
        validate_rx(fs, bw, self.current_channels())
        if not self.is_alive() or self._stop.is_set() or self.failed or self._final_report is not None:
            raise ValueError('Receiver stopped; restart the viewer before applying Fs/BW')
        with self._rx_request.get_lock():
            self._rx_request[:] = (fs, bw, 0)

    def request_profile(self, channels, bw):
        fs, bw = resolve_rx(bw=bw, channels=channels)
        self.refresh()
        if not self.is_alive() or self._stop.is_set() or self.failed or self._final_report is not None:
            raise ValueError('Receiver stopped; restart before applying RX mode/BW')
        with self._rx_request.get_lock():
            self._rx_request[:] = (fs, bw, channels)

    def join(self, timeout=None):
        # Drain the final report while joining so even a large session history
        # cannot leave a multiprocessing queue feeder waiting for the GUI.
        deadline = time.monotonic() + timeout if timeout is not None else float('inf')
        while self.is_alive() and time.monotonic() < deadline:
            self.process.join(timeout=min(.05, max(0, deadline - time.monotonic())))
            self.refresh()
        self.refresh()

    def report(self):
        self.refresh()
        result = dict(self._final_report or self._cached)
        result.update(failed=self.failed, message=self._message,
                      receiver_backend='separate_process',
                      final_report_received=self._final_report is not None)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', nargs='?', default='192.168.10.2')
    parser.add_argument('--port', type=int, default=5002)
    parser.add_argument('--control-port', type=int, default=5001)
    parser.add_argument('--lo', type=int, help='Initial LO in Hz; omit to preserve current board LO')
    parser.add_argument('--fs', type=int, help='Optional Fs in Hz; must match BW * 1.28')
    parser.add_argument('--bw', type=int, help='RF BW Hz/channel; Fs follows BW * 1.28 (minimum BW 2 MHz)')
    parser.add_argument('--channels', type=int, choices=(1, 2), help='1RX BW<=20 MHz; 2RX BW<=10 MHz/channel')
    parser.add_argument('--fps', type=float, default=5, help='Display updates/s; all blocks are received')
    parser.add_argument('--seconds', type=float, help='Stop after this many seconds')
    parser.add_argument('--no-gui', action='store_true', help='Receive/measure without plotting')
    parser.add_argument('--report', type=Path, help='Save PC receipt statistics as JSON')
    args = parser.parse_args()
    if not .2 <= args.fps <= 20 or args.seconds is not None and args.seconds <= 0:
        parser.error('--fps must be 0.2..20 and --seconds must be positive')
    if args.lo is not None and not 70_000_000 <= args.lo <= 6_000_000_000:
        parser.error('--lo must be 70000000..6000000000 Hz')
    if args.fs is not None and not FS_MIN_HZ <= args.fs <= FS_MAX_HZ:
        parser.error('--fs must be 2560000..25600000 Hz')
    if args.bw is not None and not BW_MIN_HZ <= args.bw <= BW_MAX_HZ:
        parser.error('--bw must be 2000000..20000000 Hz; 2RX max 10000000 Hz/channel')
    if args.fs is not None or args.bw is not None:
        try:
            args.fs, args.bw = resolve_rx(args.fs, args.bw, channels=args.channels or 1)
        except ValueError as error:
            parser.error(str(error))
    receiver_class = ContinuousWorker if args.no_gui else ProcessReceiver
    worker = receiver_class(args.host, args.port, args.control_port, args.fps, args.lo, args.seconds, args.fs, args.bw, args.channels)
    try:
        if args.no_gui:
            worker.start()
            while worker.is_alive():
                worker.join(timeout=.25)
        else:
            import matplotlib.pyplot as plt
            from matplotlib.animation import FuncAnimation
            from iq_view import SnapshotView
            view = SnapshotView(worker, continuous=True)
            worker.start()
            view.animation = FuncAnimation(view.figure, view.update, interval=100, cache_frame_data=False)
            plt.show()
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop()
        if worker.ident is not None:
            worker.join(timeout=6)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(worker.report(), indent=2, ensure_ascii=False), encoding='utf-8')
    return 1 if worker.failed else 0


if __name__ == '__main__':
    mp.freeze_support()
    raise SystemExit(main())
