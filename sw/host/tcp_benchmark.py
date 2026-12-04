"""Receive raw precomputed bytes from tcp_source; not an SDR/IQ measurement."""
import argparse
import json
import math
from pathlib import Path
import socket
import time


def measure(host, port, seconds):
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("seconds must be positive and finite")
    total = 0
    elapsed = 0.0
    error = None
    complete = False
    buffer = bytearray(1024 * 1024)
    try:
        with socket.create_connection((host, port), timeout=5) as connection:
            start = previous = time.perf_counter()
            previous_bytes = 0
            try:
                while True:
                    remaining = seconds - (time.perf_counter() - start)
                    if remaining <= 0:
                        complete = total > 0
                        break
                    connection.settimeout(min(5, remaining))
                    try:
                        count = connection.recv_into(buffer)
                    except socket.timeout:
                        if time.perf_counter() - start >= seconds and total:
                            complete = True
                            break
                        raise
                    if count == 0:
                        raise RuntimeError("Source disconnected before requested duration")
                    total += count
                    now = time.perf_counter()
                    if now - previous >= 1:
                        print(f"TCP only: {(total - previous_bytes) / (now - previous) / 1e6:.2f} MB/s", flush=True)
                        previous, previous_bytes = now, total
            finally:
                elapsed = time.perf_counter() - start
    except (OSError, RuntimeError) as exc:
        error = str(exc)
    rate = total / elapsed if elapsed > 0 else 0
    return dict(evidence="Precomputed memory-to-TCP bytes only; no ADC/IIO/IQ validation",
                host=host, port=port, requested_seconds=seconds, receive_seconds=elapsed,
                received_bytes=total, MBps=rate / 1e6, Mbps=rate * 8 / 1e6,
                complete=complete, error=error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="192.168.10.2")
    parser.add_argument("--port", type=int, default=5001)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--out", default="benchmark-tcp-only.json")
    args = parser.parse_args()
    if not 0 < args.port < 65536 or not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("port must be 1..65535 and seconds positive and finite")
    result = measure(args.host, args.port, args.seconds)
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"TCP only average: {result['MBps']:.2f} MB/s ({result['Mbps']:.2f} Mb/s) "
          f"complete={result['complete']} error={result['error']}")
    return 0 if result["complete"] and result["error"] is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
