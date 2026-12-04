"""AD9361 보드에서 libiio로 IQ를 받아 파일로 저장한다.

출력 형식(.cs16 + .json)은 docs/interface.md, 사용 절차는 docs/bringup.md를 참고한다.

예시:
    python sw/host/rx_capture.py --uri ip:192.168.1.10 --lo 1842.5e6 --fs 5e6 \
        --gain 30 --seconds 0.5 --out captures/lte_1842M --plot
"""

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

FULL_SCALE = 2048  # 12비트 ADC, 부호 확장된 값의 범위는 -2048..2047
CLIP_LEVEL = 2040
TX_ATTENUATION_DB = -89


def parse_args():
    p = argparse.ArgumentParser(description="AD9361 RX IQ 캡처")
    p.add_argument("--uri", default="ip:192.168.1.10", help="보드 주소 (기본: %(default)s)")
    p.add_argument("--lo", type=float, required=True, help="RX LO 주파수 [Hz]")
    p.add_argument("--fs", type=float, default=5e6, help="샘플레이트 [Hz] (기본: %(default)s)")
    p.add_argument("--bw", type=float, help="RF 대역폭 [Hz] (기본: 샘플레이트와 같음)")
    p.add_argument("--gain", type=float, default=30.0, help="수동 이득 [dB] (기본: %(default)s)")
    p.add_argument("--agc", choices=["slow_attack", "fast_attack", "hybrid"],
                   help="지정하면 수동 이득 대신 AGC 사용")
    p.add_argument("--channels", type=int, nargs="+", default=[0], choices=[0, 1],
                   help="RX 채널 번호 (채널 1은 2R2T 펌웨어에서만)")
    p.add_argument("--seconds", type=float, default=1.0, help="캡처 길이 [s]")
    p.add_argument("--buffer", type=int, default=2**18, help="버퍼당 샘플 수 (기본: %(default)s)")
    p.add_argument("--out", type=Path, help="저장 경로(확장자 제외). 없으면 저장하지 않고 처리량만 측정")
    p.add_argument("--note", default="", help="json에 남길 시험 조건 메모")
    p.add_argument("--plot", action="store_true", help="마지막 버퍼의 스펙트럼 표시")
    p.add_argument("--keep-tx", action="store_true", help="TX LO와 TX 감쇠를 건드리지 않음")
    return p.parse_args()


def connect(uri):
    try:
        import adi
    except ImportError:
        sys.exit("pyadi-iio가 없습니다: pip install -r sw/host/requirements.txt")
    try:
        return adi.ad9361(uri=uri)
    except Exception as e:  # libiio는 연결 실패를 다양한 예외로 던진다
        sys.exit(f"{uri}에 연결하지 못했습니다: {e}\n"
                 f"확인: ping, iio_info -u {uri} (docs/bringup.md 4~6단계)")


def disable_tx(sdr):
    """PA가 달린 TX 경로로 신호가 나가지 않도록 TX LO를 끄고 감쇠를 최대로 둔다."""
    try:
        sdr._ctrl.find_channel("altvoltage1", True).attrs["powerdown"].value = "1"
    except Exception as e:
        print(f"경고: TX LO를 끄지 못했습니다 ({e})")
    for ch in (0, 1):
        try:
            setattr(sdr, f"tx_hardwaregain_chan{ch}", TX_ATTENUATION_DB)
        except Exception:
            pass  # 1R1T 펌웨어에는 TX 채널 1이 없다


def configure(sdr, args):
    sdr.rx_enabled_channels = args.channels
    sdr.sample_rate = int(args.fs)
    sdr.rx_rf_bandwidth = int(args.bw or args.fs)
    sdr.rx_lo = int(args.lo)
    sdr.rx_buffer_size = args.buffer
    for ch in args.channels:
        setattr(sdr, f"gain_control_mode_chan{ch}", args.agc or "manual")
        if not args.agc:
            setattr(sdr, f"rx_hardwaregain_chan{ch}", args.gain)


def read_back(sdr, args):
    """드라이버가 반올림해 실제로 적용한 값을 읽는다."""
    return {
        "sample_rate_hz": int(sdr.sample_rate),
        "rx_lo_hz": int(sdr.rx_lo),
        "rf_bandwidth_hz": int(sdr.rx_rf_bandwidth),
        "gain_control_mode": {ch: getattr(sdr, f"gain_control_mode_chan{ch}") for ch in args.channels},
        "hardwaregain_db": {ch: float(getattr(sdr, f"rx_hardwaregain_chan{ch}")) for ch in args.channels},
    }


def to_interleaved(bufs):
    """채널별 복소 배열 목록을 (샘플 수, 2*채널 수) int16 배열(I0 Q0 I1 Q1 ...)로 바꾼다."""
    cols = []
    for b in bufs:
        cols.append(b.real)
        cols.append(b.imag)
    return np.stack(cols, axis=1).astype("<i2")


def psd_dbfs(x, nfft=4096):
    """창을 씌운 FFT를 평균낸 전력 스펙트럼 [dBFS]. 주파수축은 fftshift 순서."""
    x = x / FULL_SCALE
    nseg = max(1, len(x) // nfft)
    segs = x[: nseg * nfft].reshape(nseg, -1)
    win = np.hanning(segs.shape[1])
    spec = np.fft.fftshift(np.fft.fft(segs * win, axis=1), axes=1)
    power = np.mean(np.abs(spec) ** 2, axis=0) / np.sum(win) ** 2
    return 10 * np.log10(power + 1e-20)


def report(bufs, actual, args):
    fs = actual["sample_rate_hz"]
    for ch, x in zip(args.channels, bufs):
        peak = int(max(np.max(np.abs(x.real)), np.max(np.abs(x.imag))))
        rms = np.sqrt(np.mean(np.abs(x) ** 2))
        psd = psd_dbfs(x)
        freqs = np.fft.fftshift(np.fft.fftfreq(len(psd), 1 / fs))
        mask = np.abs(freqs) > fs / len(psd) * 2  # DC 스파이크 제외
        k = np.argmax(np.where(mask, psd, -np.inf))
        print(f"[ch{ch}] 최대 진폭 {peak} / {FULL_SCALE}"
              f"{'  ← 포화! 이득을 낮추세요' if peak >= CLIP_LEVEL else ''}")
        print(f"[ch{ch}] RMS {20 * np.log10(rms / FULL_SCALE + 1e-20):.1f} dBFS")
        print(f"[ch{ch}] 가장 센 주파수 {(actual['rx_lo_hz'] + freqs[k]) / 1e6:.6f} MHz"
              f" (LO {freqs[k] / 1e3:+.1f} kHz, {psd[k]:.1f} dBFS)")


def plot(bufs, actual, args):
    import matplotlib.pyplot as plt

    fs, lo = actual["sample_rate_hz"], actual["rx_lo_hz"]
    for ch, x in zip(args.channels, bufs):
        psd = psd_dbfs(x)
        freqs = np.fft.fftshift(np.fft.fftfreq(len(psd), 1 / fs))
        plt.plot((lo + freqs) / 1e6, psd, label=f"ch{ch}")
    plt.xlabel("Frequency [MHz]")
    plt.ylabel("Power [dBFS]")
    plt.title(f"LO {lo / 1e6:.3f} MHz, fs {fs / 1e6:.3f} MSPS")
    plt.grid(True)
    plt.legend()
    plt.show()


def main():
    args = parse_args()
    sdr = connect(args.uri)
    if not args.keep_tx:
        disable_tx(sdr)
    configure(sdr, args)
    actual = read_back(sdr, args)
    fs = actual["sample_rate_hz"]
    print(f"적용된 설정: LO {actual['rx_lo_hz'] / 1e6:.6f} MHz, fs {fs / 1e6:.6f} MSPS, "
          f"BW {actual['rf_bandwidth_hz'] / 1e6:.3f} MHz, 이득 {actual['hardwaregain_db']} dB "
          f"({actual['gain_control_mode']})")

    n_bufs = max(1, math.ceil(args.seconds * fs / args.buffer))
    out_file = None
    if args.out:
        # with_suffix()는 "lte_1842.5M"의 ".5M"을 확장자로 보므로 문자열로 붙인다
        iq_path = Path(f"{args.out}.cs16")
        meta_path = Path(f"{args.out}.json")
        iq_path.parent.mkdir(parents=True, exist_ok=True)
        out_file = open(iq_path, "wb")

    try:
        sdr.rx()  # 첫 버퍼는 설정 직후의 과도 구간이 섞일 수 있어 버린다
        start_time = datetime.now(timezone.utc)
        t0 = time.perf_counter()
        for _ in range(n_bufs):
            data = sdr.rx()
            bufs = data if isinstance(data, list) else [data]
            if out_file:
                to_interleaved(bufs).tofile(out_file)
        elapsed = time.perf_counter() - t0
    finally:
        if out_file:
            out_file.close()
        sdr.rx_destroy_buffer()

    n_samples = n_bufs * args.buffer
    ratio = n_samples / elapsed / fs
    print(f"수신 {n_samples} 샘플/채널, {elapsed:.2f} s, 실효 {n_samples / elapsed / 1e6:.3f} MSPS "
          f"(설정의 {ratio * 100:.1f}%)")
    if ratio < 0.999:
        print("경고: 실효 샘플레이트가 설정보다 낮습니다. 버퍼 사이에 샘플이 빠졌을 수 있습니다 "
              "(docs/bringup.md 9단계)")
    report(bufs, actual, args)

    if args.out:
        meta = {
            "format": "cs16",
            "endianness": "little",
            "num_channels": len(args.channels),
            "channels": args.channels,
            "full_scale": FULL_SCALE,
            **actual,
            "num_samples": n_samples,
            "buffer_size": args.buffer,
            "effective_rate_ratio": round(ratio, 5),
            "start_time_utc": start_time.isoformat(),
            "uri": args.uri,
            "note": args.note,
        }
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"저장: {iq_path}, {meta_path}")

    if args.plot:
        plot(bufs, actual, args)


if __name__ == "__main__":
    main()
