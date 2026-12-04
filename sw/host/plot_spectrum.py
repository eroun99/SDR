#!/usr/bin/env python3
""".cf32 파일의 I/Q 시간 파형과 FFT를 PNG로 저장한다.

예) python plot_spectrum.py C:\\sdr\\fm.cf32 --fs 3e6 --lo 98e6
    python plot_spectrum.py C:\\sdr\\loop.cf32 --fs 10e6 --ch 2      (2채널 파일)
"""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="CF32 I/Q waveform and FFT")
    ap.add_argument("file")
    ap.add_argument("--fs", type=float, required=True, help="샘플레이트 (Hz)")
    ap.add_argument("--lo", type=float, default=0.0, help="LO (Hz), x 축을 절대 주파수로 표시")
    ap.add_argument("--ch", type=int, default=1, choices=(1, 2), help="파일 안 채널 수")
    ap.add_argument("--nfft", type=int, default=65536)
    ap.add_argument("--time-samples", type=int, default=1000, help="시간 파형에 표시할 샘플 수")
    ap.add_argument("--remove-dc", action="store_true", help="FFT 계산 전에 복소 평균 제거")
    ap.add_argument("--out", help="PNG 파일 (기본: 입력 파일명 + .png)")
    args = ap.parse_args()

    if (not np.isfinite(args.fs) or args.fs <= 0 or not np.isfinite(args.lo) or
            args.nfft < 4 or args.time_samples < 2):
        ap.error("fs는 양수, lo는 유한값, nfft는 4 이상, time-samples는 2 이상이어야 합니다")
    try:
        size = Path(args.file).stat().st_size
        if size % (8 * args.ch):
            ap.error("파일 크기가 complex64 채널 배열과 맞지 않습니다")
        x = np.fromfile(args.file, dtype="<c8").reshape(-1, args.ch)
    except OSError as error:
        ap.error(str(error))
    if len(x) < 4 or not np.isfinite(x).all():
        ap.error("유한한 I/Q 샘플이 채널당 4개 이상 필요합니다")

    n = min(args.nfft, len(x))
    shown = min(args.time_samples, len(x))
    win = np.hanning(n)
    freq = (np.fft.fftshift(np.fft.fftfreq(n, 1 / args.fs)) + args.lo) / 1e6
    time_us = np.arange(shown) / args.fs * 1e6
    fig, axes = plt.subplots(args.ch + 1, 1, figsize=(11, 3 * (args.ch + 1)),
                             constrained_layout=True)
    print(f"samples/ch={len(x)}, duration={len(x) / args.fs:.6f} s, "
          f"nfft={n}, bin={args.fs / n:.3f} Hz")

    for c in range(args.ch):
        raw = x[:, c]
        axes[c].plot(time_us, raw[:shown].real, label="I", linewidth=0.8)
        axes[c].plot(time_us, raw[:shown].imag, label="Q", linewidth=0.8, alpha=0.8)
        axes[c].set_title(f"CH{c + 1}: first {shown} samples")
        axes[c].set_xlabel("Time (us)")
        axes[c].set_ylabel("I/Q amplitude")
        seg = x[:n, c]
        if args.remove_dc:
            seg = seg - seg.mean()
        spec = np.fft.fftshift(np.fft.fft(seg * win))
        db = 20 * np.log10(np.maximum(np.abs(spec) / win.sum(), 1e-12))
        k = int(np.argmax(db))
        rms = np.sqrt(np.mean(np.abs(raw) ** 2))
        print(f"CH{c + 1}: peak {freq[k]:.6f} MHz, {db[k]:.2f} dB (ref amplitude 1), "
              f"RMS={rms:.6f}, mean I={raw.real.mean():.6f}, mean Q={raw.imag.mean():.6f}")
        axes[-1].plot(freq, db, label=f"CH{c + 1}", linewidth=0.7)

    axes[-1].set_title("Hann-windowed FFT" + (" (DC removed)" if args.remove_dc else ""))
    axes[-1].set_xlabel("Frequency (MHz)")
    axes[-1].set_ylabel("Magnitude (dB re amplitude 1)")
    axes[-1].set_xlim(freq[0], freq[-1])
    for axis in axes:
        axis.grid(True, alpha=0.4)
        axis.legend()
    out = args.out or args.file + ".png"
    fig.savefig(out, dpi=120)
    plt.close(fig)
    print("saved", out)


if __name__ == "__main__":
    main()
