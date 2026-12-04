#!/usr/bin/env python3
"""sdr_client.py : PC 쪽 SDR v1 수신 프로그램 (보드의 sdr_server 에 접속)

예)
  python sdr_client.py --host 192.168.10.2 --lo 98e6 --fs 3e6 --bw 2e6 --blocks 50 --out fm.cf32
  python sdr_client.py --host 127.0.0.1 --blocks 20          # 가짜(--fake) 서버로 시험

수신 중에 확인하는 것
  - seq 가 1 씩 증가하는지      (메시지 누락/순서 오류 검출)
  - first_sample 이 이어지는지  (샘플 연속성 검출)
  - 초당 받은 바이트 수         (처리량)
"""
import argparse
import math
import socket
import struct
import sys
import time

MAGIC = 0x50524453
VERSION = 1
CMD_CONFIG, CMD_START, CMD_STOP, RSP_ACK, DATA = 0x10, 0x11, 0x12, 0x20, 0x30
GAIN_MODES = {"manual": 0, "slow_attack": 1, "fast_attack": 2}
# Development targets, not measured board throughput guarantees. BW remains editable.
RX_PROFILES = {
    "rx2-10m": {"fs": 10000000, "bw": 8000000, "ch": 3},
    "rx1-20m": {"fs": 20000000, "bw": 16000000, "ch": 1},
    # Target usable passband is +/-5 MHz. 12.8 MHz is a provisional analog
    # filter setting, not a guarantee of 10 MHz flat response; see bw10m-design.md.
    "rx2-bw10m": {"fs": 12800000, "bw": 12800000, "ch": 3},
    "rx1-bw10m": {"fs": 25600000, "bw": 12800000, "ch": 1},
}

HDR = struct.Struct("<IBBHII")        # magic, version, type, flags, seq, payload_len  (16 B)
CONFIG = struct.Struct("<QIIBBhI")    # fc_hz, fs_hz, bw_hz, ch_mask, gain_mode, gain_db, pkt_samples (24 B)
START = struct.Struct("<I")           # n_blocks
ACK = struct.Struct("<B3xi")          # cmd_type, status
DATA_HDR = struct.Struct("<QHHI")     # first_sample, n_ch, fmt, n_samples (16 B)


class Sdr:
    def __init__(self, host, port, max_payload=16 + 65536 * 8, timeout=10):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.tx_seq = 0
        self.rx_seq = 0
        self.max_payload = max_payload

    def close(self):
        self.sock.close()

    def _recv_exact(self, n):
        buf = bytearray(n)
        view = memoryview(buf)
        got = 0
        while got < n:
            k = self.sock.recv_into(view[got:], n - got)
            if k == 0:
                raise ConnectionError("보드가 연결을 끊음")
            got += k
        return bytes(buf)

    def send(self, mtype, payload=b""):
        self.sock.sendall(HDR.pack(MAGIC, VERSION, mtype, 0, self.tx_seq, len(payload)) + payload)
        self.tx_seq = (self.tx_seq + 1) & 0xFFFFFFFF

    def recv(self):
        magic, ver, mtype, reserved, seq, plen = HDR.unpack(self._recv_exact(HDR.size))
        if magic != MAGIC or ver != VERSION or reserved:
            raise ValueError(f"잘못된 헤더 magic=0x{magic:08x} ver={ver}")
        if seq != self.rx_seq:
            raise ValueError(f"seq 불일치: expected={self.rx_seq}, received={seq}")
        self.rx_seq = (seq + 1) & 0xFFFFFFFF
        if plen > self.max_payload:
            raise ValueError(f"설정된 최대 Payload 초과: {plen} > {self.max_payload}")
        payload = self._recv_exact(plen) if plen else b""
        if mtype == RSP_ACK and (plen != ACK.size or payload[1:4] != b"\0\0\0"):
            raise ValueError("ACK 크기 또는 예약 영역 오류")
        return mtype, seq, payload

    @staticmethod
    def check_ack(payload, cmd):
        rcmd, status = ACK.unpack(payload)
        if rcmd != cmd:
            raise ValueError(f"ACK 명령 불일치: expected=0x{cmd:02x}, received=0x{rcmd:02x}")
        if status != 0:
            raise RuntimeError(f"명령 0x{rcmd:02x} 실패 (status {status})")
        print(f"ACK cmd=0x{rcmd:02x} status=0")

    def expect_ack(self, cmd):
        while True:
            mtype, _seq, payload = self.recv()
            if mtype == RSP_ACK:
                self.check_ack(payload, cmd)
                return
            if mtype != DATA or cmd != CMD_STOP:
                raise ValueError(f"예상치 못한 메시지 0x{mtype:02x}")


def main():
    ap = argparse.ArgumentParser(description="SDR v1 I/Q 수신")
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--profile", choices=RX_PROFILES, help="개발 목표 프리셋 (명시한 --fs/--bw/--ch가 우선)")
    ap.add_argument("--fc", "--lo", dest="fc", type=float, default=98e6, help="RF 수신 중심 주파수 (Hz)")
    ap.add_argument("--fs", type=float, help="샘플레이트 Hz (프리셋 없으면 기본 3 MS/s)")
    ap.add_argument("--bw", type=float, help="RF 대역폭 Hz (프리셋 없으면 기본 2 MHz)")
    ap.add_argument("--ch", type=int, choices=[1, 2, 3], help="채널 마스크 (1=RX1, 2=RX2, 3=둘 다; 기본 1)")
    ap.add_argument("--gain-mode", default="slow_attack", choices=GAIN_MODES)
    ap.add_argument("--gain", type=int, default=30, help="manual 모드 이득 (dB)")
    ap.add_argument("--pkt-samples", "--block", dest="block", type=int, default=65536,
                    help="DATA 1개당 복소 샘플 수(채널당)")
    ap.add_argument("--blocks", type=int, default=20, help="받을 DATA 개수 (0 = Ctrl+C 까지)")
    ap.add_argument("--out", help="I/Q 저장 (.cs16 원시 CI16 또는 .cf32, 설정 .json 동시 생성)")
    ap.add_argument("--seconds", type=float, default=0, help="지정 초 후 STOP (0=블록 수/Ctrl+C)")
    ap.add_argument("--report-json", help="수신 처리량/연속성 시험 결과 JSON")
    ap.add_argument("--config-only", action="store_true", help="CONFIG와 ACK만 확인하고 종료 (START 전송 안 함)")
    args = ap.parse_args()
    defaults = RX_PROFILES[args.profile] if args.profile else {"fs": 3000000, "bw": 2000000, "ch": 1}
    for key, value in defaults.items():
        if getattr(args, key) is None:
            setattr(args, key, value)

    try:
        valid = (0 < int(args.fc) < 2**63 and 0 < int(args.fs) < 2**32 and
                 0 < int(args.bw) < 2**32 and -32768 <= args.gain <= 32767 and
                 0 < args.block <= 65536 and
                 0 <= args.blocks < 2**32 and 0 < args.port < 65536 and
                 math.isfinite(args.seconds) and args.seconds >= 0 and args.bw <= args.fs)
        config = CONFIG.pack(int(args.fc), int(args.fs), int(args.bw), args.ch,
                             GAIN_MODES[args.gain_mode], args.gain, args.block)
    except (ValueError, OverflowError, struct.error):
        valid = False
    if not valid:
        ap.error("주파수·샘플 수·이득·포트 범위를 확인하세요")

    link = Sdr(args.host, args.port, max(ACK.size, DATA_HDR.size + args.block * bin(args.ch).count("1") * 4))
    try:
        print(f"CONFIG fc_hz={int(args.fc)} fs_hz={int(args.fs)} bw_hz={int(args.bw)} "
              f"ch_mask={args.ch} gain_mode={args.gain_mode} gain_db={args.gain} pkt_samples={args.block}")
        iq_rate = int(args.fs) * bin(args.ch).count("1") * 4
        print(f"I/Q 본문 목표={iq_rate / 1e6:g} MB/s ({iq_rate * 8 / 1e6:g} Mb/s); "
              "RF BW/패킷 크기를 줄여도 Fs가 같으면 본문 전송량은 같습니다.")
        link.send(CMD_CONFIG, config)
        link.expect_ack(CMD_CONFIG)
        if args.config_only:
            print("CONFIG 완료. 보드 콘솔 APPLIED 로그와 sysfs 값을 확인하세요. START는 전송하지 않았습니다.")
            return 0
        return receive_stream(link, args)
    finally:
        link.close()


def receive_stream(link, args):
    from iq_recording import IqRecorder, parse_data, write_json
    config = dict(fc_hz=int(args.fc), fs_hz=int(args.fs), bw_hz=int(args.bw),
                  ch_mask=args.ch, gain_mode=args.gain_mode, gain_db=args.gain,
                  pkt_samples=args.block)
    out = IqRecorder(args.out, config, {"host": args.host, "port": args.port}) if args.out else None
    expected_sample = 0
    total_bytes = blocks = gap_errors = 0
    ended = started = stopped = False
    error = None
    t0 = t_last = time.monotonic()
    last_data = t0
    bytes_last = 0
    channels = bin(args.ch).count("1")
    duration = getattr(args, "seconds", 0)

    def consume(payload):
        nonlocal expected_sample, gap_errors, blocks, total_bytes, last_data
        first = parse_data(payload, channels, args.block)
        gap_errors += first != expected_sample
        expected_sample = first + args.block
        if out:
            out.write(payload)
        blocks += 1
        total_bytes += len(payload) - DATA_HDR.size
        last_data = time.monotonic()

    try:
        link.send(CMD_START, START.pack(args.blocks))
        link.expect_ack(CMD_START)
        started = True
        t0 = t_last = time.monotonic()
        while args.blocks == 0 or blocks < args.blocks:
            if duration and time.monotonic() - t0 >= duration:
                break
            mtype, _, payload = link.recv()
            if mtype == RSP_ACK:          # 보드가 스트리밍을 끝냄
                ended = True
                link.check_ack(payload, CMD_STOP)
                if args.blocks and blocks != args.blocks:
                    raise RuntimeError(f"예정보다 일찍 종료: {blocks}/{args.blocks} blocks")
                break
            if mtype != DATA:
                raise ValueError(f"예상치 못한 메시지 0x{mtype:02x}")
            consume(payload)
            now = time.monotonic()
            if now - t_last >= 1.0:
                rate = (total_bytes - bytes_last) / (now - t_last) / 1e6
                print(f"{blocks:6d} blocks  {rate:7.2f} MB/s  "
                      f"({rate / 4 / channels:6.2f} MS/s/ch)  seq_err=0 gap={gap_errors} DMA_loss=unknown")
                t_last, bytes_last = now, total_bytes
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        error = str(exc)
        raise
    finally:
        try:
            if started and not ended and error is None:
                if args.blocks == 0 or blocks < args.blocks:
                    link.send(CMD_STOP)
                    stopped = True
                deadline = time.monotonic() + 10
                # STOP 전에 이미 전송된 DATA도 검증하고 저장한다.
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("STOP ACK timeout")
                    link.sock.settimeout(remaining)
                    kind, _, payload = link.recv()
                    if kind == RSP_ACK:
                        link.check_ack(payload, CMD_STOP)
                        ended = True
                        break
                    if kind != DATA:
                        raise ValueError("Unexpected message while stopping")
                    consume(payload)
        except Exception as exc:
            error = str(exc)
            raise
        finally:
            dt = max(last_data - t0, 1e-9)
            report = dict(requested=config, blocks=blocks, iq_bytes=total_bytes,
                          receive_seconds=dt, iq_bytes_per_second=total_bytes / dt,
                          samples_per_second_per_channel=total_bytes / (dt * 4 * channels),
                          gap_events=gap_errors, protocol_valid=error is None,
                          stop_ack=ended, complete=ended and error is None,
                          stopped_by_client=stopped, error=error,
                          hardware_loss="unknown: software first_sample counter")
            if out:
                out.close(complete=report["complete"], error=error)
            if getattr(args, "report_json", None):
                write_json(args.report_json, report)

    print(f"받음: {blocks} blocks, {total_bytes / 1e6:.1f} MB, 평균 {total_bytes / dt / 1e6:.2f} MB/s, "
          f"seq_err=0, gap={gap_errors}, DMA_loss=unknown")
    return 1 if gap_errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, struct.error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
