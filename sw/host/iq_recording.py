"""ICD CI16 recordings with explicit provenance and bounded memory use."""
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from sdr_client import DATA_HDR


def parse_data(payload, channels, count):
    if len(payload) < DATA_HDR.size:
        raise ValueError("DATA 헤더 길이 부족")
    first, actual_channels, fmt, actual_count = DATA_HDR.unpack_from(payload)
    if (actual_channels != channels or fmt != 1 or actual_count != count or
            len(payload) != DATA_HDR.size + count * channels * 4):
        raise ValueError("DATA 채널/형식/샘플 수/길이 오류")
    return first


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


class IqRecorder:
    def __init__(self, path, config, source=None):
        self.path = Path(path)
        if self.path.suffix.lower() not in (".cs16", ".cf32"):
            raise ValueError("Recording extension must be .cs16 or .cf32")
        self.sidecar = self.path.with_suffix(".json")
        if self.sidecar.exists():
            raise FileExistsError(self.sidecar)
        self.channels = [i + 1 for i in range(2) if config["ch_mask"] & (1 << i)]
        self.count = config["pkt_samples"]
        self.started = time.monotonic()
        self.file = self.path.open("xb")
        self.expected = self.blocks = self.samples = self.gaps = 0
        self.metadata = {
            "schema": "sdr-iq-v1", "data_file": self.path.name,
            "format": "ci16_le" if self.path.suffix.lower() == ".cs16" else "cf32_le",
            "layout": "sample,channel,I/Q", "channels": self.channels,
            "amplitude_divisor": 2048 if self.path.suffix.lower() == ".cf32" else 1,
            "started_utc": datetime.now(timezone.utc).isoformat(),
            "requested": dict(config), "applied": None,
            "applied_note": "ICD v1 has no readback message; verify board APPLIED logs",
            "source": source, "hardware_loss": "unknown: first_sample is a software counter",
            "discontinuities": [], "complete": False,
        }
        try:
            self.checkpoint()
        except BaseException:
            self.file.close()
            raise

    def checkpoint(self):
        self.metadata.update(blocks=self.blocks, samples_per_channel=self.samples,
                             gap_events=self.gaps, data_bytes=self.file.tell(),
                             elapsed_seconds=time.monotonic() - self.started)
        write_json(self.sidecar, self.metadata)

    def write(self, payload):
        first = parse_data(payload, len(self.channels), self.count)
        if first != self.expected:
            self.gaps += 1
            if len(self.metadata["discontinuities"]) < 1000:
                self.metadata["discontinuities"].append({"file_sample": self.samples,
                                                        "expected": self.expected, "received": first})
        raw = memoryview(payload)[DATA_HDR.size:]
        if self.path.suffix.lower() == ".cs16":
            self.file.write(raw)
        else:
            import numpy as np
            iq = np.frombuffer(raw, dtype="<i2").astype(np.float32)
            z = (iq[0::2] + 1j * iq[1::2]) / 2048.0
            self.file.write(z.astype("<c8").tobytes())
        self.expected = first + self.count
        self.blocks += 1
        self.samples += self.count

    def close(self, complete=False, error=None):
        if self.file.closed:
            return
        try:
            self.metadata.update(complete=bool(complete), error=error)
            self.file.flush()
            self.checkpoint()
        finally:
            self.file.close()


class IqRecording:
    def __init__(self, path):
        self.path = Path(path)
        self.metadata = json.loads(self.path.with_suffix(".json").read_text(encoding="utf-8"))
        m = self.metadata
        if (m.get("schema") != "sdr-iq-v1" or m.get("format") not in ("ci16_le", "cf32_le") or
                m.get("channels") not in ([1], [2], [1, 2])):
            raise ValueError("Unsupported I/Q metadata")
        self.channels = m["channels"]
        self.config = m["applied"] or m["requested"]
        if not self.config["fs_hz"] > 0:
            raise ValueError("Invalid sample rate")
        self.stride = len(self.channels) * (4 if m["format"] == "ci16_le" else 8)
        size = self.path.stat().st_size
        if size % self.stride:
            raise ValueError("Recording ends in a partial sample")
        if size != m["data_bytes"] or size // self.stride != m["samples_per_channel"]:
            raise ValueError("Recording size does not match metadata (interrupted write or wrong file)")
        self.samples = size // self.stride

    def chunks(self, channel=1, count=65536):
        import numpy as np
        if channel not in self.channels or count <= 0:
            raise ValueError("Requested RX channel is absent or chunk size is invalid")
        index = self.channels.index(channel)
        with self.path.open("rb") as file:
            while raw := file.read(count * self.stride):
                if self.metadata["format"] == "ci16_le":
                    iq = np.frombuffer(raw, dtype="<i2").reshape(-1, len(self.channels), 2)
                    yield (iq[:, index, 0].astype(np.float32) +
                           1j * iq[:, index, 1].astype(np.float32)) / 2048.0
                else:
                    yield np.frombuffer(raw, dtype="<c8").reshape(-1, len(self.channels))[:, index].copy()
