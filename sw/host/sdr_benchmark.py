#!/usr/bin/env python3
"""Measure the ICD receive path; never infer DMA loss from software counters."""
import argparse
import contextlib
import io
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace

from iq_recording import write_json
from sdr_client import Sdr, CONFIG, CMD_CONFIG, receive_stream, RX_PROFILES


def measure(host, port, fc, fs, mask, seconds, packet_samples=65536,
            rf_bw_hz=None, rate_tolerance=0.05):
    channels = bin(mask).count("1")
    wire_rate = fs * (4 * channels + 32 / packet_samples)
    row = dict(fs_hz=fs, ch_mask=mask, channels=channels,
               rf_bw_hz=rf_bw_hz if rf_bw_hz is not None else min(56000000, int(fs * 0.8)),
               required_iq_MBps=fs * channels * 4 / 1e6,
               required_icd_Mbps=wire_rate * 8 / 1e6, transport_pass=False)
    if not 0 < row["rf_bw_hz"] <= min(56000000, fs) or not 0 < rate_tolerance < 1:
        row["error"] = "Invalid RF bandwidth or rate tolerance"
        return row
    if wire_rate * 8 >= 1e9:
        row["error"] = "Exceeds 1GbE before TCP/Ethernet overhead; skipped"
        return row
    link = None
    try:
        with tempfile.TemporaryDirectory(prefix="sdr-bench-") as temp:
            report = Path(temp) / "report.json"
            args = SimpleNamespace(host=host, port=port, fc=fc, fs=fs, bw=row["rf_bw_hz"], ch=mask,
                                   gain_mode="manual", gain=30, block=packet_samples, blocks=0,
                                   seconds=seconds, out=None, report_json=str(report))
            try:
                link = Sdr(host, port, timeout=5)
                with contextlib.redirect_stdout(io.StringIO()):
                    link.send(CMD_CONFIG, CONFIG.pack(fc, fs, args.bw, mask, 0, 30, packet_samples))
                    link.expect_ack(CMD_CONFIG)
                    receive_stream(link, args)
            finally:
                if report.exists():
                    row.update(json.loads(report.read_text(encoding="utf-8")))
        row["rate_ratio_to_requested"] = row["samples_per_second_per_channel"] / fs
        row["transport_pass"] = bool(row["complete"] and row["stop_ack"] and not row["gap_events"] and
                                      row["receive_seconds"] >= seconds * 0.95 and
                                      1 - rate_tolerance <= row["rate_ratio_to_requested"] <= 1 + rate_tolerance)
    except (OSError, ValueError, RuntimeError) as exc:
        row["error"] = str(exc)
    finally:
        if link:
            link.close()
    return row


def main():
    ap = argparse.ArgumentParser(description="ICD TCP 수신 처리량 측정 (RF 통과대역/DMA 무손실 시험은 별도)")
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--fc", type=int, default=89100000)
    ap.add_argument("--profile", choices=RX_PROFILES, help="목표 1개만 시험 (--rates/--channels와 함께 사용 불가)")
    ap.add_argument("--rates", help="MS/s 목록 (기본 2.4,5,10,15.36,20,25,30.72)")
    ap.add_argument("--channels", help="채널 마스크 목록 (1,2,3; 기본 1,3)")
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--rate-tolerance", type=float, default=0.05, help="요청 Fs 대비 허용 상대 오차 (기본 0.05, 엄격 시험 0.01)")
    ap.add_argument("--bw", type=int, help="시험 RF 필터 BW Hz (프리셋 값보다 우선)")
    ap.add_argument("--out", default="benchmark.json")
    args = ap.parse_args()
    if args.profile:
        if args.rates is not None or args.channels is not None:
            ap.error("--profile은 --rates/--channels와 함께 사용할 수 없습니다")
        profile = RX_PROFILES[args.profile]
        args.rates, args.channels = str(profile["fs"] / 1e6), str(profile["ch"])
        if args.bw is None:
            args.bw = profile["bw"]
    else:
        args.rates = args.rates if args.rates is not None else "2.4,5,10,15.36,20,25,30.72"
        args.channels = args.channels if args.channels is not None else "1,3"
    try:
        values = [float(x) * 1e6 for x in args.rates.split(",")]
        if not values or not all(math.isfinite(x) and 0 < x <= 61440000 for x in values):
            raise ValueError()
        rates = sorted(set(round(x) for x in values))
        masks = list(dict.fromkeys(int(x) for x in args.channels.split(",")))
        if not masks or any(x not in (1, 2, 3) for x in masks):
            raise ValueError()
        if (not math.isfinite(args.seconds) or args.seconds <= 0 or not 0 < args.port < 65536 or
                not math.isfinite(args.rate_tolerance) or not 0 < args.rate_tolerance < 1 or
                (args.bw is not None and not 0 < args.bw <= min(56000000, min(rates))) or
                not 0 < args.fc < 2**63):
            raise ValueError()
    except ValueError:
        ap.error("rates=0~61.44 MS/s (0 제외), channels=1/2/3, seconds>0, port=1~65535, fc>0")
    result = dict(endpoint=dict(host=args.host, port=args.port), seconds_per_test=args.seconds,
                  evidence="ICD transport only; source identity and applied sample rate unverified",
                  criterion=f">=95% duration, rate +/-{args.rate_tolerance:g}, valid protocol, no software gaps, STOP ACK",
                  hardware_loss="unknown; requires hardware counter/overflow evidence",
                  rows=[], max_tested_transport_pass={})
    print("Mask   Fs(MS/s)   RF BW(MHz)   IQ(MB/s)   Result")
    for mask in masks:
        for fs in rates:
            row = measure(args.host, args.port, args.fc, fs, mask, args.seconds,
                          rf_bw_hz=args.bw, rate_tolerance=args.rate_tolerance)
            result["rows"].append(row)
            if row["transport_pass"]:
                result["max_tested_transport_pass"][str(mask)] = dict(fs_hz=fs, requested_rf_bw_hz=row["rf_bw_hz"])
            write_json(args.out, result)
            print(f"{mask:4d} {fs/1e6:10.2f} {row['rf_bw_hz']/1e6:12.2f} "
                  f"{row.get('iq_bytes_per_second', 0)/1e6:10.2f}   "
                  f"{'PASS' if row['transport_pass'] else 'FAIL'} {row.get('error') or ''}", flush=True)
    return 0 if any(row["transport_pass"] for row in result["rows"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
