# PlutoSky 1RX / 2RX bare-metal

현재 XSA와 제조사 AD9361 설정을 바탕으로 한 CPU0 standalone 앱이다.
ADI 드라이버는 `2022_R2`, commit `2a3131425354b4345d502895b2df359ac16408e7`에서 복사했다.

## 코드 구조

| 위치 | 역할 |
| --- | --- |
| `src/main.c` | 시작 순서, TCP와 DMA 처리 루프 |
| `src/rx_board.c` | AD9361 부팅 설정, SPI·DMA 초기화, 단발 I/Q 캡처 |
| `src/rx_config.c` | 실행 중 1RX/2RX, Fs·BW 적용과 실패 시 이전 설정 복구 |
| `src/tcp_control.c`, `src/lo_command.c` | TCP 5001의 명령 해석, 상태 응답, 스냅샷 전송 |
| `src/rx_stream.c` | TCP 5002의 연속 캡처, DDR 링과 송신 |
| `src/icd_server.c`, `src/icd_protocol.h` | TCP 5000의 SDR ICD v1.0 (CONFIG/START/STOP/ACK/DATA) |
| `src/no-OS/`, `src/board/xemacpsif_physpeed.c` | ADI 드라이버와 보드 이더넷 PHY |
| `tools/iq_control.py`, `tools/rf_settings.py` | PC TCP 제어, IQ1 스냅샷 해석, RF 프로파일 검증 |
| `tools/iq_stream.py`, `tools/iq_view.py` | PC IQC1/IQC2 연속 수신, I/Q·FFT 표시와 스냅샷 뷰어 |
| `tools/set_rx.py`, `tools/set_lo.py` | PC 명령줄 설정과 상태 조회 |

처음에는 `main.c`에서 **보드 초기화 → RX 설정 등록 → TCP 제어 → 연속 수신** 순서로 읽으면 된다.
연속 수신 연결이 열리면 `rx_stream.c`가 DMA를 사용한다. 연속 수신과 스냅샷 전송이 모두 쉬는 동안에는
`main.c`가 주기적으로 보드 모듈에 진단 캡처를 요청한다.

| 항목 | 설정 |
| --- | --- |
| 수신 | PC에서 1RX (RX1) / 2RX (RX1+RX2) 선택, LVDS |
| 부팅 샘플레이트 / RF BW | 25,600,000 samples/s / 20,000,000 Hz |
| PC 가변 범위 | 1RX BW 2~20 MHz, 2RX BW 2~10 MHz/채널, Fs = BW × 1.28 |
| 부팅 RX LO | 2.4 GHz, TCP로 변경 가능 |
| RF 입력 / 이득 | A_BALANCED / slow attack AGC |
| 기준 클록 | 40 MHz, 제조사 원본 설정 기준 |
| SPI / RESET | PS SPI0, CS0, mode 1, 최대 1 MHz / PS GPIO 100 |
| AXI RX / RX DMA | `0x79020000` / `0x7C400000` |
| 콘솔 | PS UART1, 115200 baud, 8N1 |
| 스냅샷 형식 | RX1의 I16,Q16, 복소 샘플 16,384개 = 65,536 bytes |
| ICD v1.0 | TCP `5000`, `docs/ICD/SDR_ICD_v1.0.xlsx`, PC `sw/host/sdr_client.py` |
| TCP 제어 | `192.168.10.2/24`, gateway `192.168.10.1`, port `5001` |
| 연속 I/Q | TCP `5002`, 256 KiB/블록, 1RX 65,536 / 2RX 32,768 복소 샘플/채널 |

부팅 RX 클록 체인은 `{819.2, 204.8, 102.4, 51.2, 25.6, 25.6}` MHz이며
TX 체인은 `{819.2, 102.4, 102.4, 51.2, 25.6, 25.6}` MHz다.
예제의 대역통과 FIR는 로드하지 않으며 FIR bypass로 시작한다.
기존 HDL은 두 RX를 구현하고 있으며 런타임 R1_MODE와 채널 enable을 설정해
1RX는 I1/Q1, 2RX는 I1/Q1/I2/Q2를 수집한다. TX DMA와 DDS 톤은 시작하지 않고 TX 데이터 선택을 ZERO로 설정한다.
AD9361은 초기 보정을 위해 TX 경로도 구성하며, TX 감쇠는 89.75 dB다.

TCP 5002 연결 시 연속 수집을 시작한다. 다음 DMA 전송을 미리 큐에 넣고,
64 MiB DDR 링(256 KiB × 256개)을 통해 수집과 TCP 송신을 겹친다.
TCP에는 payload를 no-copy로 넘기며 해당 블록 전체의 ACK를 받은 뒤에만 버퍼를 재사용한다.
스냅샷은 연속 연결이 없을 때만 약 1초마다, 또는 PC의 IQ 요청마다 수집한다.
정지했던 FIFO의 옛 샘플이 섞이지 않도록 한 DMA 전송에서 앞 256 KiB를 버리고 이어지는 64 KiB만 쓴다.
주기 스냅샷이 실패해도 UART에 `SNAPSHOT_FAIL`만 남기고 네트워크 처리는 계속한다.
`g_rx_iq`와 `g_capture_count`는 디버거에서 확인할 수 있다.
ADC overflow, DMA 큐 고갈, 링 부족, DMA timeout이면 연속 수집을 중단하고 오류를 보낸다.
링 부족은 큐에 넣은 DMA 전송이 모두 끝났는데 다음 블록이 아직 TCP ACK를 기다릴 때만 판정한다.
오류 뒤 남은 블록과 종료 헤더가 모두 ACK되면 보드가 연결을 닫고, 10초 동안 ACK가 없으면 abort한다.
변경 전 보드 측정은 headless 약 100.97 MB/s에서 ring full로 중단됐다.
uncached 8 MiB 버전도 15.25초에 중단됐으며, 새 64 MiB 진단 버전의 보드 결과는 아직 없다.
부팅은 1RX / BW 20 MHz / Fs 25.6 MSPS다. Fs는 BW의 1.28배로 연동한다. 명목 RF BW는 실측 -3 dB 폭이 아니다.

## SDR ICD v1.0 서버 (TCP 5000)

`docs/ICD/SDR_ICD_v1.0.xlsx`와 같은 형식이다(리눅스 참조 구현 `sw/board/sdr_server.c`와 같은 wire format).
PC 클라이언트 `sw/host/sdr_client.py`, `sdr_live.py`, `sdr_benchmark.py`를 그대로 쓴다.

```powershell
python ..\..\..\..\sw\host\sdr_client.py --host 192.168.10.2 --fc 100e6 --fs 3e6 --bw 2e6 --ch 1 --blocks 20
```

| 항목 | 동작 |
| --- | --- |
| 헤더 | magic `0x50524453` (바이트 `53 44 52 50`; ICD 표의 `53 44 52 00`은 오기), version 1, reserved 0, 방향별 seq는 연결마다 0부터 |
| CONFIG | fc 70 MHz~6 GHz, ch_mask 1/2/3, gain_mode 0=manual 1=slow 2=fast, pkt_samples 1~65,536 |
| Fs / BW | 2.56 MS/s ≤ Fs ≤ 25.6 MS/s (2채널 칩 모드는 12.8 MS/s), 200 kHz ≤ BW ≤ Fs. 5001의 1.28배 규칙과 독립 |
| RX2 단독 | 칩은 2R2T, DMA는 RX2 레인만 사용 (DATA num_ch=1) |
| START | n_blocks개 DATA 후 자동 ACK(STOP, 0). 0이면 STOP까지 |
| 스트리밍 중 | STOP만 유효. CONFIG/START → ACK -22, 알 수 없는 type → ACK -38. ACK는 DATA 메시지 사이에 나간다 |
| STOP | 진행 중 DATA를 끝까지 보낸 뒤 ACK(STOP). 그 뒤의 CONFIG/START는 이전 DATA가 TCP ACK된 다음 처리 |
| 수집 오류 | ADC overflow, DMA 고갈, 링 가득 참, DMA timeout → ACK(STOP, -5)로 세션 종료 |
| 상태 코드 | 0, -22 (인자/상태), -5 (하드웨어, 5001 설정 변경 뒤 START, 5002 사용 중), -38 |
| 연결 | 한 클라이언트. 쉬고 있는 기존 연결은 새 연결로 교체(half-open 대비), 스트리밍 중이면 새 연결 거절 |
| 헤더 오류 | magic/version/reserved/seq 불일치나 payload 64 B 초과 → 연결 abort |

DATA payload는 5002와 같은 DDR 링을 no-copy로 넘긴다. DMA는 256 KiB 블록 단위이고 DATA 메시지는
`pkt_samples × 채널 × 4 B`라 블록과 링 끝을 넘을 수 있다. 블록은 그 블록에서 나간 모든 payload가
TCP ACK된 뒤에만 재사용한다. 5000과 5002는 DMA를 공유하므로 동시에 하나만 수집한다.
5001의 `SET_LO`/`SET_RX`는 ICD 세션 밖에서 동작하며, 설정이 CONFIG와 달라지면 다음 START가 -5를 받는다.

검증 범위: `tools/test_icd_server.py`(WSL gcc)가 lwIP·DMAC 모델로 실제 `icd_server.c`를 돌리고,
나온 바이트를 `sdr_client.py`의 struct와 `iq_recording.parse_data`로 다시 해석한다.
보드 실측은 아직 없다. 특히 RX2 단독 레인, 이득 모드, 1.28배가 아닌 Fs의 PN 튜닝, 작은 BW,
작은 pkt_samples의 처리량은 하드웨어 확인이 필요하다. `sdr_live.py`의 FM 프리셋 Fs 2.4 MS/s는
최소 2.56 MS/s보다 낮아 -22를 받는다.

## PC에서 RX 모드 / BW 설정

| 모드 | RF BW 범위/채널 | 최대 Fs/채널 | 최대 총 CI16 payload |
| --- | --- | --- | --- |
| 1RX (RX1) | 2~20 MHz | 25.6 MSPS | 102.4 MB/s |
| 2RX (RX1+RX2) | 2~10 MHz | 12.8 MSPS | 102.4 MB/s |

RF BW를 입력하면 `Fs_Hz = ceil(BW_Hz × 32 / 25)`로 계산한다. 정수 Hz에서만 올림 오차가 있을 수
있다. FIR bypass를 유지하기 위해 현재 앱의 최소 Fs는 2.56 MSPS, 최소 BW는 2 MHz다.
BBPLL의 유한한 주파수 설정 간격과 정수 Hz 읽기값 때문에 적용 Fs는 요청에서 ±1 Hz 차이가
날 수 있다. 명령 입력은 BW×1.28을 유지하고, 적용값 검증과 스트림 헤더만 ±1 Hz를 허용한다.
응답·상단 표시·저장 데이터·수신률 계산은 실제 드라이버 읽기값을 사용한다.
AD9361의 두 RX는 LO/Fs/BW 설정을 공유한다. 2RX의 10 MHz 제한은 각 RX 채널에 적용된다.

새 `Debug/sdr.elf`를 Vitis에서 다운로드하고 PC 뷰어를 재시작한다. 기존 HDL은 네 scalar 경로와
4채널 패커를 포함하므로 XSA/bitstream 설계 변경은 없다. 2026-11-06 보드에서 2RX PN 검사와
BW 4 MHz / Fs 5.119999 MSPS의 30초 PC 연속 수신을 확인했다. RF 레벨/필터 응답 보정과는 별개다.

```powershell
Set-Location C:\02_projects\12_SDR\vivado_project\sdr\vitis\sdr\tools
python .\iq_stream.py 192.168.10.2 --channels 1 --bw 20000000
python .\iq_stream.py 192.168.10.2 --channels 2 --bw 10000000
```

GUI에서 `1 RX` / `2 RX`를 선택하고 `RF BW (MHz)`를 입력한 뒤 `Apply Fs / BW`를 누른다.
`Fs (MSPS)`는 자동 계산된 읽기 전용 입력이다. 2RX로 선택을 바꾸면 입력 BW가 10 MHz보다
큰 경우 10 MHz로 맞춰 표시한다. 전송은 Apply 버튼을 누를 때 수행한다.
2RX 수신 시 기본 `Plot Both`로 두 채널의 FFT를 위아래 별도 그래프에 동시에 표시한다.
위쪽 FFT는 RX1 파란색, 아래쪽 FFT는 RX2 주황색이며 주파수·진폭 범위를 같게 맞춘다.
파형과 산점도는 두 채널을 겹쳐 표시하며 범례로 구분한다.
`Plot RX1` / `Plot RX2` / `Plot Both`는 화면 표시만 바꾸며 두 채널의 TCP 수신은 계속한다.
Save block은 표시 채널 선택과 무관하게 모든 채널의 I/Q와 `rx_channels`, `channel_order`를 저장한다.

모드/속도/BW 변경은 기존 TCP 데이터 세션을 닫고 DMA가 정지한 다음 적용한다. 채널 수 변경은
AD9361을 재초기화하므로 공백이 생긴다. 현재 RX/TX LO를 보존하고 목표 Fs에서 RX/TX PN 검사를
수행한다. 2RX에서는 네 scalar 경로 I1/Q1/I2/Q2를 모두 검사하고 `TUNE_RATE`의 ch0~ch3에 출력한다.
성공 시 해당 모드의 AXI R1_MODE, DAC RATE, 채널 enable과 TX ZERO를 복원한 뒤 새 세션을 연다.
실패하면 이전 모드/클록/BW로 복구하고 재검증한다. 복구까지 실패하면 `config_ready=0`으로 수집을 막는다.

RX 타이밍 검사 실패 후 복구할 때 PRBS 테스트 패턴이 다시 켜질 수 있던 드라이버 상태 복원 오류를
수정했다. BIST 레지스터뿐 아니라 `bist_config` / `bist_prbs_mode` 소프트웨어 상태도 함께 복원한다.
이전 펌웨어에서 실패 후 두 채널이 ±2048 범위의 거의 같은 패턴/RMS를 보이면 새 ELF로 앱을
재시작한다. 최초 Fs/BW 적용 실패 원인은 별개이며 UART의 RX/TX `TUNE_RATE`와 `RX_CONFIG_FAIL`로
확인한다. `rollback=0`은 복구 함수의 반환값이며 실측 RF 수신 정상 판정은 아니다.
각 RX/TX 지연 스캔 직전 `TUNE_CLOCK`에 BBPLL/ADC/HB/출력 클록을, `TUNE_PORT`에
채널 모드·필터·인터페이스·BIST 상태를 출력한다. 요청 Fs와 실제 드라이버 읽기값을 함께 비교한다.
빠른 32개 지연 조합에서 통과점이 없으면 clock/data 각각 16단계의 전체 256개 조합을 검사한다.
가장 큰 정사각형 통과 영역의 중앙을 선택하고 PN을 세 번 더 확인한다. 결과는 `TUNE_FULL`에
`pass`, `square`, `clock_delay`, `data_delay`, `verified`로 출력한다. 통과점이 없거나 재검증에
실패하면 LVDS RX의 DATA_CLK 극성(`INVERT_DATA_CLK`)을 바꿔 같은 전체 검사를 수행한다.
통과한 극성을 보존하고 TX PN도 반드시 통과해야 허용한다. 실패하면 이전 극성·지연값·모드로
복구한다. UART의 `TUNE_CLOCK_POLARITY`가 선택 변경을 나타낸다. ADC/HB 정책과 Fs/BW 관계는 유지한다.
PC 오류 응답에도 `stage`, `failed_adc_hz`, `failed_fs_hz`를 포함하며 복구 전 최초 실패 상태를 보존한다.

2026-11-06 실보드 검증: 수정 전 2RX BW 10/8/6 MHz는 통과하고 5/4/3/2 MHz는 PN 실패했다.
DATA_CLK 극성 탐색 추가 후 이 7개 설정이 모두 RX/TX PN 검사를 통과했다. 1RX BW 20/10/6/4/2 MHz와
저속→고속 복귀, 1RX↔2RX 전환도 통과했다. 2RX BW 4 MHz의 PC 30초 수신은 약 40.961 MB/s,
보고 overflow/starvation=0이었다. FPGA 샘플 타임스탬프가 없어 물리 샘플 단위 무손실을 증명하지는 않는다.
검증 자료: 저장소 루트 `tmp/live_rx2_bw4_30s.json`, `tmp/live_profile_transitions.json`.

뷰어를 닫고 설정만 변경하거나 조회할 때:

```powershell
python .\set_rx.py 192.168.10.2 --channels 1 --bw 20000000
python .\set_rx.py 192.168.10.2 --channels 2 --bw 10000000
python .\set_rx.py 192.168.10.2 --bw 5000000  # 현재 RX 수 유지, Fs 6.4 MSPS
python .\set_rx.py 192.168.10.2                # STATUS 조회
```

`--channels` 생략 시 STATUS에서 현재 RX 수를 조회한다. BW도 생략하면 현재 BW를 사용한다.
모드만 2RX로 바꾸는데 기존 BW가 10 MHz를 넘으면 CLI는 거절하므로 BW를 함께 지정한다.
`--fs`는 호환 옵션으로 남지만 BW×1.28과 일치해야 한다. 범위를 벗어난 설정은 PC와 보드 모두 거절한다.
다른 프로그램의 활성 스트림이 있으면 보드는 EBUSY로 거절하며, 이 뷰어는 데이터 세션을 닫고 재시도한다.

제어 명령은 `SET_RF <RX수:1|2> <BW_Hz>\n`이다. 성공 응답 예:
`OK fs_hz=12800000 bw_hz=10000000 rx_channels=2 config_ready=1`.
기존 `SET_RX <Fs_Hz> <BW_Hz>`도 현재 RX 모드에서 비율과 한도를 만족할 때만 허용한다.
STATUS는 `rx_channels`와 실제 드라이버 Fs/BW/LO를 반환한다. 이 값은 실측 RF 차단 주파수가 아니다.

1RX는 기존 IQC1 v1 64-byte 헤더와 I1,Q1 payload를 유지한다. 2RX는 IQC2 v2 64-byte 헤더를
사용하고 flags bit 8을 1로 설정한다. 2RX payload는 little-endian int16
`I1[n],Q1[n],I2[n],Q2[n],I1[n+1],...` 순서다. samples/first_sample은 **채널당 복소 샘플 수/번호**다.
모든 블록은 262,144 bytes이며 2RX에서는 채널당 32,768 samples다. 헤더의 Fs/BW도 채널당 값이다.
PC는 한 세션 안에서 모드나 RF 값이 바뀌면 오류로 중단한다.

빌드/호스트 시험은 실보드 RX2 수신 또는 무손실 전송의 증거와 구분한다. 실보드에서는 2RX PN 통과,
각 RX 포트에 다른 톤을 넣었을 때의 채널 분리, PC 수신량과 overflow/starvation을 확인해야 한다.

검증 명령(PC Python / WSL Python 3 + GCC):

```powershell
python -m unittest discover -s .\tools -p test_iq*.py -v
python -m unittest discover -s .\tools -p test_process_receiver.py -v
python -m unittest discover -s .\tools -p test_recent_payload.py -v
python -m unittest discover -s .\tools -p test_rf_settings.py -v
```

```bash
cd /mnt/c/02_projects/12_SDR/vivado_project/sdr/vitis/sdr
python3 tools/test_rx_config.py
python3 tools/test_fixed_rate_tuning.py
python3 tools/test_tcp_control.py
python3 tools/test_rx_stream.py
gcc -std=c11 -Wall -Wextra -Werror -Isrc tools/test_lo_command.c src/lo_command.c -o /tmp/sdr-control-test
/tmp/sdr-control-test
```

## Headless 약 101 MB/s에서 ring full이 난 결과와 캐시 변경

현재 저장된 `continuous_uncached_30s.json`은 uncached 8 MiB 버전도 15.25초에
ring full로 중단됐음을 보여준다(1,540,882,432바이트, 수신 구간 평균 약 101.45 MB/s).
초반 10초의 102.4 MB/s 로그만으로 30초 완료를 판정하지 않는다.

현재 기본은 uncached 링을 64 MiB로 확대한 진단 버전이다. 약 655 ms의 payload를
수용해 이전 8 MiB/약 82 ms보다 짧은 TCP 정체를 흡수할 여유를 준다.
이는 지속 전송 속도를 높이는 변경이 아니므로 큰 버퍼로 중단만 늦춰진 경우를 걸러내야 한다.
MSS/TCP window/send buffer와 RF 설정은 그대로 유지했다. 이전 8 MiB ELF/소스/보고서는
`C:\02_projects\12_SDR\tmp\uncached_ring32_baseline_20261105`에 보관했다.

새 ELF를 올리면 `RX_CACHE ... bytes=67108864`, `STREAM_START ... buffers=256`을 확인한다.
먼저 같은 headless 조건으로 300초 검사하고, 완료 후 UART의 `STREAM_FLOW`도 함께 확인한다.

```powershell
python .\iq_stream.py 192.168.10.2 --lo 1000000000 --no-gui --seconds 300 --report .\continuous_ring64_300s.json
```

`STREAM_FLOW`는 종료/오류 때만 출력하며 수집 중 UART 출력 부하는 추가하지 않는다.
`ring_peak`는 최대 점유 블록 수, `ring_used`는 종료 시점의 DMA/TCP 소유 블록 수다.
정상 파이프라인에도 진행 중 DMA 3개 정도가 포함되므로 0이 기준은 아니다.
최대 점유가 올라갔더라도 끝에 작은 값으로 회복하는지, 300초간 오류 없이 유지하는지 확인한다.
장기 평균 속도 부족으로 점유가 계속 증가하는 경우는 버퍼 확대로 해결한 것이 아니다.

`max_block_ack_gap_us`는 완전한 블록의 ACK 사이 최대 간격이며 패킷 RTT가 아니다.
`nrtx_observed_max`/`dupacks_observed_max`는 DMA 완료 때와 오류 직전 관측한 lwIP 값의 최댓값으로,
전체 재전송 횟수는 아니다. `snd_wnd`/`cwnd`는 마지막 관측값이다.
`write_err_mem`, `output_errors`, `sndbuf_empty_polls`도 함께 기록해 송신 큐/출력 정체를 구분한다.
8/64 MiB와 cached/uncached 네 조합에서 링 wrap, ACK 수명, MMU 범위와 오류 처리를 시험한다.
새 기본 이미지의 실제 보드 결과는 아직 없다.

사용자 측정은 화면 없는 수신도 약 4.31초/435,683,328바이트 후 ring full로 중단됐고,
수신 구간 평균은 약 100.97 MB/s였다. 목표 102.4 MB/s를 지속적으로 배출하지 못했으므로
GUI 분리만으로 연속 수집이 달성되지는 않았다. overflow/starvation 0은 이 ring full을
성공으로 바꾸지 않는다. 변경 전 워크스페이스 ELF/소스/PC 결과는
`C:\02_projects\12_SDR\tmp\continuous_cache_baseline_20261105`에 보관했다.

앞선 캐시 비교에서는 Fs/BW, 8 MiB 링, 256 KiB 블록,
MSS/window/네트워크 설정을 유지했다. 현재 후속 버전은 uncached 정책을 유지하며 링 여유만 늘렸다.
기존 BSP `emacps_sgsend()`는 각 pbuf 송신 때
`Xil_DCacheFlushRange()`를 호출하고, Cortex-A9의 구현은 L1/L2를 32-byte line 단위로 처리한다.
기존 앱의 블록 완료 invalidate와 합쳐 payload 크기에 비례하는 캐시 작업이 발생했다.

기본 ELF는 링을 1 MiB 경계에 정렬하고 현재 64개 A9 section만 `NORM_NONCACHE`로 설정한다.
변경 전 dirty BSS를 먼저 실제 BSP 함수로 flush하고, 모든 section 설정이 끝난 뒤에만
uncached 상태를 활성화한다. DMA 완료 뒤에는 메모리 barrier를 유지한다.
링의 page에는 heap/stack/TCP 헤더가 포함되지 않도록 링 시작과 크기를 1 MiB 배수로 맞췄다.

GNU ld의 [--wrap](https://sourceware.org/binutils/docs/ld/Options.html)으로 GEM의 외부
`Xil_DCacheFlushRange` 호출을 앱 wrapper에 연결했다. **범위 전체가 이미 uncached로 설정된
링 안에 있을 때만** 생략하고, 나머지는 원래 BSP 함수를 호출한다.
생략 경로에도 GEM TX descriptor 게시 전의 메모리 barrier는 유지한다.
단순히 DMA가 쓴 데이터라는 이유만으로 cached 메모리의 유지 작업을 생략하지 않는다.
설치 SDK나 BSP 소스는 수정하지 않았다. 이 ELF의 실제 GEM 호출 대상도 objdump로 확인했다.

UART에서 다음으로 새 이미지 적용을 확인한다.

```text
RX_CACHE policy=uncached base=0x........ bytes=67108864 section_bytes=1048576
STREAM_START ... cache=uncached ...
```

연결이 끝나면 `STREAM_CACHE`가 payload flush 요청 횟수/바이트와 생략 횟수를 출력한다.
이는 캐시 작업량 진단값이며 TCP 수신 바이트나 무손실 증거가 아니다.
호스트 시험은 초기 flush→MMU 전환 순서, 링 크기에 맞는 section 정렬, 범위 밖/겹침/과대 길이 보호,
실제 외부 심볼 wrap, ACK 이전 재사용 금지 및 기존 오류 처리를 cached/uncached 양쪽에서 검사한다.

빌드는 완료했지만 실제 보드의 속도 개선은 아직 측정하지 않았다. 새 ELF를 올린 뒤
같은 PC/케이블에서 아래 30초 headless 명령을 먼저 실행한다. 통과하면 300초와 GUI를 비교한다.
버퍼를 늘려 중단 시간을 늦추는 것과 지속 전송률 개선을 구분한다.

```powershell
Set-Location C:\02_projects\12_SDR\vivado_project\sdr\vitis\sdr\tools
python .\iq_stream.py 192.168.10.2 --lo 1000000000 --no-gui --seconds 30 --report .\continuous_uncached_30s.json
```

재빌드할 때 기본은 `Debug/sdr.elf`(uncached)다. 같은 코드의 cached 비교본은 별도 파일로 만든다.

```powershell
Set-Location C:\02_projects\12_SDR\vivado_project\sdr\vitis\sdr
.\tools\build.ps1 -CachedRing   # Debug/sdr_cached_ring.elf, 기본 sdr.elf는 덮어쓰지 않음
.\tools\build.ps1 -RingBlocks 32 # Debug/sdr_ring32.elf, 8 MiB 비교본
.\tools\build.ps1               # Debug/sdr.elf, uncached
```

`PLUTOSKY_STREAM_UNCACHED=0`은 비교용이며, 빌드/링크의 wrap 옵션도 두 모드에 공통이다.
GUI 빌드는 `makefile.defs`, 직접 빌드는 `build.ps1`에 `--wrap=Xil_DCacheFlushRange`를 저장했다.
새 정책은 펌웨어 변경이므로 이번에는 보드 ELF를 다시 다운로드해야 한다. XSA/bitstream 변경은 없다.

## 25.6 MSPS 연속 I/Q 실행

현재 수정본은 BSP 재생성과 ARM ELF 빌드까지 완료했다. Vitis에서 기존 실행을
Terminate한 뒤 sdr 프로젝트를 Refresh → Build → Run/Debug한다.
새 앱은 UART에 `IQ_LISTEN ... port=5002 protocol=IQC1_1RX_IQC2_2RX block_bytes=262144`을 출력한다.
Vitis가 예전 컴파일 옵션을 유지하면 최적화를 `-O2`로 설정하거나 아래 직접 빌드 스크립트를 사용한다.

PC PowerShell:

```powershell
Set-Location C:\02_projects\12_SDR\vivado_project\sdr\vitis\sdr\tools
python .\iq_stream.py 192.168.10.2 --lo 1000000000
```

전체 I/Q는 계속 읽고, 화면 파형/산점도/FFT만 기본 초당 5회 갱신한다.
GUI 모드는 별도 Python 프로세스에서 TCP를 수신한다. 표시용 최신 블록만 shared memory로
넘기며, 화면 그리기 동안에는 수신 프로세스의 GIL이나 공유 블록 잠금을 잡지 않는다.
화면이 느려지면 표시할 블록을 건너뛰고 TCP 수신은 계속한다. 새 패키지 설치는 필요하지 않다.
`--fps`는 표시 주기이며 수신 샘플레이트/전송률을 낮추지 않는다.
상단의 Fs/BW/LO는 각 블록에 포함된 보드 드라이버 읽기값이다.
FFT는 상대 ADC 진폭이며 dBm으로 보정되지 않았다. Save block 버튼은 표시 중인 한 블록만 저장한다.

연속 수신의 목표 payload는 `25,600,000 × 4 = 102,400,000 bytes/s`다.
먼저 화면 없이 30초 측정하고, 이후 같은 조건으로 300초를 측정한다.

```powershell
python .\iq_stream.py 192.168.10.2 --lo 1000000000 --no-gui --seconds 30 --report .\continuous_30s.json
python .\iq_stream.py 192.168.10.2 --no-gui --seconds 300 --report .\continuous_300s.json
```

실제 PC 수신량을 매초 `RX ... MB/s / target 102.40`으로 출력한다.
JSON에는 받은 payload 바이트, 경과 시간, 블록 수, 세션별 RF 설정 및 오류 여부를 저장한다.
화면의 `PC payload (1 s)`는 현재 시각 직전 1초에 PC가 수신 완료한 I/Q payload 바이트를
1초로 나눈 값이다. RX1/RX2 합계이며 프로토콜/TCP 헤더를 제외한다. 시작 후 첫 1초는 값이
점차 올라가고, LO/BW 변경이나 수신 대기 중에도 갱신되어 1초 동안 수신이 없으면 0이 된다.
JSON의 `receive_1s_MBps`에 같은 최근 1초 값을 별도로 저장한다.
기존 JSON의 `receive_MBps`는 첫 블록과 마지막 블록 도착 사이의 평균 수신률로 유지한다.
첫 블록은 이 구간의 바이트 차이에서 제외한다. 연결 준비/초기 LO 변경 시간과
정지 후 대기 시간이 속도를 낮춰 보이지 않도록 한 값이며, 초기 짧은 구간은 변동할 수 있다.
기존 JSON의 `payload_MBps`/`elapsed_seconds`는 준비와 종료를 포함한 전체 실행 구간 값으로 유지한다.
시간 측정에는 Windows의 고해상도 `perf_counter`(QPC)를 사용한다.
LO 재설정 사이의 공백은 수신 구간 평균에도 포함된다. 지속 속도 판정에는 30/300초 결과를 사용한다.
보드 오류/블록 순서 오류/끊긴 payload에서는 STOPPED와 함께 종료 코드 1을 반환하며 자동 재시작하지 않는다.
측정 종료나 창 닫기는 TCP 5002 연결을 닫아 DMA를 멈춘다.

LO 변경은 뷰어의 MHz 입력창에서 한다. 현재 데이터 연결을 닫고, TCP 5001로 LO를 변경한 뒤
새 데이터 세션을 시작한다. 이때 의도적인 수집 공백이 발생하며 JSON에 별도 세션으로 기록한다.
다른 프로그램이 연속 수집 중에 SET_LO나 IQ 스냅샷을 요청하면 `ERR status=-16`(EBUSY)로 거절한다.
STATUS는 읽을 수 있으며 `stream_active`, 마지막 `stream_fault`도 반환한다.

### DDR ring full 화면이 나온 경우

이 오류는 ADC 수집보다 TCP 경로의 배출이 늦어 설정된 DDR 링을 채웠다는 뜻이다.
PC 수신, TCP window/ACK, 보드의 TCP/캐시 처리 모두 원인이 될 수 있으며,
오류 문구만으로 PC 성능 부족이라고 단정하지 않는다. 버퍼 크기만 늘리는 것은
지속 속도 부족을 해결하지 못한다.

이전 GUI는 같은 Python 프로세스의 스레드에서 수신해 화면 그리기의 GIL 지연을 받을 수 있었다.
현재 GUI는 수신을 별도 프로세스로 분리했다. 이 수정은 PC 프로그램만 바꾸므로 보드 ELF 교체가 필요 없다.
기존 창을 닫고 `iq_stream.py`를 다시 실행한다. 오류가 반복되면 위 `--no-gui --seconds 30`
결과로 화면 부하와 공통 TCP/DMA 경로의 문제를 구분한다.

로컬 모의시험은 102.4 MB/s로 보낸 400블록을 대상으로 화면 쪽 Python GIL을 250ms
계속 잡고, 표시 블록을 읽지 않는 상황에서도 별도 프로세스가 전체 104,857,600바이트를
수신함을 확인했다. 이는 실제 SDR 보드의 연속 전송 성능을 측정한 결과가 아니다.

## 연속 DMA 동작과 검증 범위

기존 XSA의 RX DMAC는 FIFO→memory이며 하드웨어 cyclic 지원이 꺼져 있다.
`rx_stream.c`는 레지스터 큐를 이용해 최대 3개 전송을 미리 제출한다. 4개 하드웨어 ID를
재사용할 때는 SUBMIT handshake가 끝난 후에만 DONE을 해석한다.
매 블록마다 DMA를 stop/start하거나 완료를 blocking wait하지 않는다.
동작은 현재 로컬 HDL과 [ADI AXI DMAC 문서](https://developer.analog.com/docs/hdl/library/axi_dmac/)의
TRANSFER_SUBMIT/TRANSFER_ID/TRANSFER_DONE 규칙을 기준으로 했다.

이전에 정지한 FIFO를 비우기 위해 연결 직후 첫 두 256 KiB 블록은 버린다.
첫 블록 완료 때 로컬 `up_adc_common.v`의 sticky overflow 레지스터 `0x88` bit 2를 W1C로 지운다.
두 번째 블록은 앞 블록의 DDR 완료 전에 이미 수집을 시작할 수 있어 함께 버리며,
그 이후 overflow는 지우지 않는다. 세 번째 블록부터 세션의 블록 0으로 보낸다.
수신이 느리면 링을 덮어쓰거나 조용히 샘플을 버리지 않고 오류로 중단한다.

`IQC1`(1RX) / `IQC2`(2RX)는 64-byte little-endian 헤더 + CI16 payload다.
이는 포트 5000의 ICD 프로토콜과 별도의 개발용 데이터 프로토콜이다.

| Offset | 형식 | 내용 |
| --- | --- | --- |
| 0 | char[4] | IQC1 (1RX) / IQC2 (2RX) |
| 4 / 6 | uint16 / uint16 | version=1 또는 2 / header_bytes=64 |
| 8 / 12 | uint32 / uint32 | session / flags (data=1, terminal=0x80000000 OR fault, 2RX는 bit8=1) |
| 16 / 20 | uint32 / uint32 | 채널당 Fs Hz / RF BW Hz |
| 24 | uint64 | LO Hz |
| 32 / 40 | uint64 / uint64 | block sequence / first sample ordinal |
| 48 / 52 | uint32 / uint32 | 총 payload bytes / 채널당 complex samples |
| 56 / 60 | uint32 / uint32 | sticky overflow observations / DMA queue starvation |

Terminal 헤더에는 payload가 없다. fault는 2=ADC overflow, 4=DMA queue starvation,
8=DMA timeout, 16=DMA/configuration, 32=DDR ring full이다.
오류 직전 이미 완료된 블록을 먼저 보내고 마지막에 terminal 헤더를 보낸다.
연결이 직접 끊기면 PC는 payload/연결 오류로 보고한다.

sequence/first_sample은 소프트웨어가 DMA 전송 길이로 계산한 번호다. FPGA 샘플 카운터나
타임스탬프가 아니므로 번호 연속성만으로 실제 ADC 샘플 무손실을 증명하지 않는다.
PC의 약 102.4 MB/s 수신과 보드 overflow/starvation 0을 함께 확인해야 하며,
별도 PN/샘플 카운터 실험 전에는 샘플 단위 무손실을 확정하지 않는다.

호스트 시험은 실제 C 엔진의 ID handshake, 링/ID wrap, ACK 수명, ERR_MEM, overflow,
queue starvation, ring full, timeout, 연결 정리를 검사한다. PC 시험은 실제 로컬 TCP 분할,
순서/세션/오류 검출 및 표시 갱신이 느려도 모든 블록을 읽는 동작을 검사한다.

## 빌드

현재 플랫폼에는 `lwip211` 1.8 RAW API가 추가되어 있다.
Vitis의 `sdr` 프로젝트를 Refresh 한 후 Build 하거나, 아래 명령을 사용한다.

```powershell
Set-Location C:\02_projects\12_SDR\vivado_project\sdr\vitis\sdr
.\tools\build.ps1
```

출력은 `Debug/sdr.elf`, `Debug/sdr.map`이다. 직접 빌드 스크립트는 Vitis GUI 없이
설치된 ARM GCC(`-O2`)와 이 워크스페이스의 생성된 BSP 라이브러리를 사용한다.
플랫폼을 다시 생성해야 할 때에는 다음 명령을 먼저 실행한다.

```powershell
& C:\Xilinx\Vitis\2022.2\bin\xsct.bat .\tools\generate_platform.tcl
```

`.cproject`의 Debug/Release 컴파일러 설정에 앱/드라이버/board 헤더 경로와
`XILINX_PLATFORM`을 추가했고, 사용자 라이브러리에는 `lwip4`, `m`을 추가했다.
프로젝트 루트의 `makefile.defs`도 생성 Makefile에서 읽히므로, IDE가 BSP의
inferred 라이브러리 값을 다시 생성해도 lwIP 링크가 유지된다.
라이브러리 그룹은 앱 오브젝트 뒤에서 lwIP/Xilinx/libc의 상호 참조를 해결한다.
`tools/build.ps1`와 Vitis가 생성한 `Debug/Makefile`의 `sdr.elf` 타깃으로 링크를 검증했다.
Vitis GUI에서 버튼을 눌러 실행하는 동작은 별도 확인이 필요하다.

연속 전송용 BSP는 TCP send buffer/window=65,535, MSS=1460, mem_size=2 MiB,
TCP segment/pbuf reference pool=1024, RX pbuf pool=512, GEM TX/RX descriptor=256이다.
설정은 `tools/generate_platform.tcl`에 저장했으며 생성 헤더와 라이브러리를 함께 재생성한다.
앱 heap은 8 MiB이고 DDR 링은 별도 static BSS다. 생성된 lwipopts.h만 단독 수정하지 않는다.

## TCP LO 설정

PC Ethernet 어댑터를 같은 서브넷(예: `192.168.10.1/24`)으로 설정한다.
다른 장비와 IP/MAC 주소가 겹치면 `tcp_control.c`에서 변경한다.

```powershell
# 현재 드라이버 설정 읽기
python .\tools\set_lo.py 192.168.10.2

# RX LO를 1 GHz로 변경 (정수 Hz)
python .\tools\set_lo.py 192.168.10.2 1000000000
```

텍스트 명령은 ASCII `STATUS\n`, `SET_LO <integer_Hz>\n`, `SET_RX <Fs_Hz> <BW_Hz>\n`, `IQ\n`다.
한 번에 한 클라이언트를 지원한다. 처리 중인 명령이나 보낼 응답이 없는 기존 연결은 새 연결로 교체한다
(keepalive가 없어 끊긴 PC의 half-open 연결이 포트를 영구히 막지 않게). 응답 중이면 새 연결을 거절한다.
응답을 내보내지 못하는 동안 들어온 명령은 TCP 수신 창을 닫아 기다리게 하며 연결을 끊지 않는다.
`SET_RX`의 Fs는 BW×1.28 명목값과 ±1 Hz까지 받는다(STATUS 판독값을 그대로 돌려보낼 수 있게). 실제 설정은 명목값이다.
SET_LO 범위는 70 MHz~6 GHz이며
성공 시 `OK lo_hz=<driver_readback>\n`, 실패 시 `ERR status=<negative_errno> ...\n`를 응답한다.
STATUS는 LO/Fs/BW를 응답한다. TCP 분할/병합에 대응하도록 줄 단위로 명령을 조립한다.
LO 변경은 메인 루프에서 DMA 스냅샷 사이에 수행된다.
이 제어 포트는 같은 펌웨어의 ICD 서버(포트 5000)와 별도로 동작한다.

## PC I/Q 뷰어

최신 `Debug/sdr.elf`를 보드에 다운로드하고 실행한 후 PC PowerShell에서 실행한다.
현재 펌웨어는 UART에 `commands=SET_LO_Hz,SET_RX_fs_bw,STATUS,IQ`를 출력한다.

이미 실행 중인 이전 앱은 새 IQ 명령을 처리하지 못한다. Vitis에서 기존 실행을 Terminate하고,
`sdr` 프로젝트를 Refresh → Build한 다음 기존 보드 실행 구성으로 다시 Run/Debug한다.
UART의 `READY`와 위 IQ 명령 목록을 확인한 뒤 뷰어를 시작한다.

```powershell
Set-Location C:\02_projects\12_SDR\vivado_project\sdr\vitis\sdr\tools
python .\iq_view.py 192.168.10.2 --lo 1000000000
```

현재 PC의 NumPy/Matplotlib/Tk 설치를 확인했다. 다른 Python 환경에서는
`python -m pip install -r requirements-iq.txt`로 NumPy와 Matplotlib를 설치한다.
Linux IIO나 libiio 설치는 이 뷰어에 필요하지 않다.

화면은 I/Q 시간 파형(처음 2,048개), I/Q 산점도(처음 4,096개),
16,384점 Hann FFT를 표시한다. FFT X축은 LO를 포함한 RF MHz이며,
Y축은 coherent-gain 보정한 복소 FFT 진폭의 `dB re 1 ADC count`다.
dBm이나 보정된 수신 전력으로 해석하지 않는다.
LO 입력 단위는 MHz이고 Apply LO 버튼/Enter로 적용한다. 상단의 LO/Fs/BW는
각 스냅샷의 보드 드라이버 읽기값이다. Remove DC는 FFT에만 평균 제거를 적용한다.
Save snapshot은 현재 작업 폴더의 `captures`에 I/Q와 RF 메타데이터를 NPZ로 저장한다.

기본 요청 간격은 최대 초당 5회(`--fps 5`)다. 한 블록은 0.640 ms의 샘플이며
업데이트 사이에 수집 간격이 있다. 표시하는 PC payload kB/s는 실제 수신한 블록 바이트를
PC 경과 시간으로 나눈 값으로, 연속 수집 성능을 뜻하지 않는다.
한 TCP 연결을 사용하므로 뷰어 실행 중 LO는 이 창에서 변경한다.

IQ 응답은 다음 ASCII 헤더와 정확히 `bytes` 바이트의 little-endian I16,Q16 데이터다.

```text
IQ1 seq=77 fs_hz=25600000 bw_hz=20000000 lo_hz=1000000000 samples=16384 bytes=65536 fmt=ci16le gaps=1\n
[65536 bytes: I0,Q0,I1,Q1,...]
```

seq는 수집 블록 번호이며 연속 샘플 인덱스가 아니다. 모든 바이너리 바이트가
`tcp_write(..., TCP_WRITE_FLAG_COPY)`에 성공적으로 복사되기 전에는 DMA 버퍼를
다시 사용하지 않는다. 버퍼 부족 시 오프셋을 유지하고 다음 poll에서 재시도한다.
IQ 전송 뒤에 다음 LO/STATUS 응답을 큐에 넣어 텍스트가 바이너리에 끼지 않도록 한다.

하드웨어 없이 화면을 확인할 때는 `python .\iq_view.py --demo`를 사용한다.
이 경우 화면에 DEMO 표시가 나오며 실제 보드 데이터가 아니다.

PC 프로토콜/FFT 테스트 8개, 실제 C RAW 콜백의 분할 전송·송신 버퍼 부족·DMA 버퍼 수명·
명령 순서 테스트, 명령 파서 21개 케이스를 통과했다. 이 테스트는 보드의 I/Q 수신 증거와 구분한다.

## 보드 PHY 처리와 검증 경계

`src/board/xemacpsif_physpeed.c`와 `xemac_ieee_reg.h`는 Vitis 2022.2의
`ThirdParty/sw_services/lwip211_v1_8/src/contrib/ports/xilinx/netif`에서 복사했다.
설치된 도구나 생성 BSP를 수정하지 않고 앱의 PHY 구현이 링크되도록 했다.
Realtek ID2가 `0xC91x`이면 RTL8211F의 page `0xA43`, register `0x1A`에서
속도를 읽고 원래 page를 복원한다. 다른 PHY 경로는 원본을 유지했다.
`src/board/debug.h`는 BSP의 unqualified include를 처리하는 작은 헤더다.

빌드 성공은 보드 동작 증거가 아니다. UART에서 SPI 제품 ID, 초기화 성공,
`APPLIED ... fs_hz=25600000 bw_hz=20000000 ... r1_mode=1`,
`RTL8211F ...`, `TCP_LISTEN ...`, `CAPTURE ...`, `READY ...`를 확인한다.
APPLIED는 no-OS 드라이버 readback이며 물리 클록 측정이 아니다.
실제 RF 신호의 주파수/스펙트럼과 TCP 명령 적용 여부는 보드에서 검증해야 한다.

## RX 튜닝 실패 진단

`app_config.h`의 `PLUTOSKY_TUNE_DIAGNOSTICS=1`은 로컬 no-OS 사본
`ad9361_conv.c`, `ad9361_api.c`의 진단 출력을 활성화한다.
튜닝 검사와 실패 처리는 유지하며, `TUNE_RATE`에 각 검사 속도의 통과 후보 수와
FPGA common/channel 상태를 출력한다. ADI 기본 튜너는 25/40/61.44 MSPS 결과를
합산한다. 보드 로그에서는 25 MSPS에 8/32 후보가 통과했고, 40/61.44 MSPS에는
통과 후보가 없어 초기화가 실패했다.

현재 앱은 부팅 시 `PLUTOSKY_RX_SAMPLE_RATE_HZ=25600000`을 Fs 설정과 튜닝에 함께 사용한다.
`TUNE_POLICY fixed_rate_hz=25600000 strict=1`에 이어 RX/TX의 PN 검사를 목표 속도에서
수행한다. 고속 전체 범위를 보증하는 설정이 아니며, 25.6 MSPS 통과 여부도 재실행 로그로
확인해야 한다. ADI 원본의 `max_freq=0` 경로는 실패 코드를 0으로 바꾸므로 사용하지 않는다.
목표 속도의 PN 검사가 실패하거나 클록 체인 설정이 실패하면 초기화를 중단한다.
부팅 이후 `SET_RX`로 Fs를 바꾸면 새 목표 속도에서 동일하게 엄격한 PN 검사를 수행한다.

- `pass`: 해당 속도에서 검사한 지연 후보 32개 중 통과한 개수.
- `common_bad`: FPGA ADC STATUS bit 0이 0이었던 후보 개수(RX 검사).
- `ch0_bad`, `ch1_bad`: I/Q 채널 상태가 0이 아니었던 후보 개수.
- `common_or`, `ch0_or`, `ch1_or`: 후보 검사에서 관찰한 상태 비트의 OR.
- `r1_ctrl`: FPGA RX 코어 모드 제어 레지스터.
- `AD9361_POST_SETUP_FAIL`: 상위 init의 일반적인 -ENODEV 반환 전 실제 실패 코드.

이 진단 ELF는 HDL이나 XSA를 바꾸지 않는다. 원인 판정에는 재실행한 UART 로그가 필요하다.
