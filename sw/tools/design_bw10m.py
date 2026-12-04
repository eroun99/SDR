#!/usr/bin/env python3
"""Offline feasibility model. Does not configure a radio or produce a loadable ADI filter."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy import signal


def digital_candidate(output_rate):
    input_rate = 2 * output_rate
    pass_edge, stop_edge = 5000000, output_rate / 2
    taps = signal.remez(128, [0, pass_edge, stop_edge, input_rate / 2],
                        [1, 0], weight=[1, 6], fs=input_rate)
    rounded = np.rint(taps * 32768)
    if rounded.min() < -32768 or rounded.max() > 32767:
        raise ValueError("FIR coefficients do not fit Q1.15")
    coefficients = rounded.astype(np.int16)
    quantized = coefficients.astype(np.float64) / 32768
    frequencies, response = signal.freqz(quantized, worN=262144, fs=input_rate)
    gain = np.maximum(np.abs(response), 1e-15)
    passband = gain[frequencies <= pass_edge]
    ripple = float(20 * np.log10(passband.max() / passband.min()))
    rejection = float(-20 * np.log10(gain[frequencies >= stop_edge].max() / gain[0]))
    # This out-of-band tone aliases to -4 MHz after decimation.
    desired_hz, blocker_hz = 4900000, output_rate - 4000000
    length = 65536
    time = np.arange(length) / input_rate
    filtered = []
    for frequency in (desired_hz, blocker_hz):
        samples = np.exp(2j * np.pi * frequency * time)
        filtered.append(signal.lfilter(quantized, [1], samples)[256::2])
    blocker_rejection = float(-20 * np.log10(np.sqrt(np.mean(np.abs(filtered[1]) ** 2))))
    desired_gain = float(20 * np.log10(np.sqrt(np.mean(np.abs(filtered[0]) ** 2))))
    result = dict(
        output_fs_hz=output_rate, input_fs_hz=input_rate, decimation=2,
        passband_edge_hz=pass_edge, stopband_edge_hz=stop_edge,
        taps=128, coefficient_format="signed Q1.15", coefficients=coefficients.tolist(),
        group_delay_seconds=63.5 / input_rate,
        passband_ripple_db=ripple, stopband_rejection_db=rejection,
        test_desired_hz=desired_hz, desired_tone_gain_db=desired_gain,
        test_blocker_hz=blocker_hz, aliased_blocker_rejection_db=blocker_rejection,
        digital_model_pass=bool(ripple <= 0.1 and rejection >= 60 and blocker_rejection >= 60),
        limitation="Digital-only model; excludes analog/HB response and AD9361 clock/tap/gain constraints. Not loadable firmware.",
    )
    return result, frequencies, 20 * np.log10(gain / gain[0])


def transport(output_rate, channels, packet_samples=65536):
    iq_bytes = output_rate * channels * 4
    icd_bytes = iq_bytes + output_rate / packet_samples * 32
    result = dict(fs_hz=output_rate, channels=channels, packet_samples=packet_samples,
                  iq_bytes_per_second=iq_bytes, icd_bits_per_second=icd_bytes * 8,
                  wire_bits_per_second_ipv4_tcp=icd_bytes * 8 * 1538 / 1460,
                  wire_bits_per_second_tcp_timestamps=icd_bytes * 8 * 1538 / 1448,
                  packet_duration_seconds=packet_samples / output_rate,
                  four_packet_iio_buffer_seconds=4 * packet_samples / output_rate)
    result["fits_1gbe_ideal_model"] = result["wire_bits_per_second_tcp_timestamps"] < 1e9
    return result


def main():
    parser = argparse.ArgumentParser(description="BW 10 MHz digital-filter and CI16/1GbE feasibility model")
    parser.add_argument("--out-dir", default="tmp/bw10m-design")
    args = parser.parse_args()
    directory = Path(args.out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    report = dict(
        desired_usable_bw_hz=10000000, minimum_design_fs_hz=12800000,
        end_to_end_gain_target_db="within +/-0.5 dB over -5..+5 MHz; DC/LO behavior must also be measured",
        provisional_rf_filter_bw_hz=12800000,
        evidence="Offline calculations and digital simulation only; no measured board/RF claim",
        fir_application="Deferred; retain existing board FIR configuration",
        filter_model_note="Historical 12.8/20 MS/s digital candidates only. Current 1RX target is 25.6 MS/s; no new FIR design or application.",
        transport_assumptions="1GbE full duplex, MTU1500, full TCP segments, no VLAN/retransmission/host stalls; ADC codes carried as CI16",
        filter_designs=[], transport_modes={},
    )
    curves = []
    for rate in (12800000, 20000000):
        result, frequencies, db = digital_candidate(rate)
        report["filter_designs"].append(result)
        curves.append((rate, frequencies, db))
        print(f"Fs={rate/1e6:g} MS/s: 128 taps, Q1.15 ripple={result['passband_ripple_db']:.6f} dB, "
              f"stop={result['stopband_rejection_db']:.2f} dB, "
              f"alias test={result['aliased_blocker_rejection_db']:.2f} dB")
    for name, rate, channels in (("rx2_bw10m", 12800000, 2), ("rx1_bw10m", 25600000, 1),
                                 ("rx1_minimum_fs", 12800000, 1)):
        row = transport(rate, channels)
        report["transport_modes"][name] = row
        print(f"{name}: IQ={row['iq_bytes_per_second']/1e6:g} MB/s, "
              f"wire={row['wire_bits_per_second_tcp_timestamps']/1e6:.3f} Mb/s (timestamps)")
    passed = all(x["digital_model_pass"] for x in report["filter_designs"])
    report["offline_feasible"] = bool(passed and all(x["fits_1gbe_ideal_model"] for x in report["transport_modes"].values()))
    (directory / "design-report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(2, 1, figsize=(10, 7), layout="constrained")
    for rate, frequencies, db in curves:
        axes[0].plot(frequencies / 1e6, db, label=f"Output Fs {rate/1e6:g} MS/s")
        band = frequencies <= 5e6
        axes[1].plot(frequencies[band] / 1e6, db[band], label=f"Output Fs {rate/1e6:g} MS/s")
    axes[0].axvline(5, color="gray", linestyle="--", label="Passband edge 5 MHz")
    axes[0].axhline(-60, color="black", linestyle=":")
    axes[0].set(xlim=(0, 12.8), ylim=(-110, 2), xlabel="Baseband frequency (MHz)",
                ylabel="Gain (dB)", title="10 MHz usable BW: digital-only Q1.15 FIR model (not RF verification)")
    axes[1].set(xlabel="Baseband frequency (MHz)", ylabel="Gain (dB)", title="Passband detail")
    for axis in axes:
        axis.grid(True, alpha=0.3)
        axis.legend()
    fig.savefig(directory / "digital-response.png", dpi=140)
    plt.close(fig)
    return 0 if report["offline_feasible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
