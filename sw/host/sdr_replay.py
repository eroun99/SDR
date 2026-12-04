#!/usr/bin/env python3
"""Offline spectrum, channel selection and AM/FM WAV export from ICD recordings."""
import argparse
from collections import deque
import json
import sys
import wave

import numpy as np

from iq_recording import IqRecording, write_json


def main():
    ap = argparse.ArgumentParser(description="저장한 I/Q 분석, 신호 추출, AM/FM 모노 WAV 저장")
    ap.add_argument("input")
    ap.add_argument("--channel", type=int, default=1, choices=(1, 2))
    ap.add_argument("--signal-hz", type=float, help="선택 신호의 RF 주파수 (생략=중심 주파수)")
    ap.add_argument("--channel-bw", type=float, default=200000, help="선택 신호의 전체 대역폭 Hz")
    ap.add_argument("--demod", choices=("am", "fm", "iq"), default="iq")
    ap.add_argument("--wav", help="48 kHz/16-bit 모노 오디오 출력")
    ap.add_argument("--extract", help="주파수 이동/필터/간인한 신호를 .cf32로 저장")
    ap.add_argument("--fft", type=int, default=8192)
    ap.add_argument("--plot", action="store_true")
    ap.add_argument("--png", help="스펙트럼/워터폴 그림 저장")
    args = ap.parse_args()
    if not 64 <= args.fft <= 1048576:
        ap.error("FFT 크기는 64~1048576")
    if args.wav and args.demod == "iq":
        ap.error("WAV 출력에는 --demod am 또는 fm이 필요합니다")
    recording = IqRecording(args.input)
    if args.channel not in recording.channels:
        ap.error("저장 파일에 선택한 RX 채널이 없습니다")
    m, c = recording.metadata, recording.config
    fs, fc = c["fs_hz"], c["fc_hz"]
    print(f"RX{args.channel}: {recording.samples} samples, Fs={fs} Hz, fc={fc} Hz")
    print(f"complete={m['complete']} gap_events={m['gap_events']} hardware_loss=unknown")
    print("주파수 축: " + ("적용값 기록" if m["applied"] else "요청값 기준 (보드 적용값 미확인)"))
    processor = None
    if args.wav or args.extract:
        from channel_dsp import ChannelProcessor
        target = fc if args.signal_hz is None else args.signal_hz
        if not np.isfinite([target, args.channel_bw]).all():
            ap.error("주파수와 대역폭은 유한한 값이어야 합니다")
        if abs(target - fc) + args.channel_bw / 2 > min(c["bw_hz"], fs) / 2:
            ap.error("선택 신호가 녹화된 RF 대역폭을 벗어납니다")
        processor = ChannelProcessor(fs, target - fc, args.channel_bw, args.demod)
    wav = extracted = None
    extracted_samples = clipped = 0
    history = deque(maxlen=100)
    average = None
    frames = 0
    position = next_frame = 0
    window = np.hanning(args.fft)
    last_iq = None
    complete = False
    try:
        if args.wav:
            # Reserve exclusively before wave.open, which otherwise truncates existing files.
            wav_file = open(args.wav, "xb")
            try:
                wav = wave.open(wav_file, "wb")
                wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            except BaseException:
                wav_file.close()
                raise
        if args.extract:
            if not args.extract.lower().endswith(".cf32"):
                ap.error("--extract 출력 확장자는 .cf32")
            extracted = open(args.extract, "xb")
        # Every stored discontinuity resets all DSP state; bounded journal truncation is explicit.
        discontinuities = {x["file_sample"] for x in m.get("discontinuities", [])}
        if m["gap_events"] > len(discontinuities) and processor:
            raise ValueError("Too many discontinuities to demodulate with known reset positions")
        for samples in recording.chunks(args.channel, max(65536, args.fft)):
            if len(samples) >= args.fft and position >= next_frame:
                last_iq = samples[:args.fft]
                power = np.abs(np.fft.fftshift(np.fft.fft(last_iq * window)) / window.sum()) ** 2
                average = power.copy() if average is None else average + power
                frames += 1
                history.append(10 * np.log10(np.maximum(power, 1e-24)))
                next_frame = position + max(args.fft, int(fs / 10))
            if processor:
                boundaries = [position] + sorted(x for x in discontinuities if position < x < position + len(samples))
                boundaries.append(position + len(samples))
                for start, end in zip(boundaries, boundaries[1:]):
                    if start in discontinuities:
                        processor = ChannelProcessor(fs, target - fc, args.channel_bw, args.demod)
                    channel, audio = processor.process(samples[start - position:end - position])
                    if extracted:
                        extracted.write(channel.astype("<c8").tobytes())
                        extracted_samples += len(channel)
                    if wav:
                        clipped += int(np.count_nonzero(np.abs(audio) > 1))
                        wav.writeframesraw((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
            position += len(samples)
        complete = True
    finally:
        if wav:
            wav.close()
            wav_file.close()
        if extracted:
            extracted.close()
            write_json(str(args.extract) + ".json", dict(
                schema="sdr-channel-v1", source=str(recording.path), channel=args.channel,
                signal_hz=target, bandwidth_hz=args.channel_bw, sample_rate_hz=processor.channel_rate,
                format="cf32_le", samples=extracted_samples, complete=complete,
                note="Causal filter startup and delay retained; no time interpolation across gaps"))
    if average is not None:
        db = 10 * np.log10(np.maximum(average / frames, 1e-24))
        frequencies = fc + np.fft.fftshift(np.fft.fftfreq(args.fft, 1 / fs))
        peak = int(np.argmax(db))
        print(f"Peak={frequencies[peak]:.3f} Hz, {db[peak]:.2f} dB re amplitude 1; FFT bin={fs/args.fft:.3f} Hz")
        if args.plot or args.png:
            import matplotlib.pyplot as plt
            fig, axes = plt.subplots(3, 1, figsize=(11, 8), layout="constrained")
            axes[0].plot(np.arange(args.fft) / fs * 1e6, last_iq.real, label="I")
            axes[0].plot(np.arange(args.fft) / fs * 1e6, last_iq.imag, label="Q", alpha=0.7)
            axes[0].set(xlabel="Time (us)", ylabel="Amplitude")
            axes[0].legend()
            axes[1].plot(frequencies / 1e6, db)
            axes[1].set(xlabel="Frequency (MHz; applied rate unverified)" if m["applied"] is None else "Frequency (MHz)",
                        ylabel="dB re amplitude 1")
            axes[2].imshow(np.asarray(history), origin="lower", aspect="auto",
                           extent=(frequencies[0]/1e6, frequencies[-1]/1e6, 0, len(history)))
            axes[2].set(xlabel="Frequency (MHz)", ylabel="Displayed frame (newest at top)")
            if args.png:
                fig.savefig(args.png, dpi=140)
            if args.plot:
                plt.show()
            plt.close(fig)
    else:
        print("FFT보다 짧은 파일: 스펙트럼 없음; --fft를 줄이세요")
    if wav:
        print(f"WAV: 48000 Hz mono, clipped_samples={clipped} (진폭 보정 없음)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, KeyError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
