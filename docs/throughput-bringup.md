# 실보드 전송량 진단

현재 시험 조건은 2RX 각 12.8 MS/s 또는 1RX 25.6 MS/s,
RF BW 12.8 MHz, CI16이다. 두 모드 모두 목표 본문 전송량은 102.4 MB/s다.
새 programmable FIR 적용은 보류하고 기존 보드 설정을 유지한다.

## 확인된 결과

- 초기 보드 서버: 2RX 10.66 MB/s.
- I/Q 변환 최적화 서버: 2RX 24.25 MB/s. 프로토콜 정상 종료, 소프트웨어 gap 0.
- 시험 중 my_sdr CPU 사용률 98~100%. 전체 CPU idle도 거의 0%.
- 실제 rx_path_rates: ADC 102.4 → 51.2 → 25.6 → 12.8 MS/s, FIR 감속비 1.
  감속비 1만으로 FIR 활성/우회를 구분할 수는 없다.
- 수신 장치 cf-ad9361-lpc의 buffer length 262144, watermark 2048.
  이 값만으로 실제 read 호출당 바이트 수는 확정하지 않는다.

현재 속도는 전체 시스템 최대 성능이나 하드웨어 무손실 수신을 입증하지 않는다.

## 구간별 계측 서버

`vivado_project/sdr/vitis/my_sdr/src/ps_server.c`는 스트림 종료 시
`PERF` 로그를 한 줄 출력한다. 패킷 데이터와 IIO/FIR/buffer 설정은 유지한다.

| 필드 | 의미 |
| --- | --- |
| mode | real 또는 fake. 실제 ADC 시험은 real이어야 함 |
| elapsed_ms | START ACK 이후 스트림 루프 경과 시간 |
| poll_ms | poll 호출 경과 시간 합계 |
| read_ms | IIO read 호출 경과 시간 합계 |
| convert_ms | I/Q 부호/정렬 변환 경과 시간 합계 |
| send_ms | DATA 헤더와 본문 TCP 송신 호출 경과 시간 합계 |
| retry_ms | EAGAIN 이후 짧은 재시도 대기 경과 시간 합계 |
| poll_calls, read_calls | poll/read 호출 횟수 |
| read_bytes | 성공한 read의 바이트 합계. 마지막 미완성 패킷도 포함 가능 |
| short_reads | 요청 길이보다 작게 반환된 성공 read 횟수 |
| read_eagain | EAGAIN으로 반환된 read 횟수 |
| sent_iq_bytes, blocks | 전체 DATA 메시지 송신에 성공한 I/Q 본문 바이트 및 블록 수 |

시간은 CPU 시간이 아니라 스케줄링/대기를 포함한 경과 시간이다.
read_ms는 커널 내부 세부 함수별 시간을 구분하지 않는다.
send_ms는 PC의 최종 수신 완료 시간이 아니다.
계측용 clock 조회에도 비용이 있으므로 이 바이너리는 병목 위치 확인에 사용한다.
DMA overflow나 실제 샘플 유실은 별도 검증이 필요하다.

계측 바이너리: `tmp/throughput-profile/my_sdr.elf` (ARM32 static, -O2).
이전 최적화 바이너리: `tmp/icd-implementation/my_sdr.elf`.

파일을 PC에서 보드 /tmp로 전송하고 해시를 확인한 뒤,
현재 실행 파일을 별도 백업하고 서비스를 중지하여 설치한다.
서비스 unit 변경은 없으므로 daemon-reload는 필요하지 않다.

PC PowerShell, 저장소 루트에서 30초 측정:

```powershell
python .\sw\host\sdr_benchmark.py --host 192.168.10.2 --profile rx2-bw10m --seconds 30 --rate-tolerance 0.01 --out .\benchmark-2rx-profile.json
```

종료 후 보드 Linux에서 로그 조회:

```sh
journalctl -u my_sdr.service -b --no-pager -n 25
```

벤치마크 결과와 같은 실행의 `PERF mode=real` 및 `STOP` 로그를 함께 비교한다.

## 계측 결과와 개선판

30.022초의 보드 계측에서 read 3.784초, convert 12.364초,
send 13.351초를 기록했다. 성공한 읽기는 1379회, EAGAIN은 51754회였다.
성공한 읽기당 524288바이트이며 short read는 0이었다.
PC 수신량은 24.075 MB/s였다. send 시간은 TCP 대기와 커널 처리 비용을 모두 포함한다.

개선판은 동일 스캔 형식에서 연속 메모리 순서로 변환하며 Cortex-A9 NEON을
사용해 16비트 성분 8개씩 처리한다. 서로 다른 스캔 형식은 기존 경로로 처리한다.
헤더/본문은 sendmsg iovec로 함께 제출하며 부분 송신과 EINTR를 처리한다.
IIO read가 EAGAIN이면 200마이크로초의 짧은 대기를 요청해 즉시 반복을 줄인다.
실제 대기 길이는 스케줄러에 따라 달라지며 retry_ms로 확인한다.
Fs, RF BW, FIR, buffer length/watermark 설정은 변경하지 않는다.

Windows PowerShell 재빌드:

```powershell
.\sw\tools\build_board_server.ps1
```

결과는 tmp/throughput-fastpath 아래 서버, stream-selftest.elf, manifest.json이다.
자체 시험은 실제 IIO/네트워크를 열지 않고 모든 16비트 패턴과 유효 bits/shift,
벡터 끝단, 혼합 스캔 형식, 부분 송신/EINTR/오류를 확인한다.
Linux에서 실행한 수치 시험은 scalar 경로를 검증한다.
NEON 수치 결과는 보드에서 stream-selftest.elf를 실행해 PASS를 확인해야 한다.
기존 서버를 중지하기 전에 자체 시험에 성공해야 한다.
개선판의 실보드 전송 성능은 배포 후 다시 측정해야 한다.

NEON 근거: [AMD UG585](https://docs.amd.com/r/en-US/ug585-zynq-7000-SoC-TRM/NEON).

## 메모리 → TCP 단독 시험

개선판의 보드 시험 결과는 2RX 33.327 MB/s였다. 30.010초 중
read 5.379초, convert 4.279초, send 15.263초, retry 4.763초를 기록했다.
이 수치만으로 Ethernet이나 USB 어댑터의 물리 한계를 확정하지 않는다.

`sw/tools/tcp_source.c`는 512 KiB 메모리 패턴을 미리 생성하고 TCP로 반복 송신한다.
한 클라이언트의 연결이 종료되면 프로세스도 종료한다.
기존 my_sdr 서비스는 유지하며 I/Q 캡처를 종료한 상태에서 별도 포트 5001로 시험한다.
RF/IIO/샘플 변환/ICD 헤더/속도 제한은 이 시험에 포함하지 않는다.
따라서 실제 SDR 연속 수신이나 DMA 무손실의 증거가 아니다.

`sw/tools/build_board_server.ps1`는 tcp-source.elf도 함께 생성한다.

PC PowerShell에서 복사:

```powershell
scp -O .\tmp\throughput-fastpath\tcp-source.elf root@192.168.10.2:/tmp/
```

보드 Linux에서 실행 후 대기:

```sh
chmod +x /tmp/tcp-source.elf
/tmp/tcp-source.elf -p 5001
```

PC PowerShell에서 수신:

```powershell
python .\sw\host\tcp_benchmark.py --host 192.168.10.2 --seconds 30 --out .\benchmark-tcp-only.json
```

PC의 MBps/Mbps는 수신 완료한 바이트 기준이다.
보드의 accepted_by_send는 커널이 받아들인 바이트 기준이므로 두 카운터는 다를 수 있다.
종료 시 TCP 연결 해제는 정상이다. 추가 측정 시 보드 소스를 다시 실행한다.
단독 측정이 낮으면 네트워크/PS TCP 처리/PC 수신 경로부터 조사하고,
충분히 높으면 IIO 복사·변환·송신을 직렬로 실행하는 경로의 추가 개선을 검토한다.
