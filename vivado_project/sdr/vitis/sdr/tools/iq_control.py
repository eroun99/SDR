"""PlutoSky TCP control and IQ1 snapshot parsing on port 5001."""
from __future__ import annotations

from dataclasses import dataclass
import socket

import numpy as np

from rf_settings import (
    FS_READBACK_TOLERANCE_HZ,
    RxConfigurationError,
    reply_fields,
    resolve_rx,
    validate_rx,
)


@dataclass(frozen=True)
class Snapshot:
    sequence: int
    fs_hz: int
    bw_hz: int
    lo_hz: int
    iq: np.ndarray

    @property
    def channels(self):
        return self.iq.shape[1] // 2


def read_exact(stream, length: int) -> bytes:
    pieces = []
    remaining = length
    while remaining:
        piece = stream.read(remaining)
        if not piece:
            raise ConnectionError(f'I/Q payload ended {remaining} bytes early')
        pieces.append(piece)
        remaining -= len(piece)
    return b''.join(pieces)


def read_snapshot(stream) -> Snapshot:
    line = stream.readline(257)
    if len(line) > 256 or not line.endswith(b'\n'):
        raise ValueError('Invalid or incomplete I/Q header')
    header = line.decode('ascii').strip()
    if header.startswith('ERR '):
        raise RuntimeError(f'Board rejected IQ: {header}. Download the updated sdr.elf.')
    fields = header.split()
    if not fields or fields[0] != 'IQ1':
        raise ValueError(f'Expected IQ1 header, got {header!r}')
    values = {}
    for field in fields[1:]:
        key, value = field.split('=', 1)
        if key in values:
            raise ValueError(f'Duplicate I/Q header field: {key}')
        values[key] = value
    if values.get('fmt') != 'ci16le' or values.get('gaps') != '1':
        raise ValueError('Unsupported sample format or capture mode')
    if not {'seq', 'fs_hz', 'bw_hz', 'lo_hz', 'samples', 'bytes'} <= values.keys():
        raise ValueError('Missing I/Q metadata')
    sequence, fs, bw, lo, samples, length = (
        int(values[key]) for key in ('seq', 'fs_hz', 'bw_hz', 'lo_hz', 'samples', 'bytes'))
    if not (0 <= sequence <= 0xffffffff and 1 <= samples <= 65536):
        raise ValueError('Invalid sequence or sample count')
    channels = int(values.get('rx_channels', 1))
    if channels not in (1, 2) or length != samples * 4 * channels or fs <= 0 or bw <= 0 or not 70_000_000 <= lo <= 6_000_000_000:
        raise ValueError('Invalid I/Q payload length or RF metadata')
    payload = read_exact(stream, length)
    iq = np.frombuffer(payload, dtype='<i2').reshape(samples, channels * 2).copy()
    return Snapshot(sequence, fs, bw, lo, iq)


class SnapshotClient:
    def __init__(self, host: str, port: int = 5001):
        self.socket = socket.create_connection((host, port), timeout=5)
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.stream = self.socket.makefile('rb')

    def set_lo(self, frequency: int) -> str:
        if not 70_000_000 <= frequency <= 6_000_000_000:
            raise ValueError('LO must be between 70 MHz and 6 GHz')
        self.socket.sendall(f'SET_LO {frequency}\n'.encode('ascii'))
        response = self.stream.readline(257)
        if len(response) > 256 or not response.endswith(b'\n'):
            raise ConnectionError('Incomplete SET_LO reply')
        text = response.decode('ascii').strip()
        if not text.startswith('OK lo_hz='):
            raise RuntimeError(text)
        applied = int(text.split('=', 1)[1])
        if abs(applied - frequency) > 10:
            raise RuntimeError(f'Unexpected LO readback: {applied}')
        return text

    def snapshot(self) -> Snapshot:
        self.socket.sendall(b'IQ\n')
        return read_snapshot(self.stream)

    def status(self):
        self.socket.sendall(b'STATUS\n')
        response = self.stream.readline(513)
        if len(response) > 512 or not response.endswith(b'\n'):
            raise ConnectionError('Incomplete STATUS reply')
        text = response.decode('ascii').strip()
        if not text.startswith('OK '):
            raise RuntimeError(text)
        values = reply_fields(text)
        if not {'fs_hz', 'bw_hz'} <= values.keys():
            raise ValueError(f'Missing STATUS RF settings: {text}')
        self.status_response = text
        self.status_channels = int(values.get('rx_channels', 1))
        return int(values['fs_hz']), int(values['bw_hz'])

    def set_rx(self, fs, bw):
        # SET_RX keeps the board's RX mode: read it rather than assume 1RX.
        if not hasattr(self, 'status_channels'):
            self.status()
        return self._set_profile(f'SET_RX {fs} {bw}', fs, bw, self.status_channels)

    def set_profile(self, channels, bw):
        fs, bw = resolve_rx(bw=bw, channels=channels)
        return self._set_profile(f'SET_RF {channels} {bw}', fs, bw, channels)

    def _set_profile(self, command, fs, bw, channels):
        validate_rx(fs, bw, channels)
        previous_timeout = self.socket.gettimeout()
        self.socket.settimeout(30)  # Internal RF calibrations + strict RX/TX PN tuning.
        try:
            self.socket.sendall((command+'\n').encode('ascii'))
            response = self.stream.readline(513)
        finally:
            self.socket.settimeout(previous_timeout)
        if len(response) > 512 or not response.endswith(b'\n'):
            raise ConnectionError('Incomplete SET_RX reply')
        text = response.decode('ascii').strip()
        if not text.startswith('OK '):
            if not text.startswith('ERR '):
                raise ValueError(f'Invalid SET_RX reply: {text}')
            raise RxConfigurationError(text)
        values = reply_fields(text)
        if not {'fs_hz', 'bw_hz'} <= values.keys():
            raise ValueError(f'Missing SET_RX readback: {text}')
        actual_fs = int(values['fs_hz'])
        actual_bw = int(values['bw_hz'])
        actual_channels = int(values.get('rx_channels', 1))
        validate_rx(actual_fs, actual_bw, actual_channels, readback=True)
        if abs(actual_fs - fs) > FS_READBACK_TOLERANCE_HZ or (actual_bw, actual_channels) != (bw, channels) or values.get('config_ready') != '1':
            raise RuntimeError(f'Unexpected RX settings readback: {text}')
        return text

    def interrupt(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        self.interrupt()
        self.stream.close()
        self.socket.close()
