# ICD v1 수신 소프트웨어와 대역폭

2026-10-31 소스 구현/로컬 시험 기준. 기존 단순 수신 프로그램을 확장했다.
이 버전의 보드 설치와 RF 성능 시험은 아직 수행하지 않았다.

2026-11-02 목표 갱신: **유효 BW 10 MHz/ch**, 2 RX는 각 Fs 12.8 MS/s,
1 RX는 Fs 25.6 MS/s로 변경한다. 두 모드 모두 본문 102.4 MB/s이며 새 FIR 적용은 보류한다. [10 MHz 설계와 가능성 판단](bw10m-design.md)에
필터 후보, 링크 예산, 새 프리셋과 미검증 항목을 정리했다. RF 필터 설정과 유효 BW는 구분한다.

## 구현 기능

| 요구사항 | 실행 경로 | 구현 내용과 범위 |
| --- | --- | --- |
| RX-01 설정 | `sdr_live.py`, `sdr_client.py` | 주파수, Fs, RF BW, RX1/RX2/둘 다, manual/slow_attack/fast_attack, 수동 이득. 설정 적용 시 STOP ACK 후 재접속. 실제 적용값은 보드 APPLIED 로그에서 확인 |
| RX-02 수신 | GUI/CLI + `my_sdr` | CONFIG → START → CI16 DATA → STOP ACK. 유한/연속/지정 시간 수신, 2 RX 인터리브 |
| RX-03 표시 | `sdr_live.py` | I/Q, Hann FFT, 워터폴, 표시폭, DC 제거, 기준 스펙트럼 비교. 2 RX는 동시에 받고 선택한 하나를 표시 |
| RX-04 저장 | GUI 녹화 파일 / CLI `--out` | 원시 `.cs16` 또는 정규화 `.cf32` + 같은 이름의 `.json`. 채널 순서, 요청 설정, 시작 시각, 샘플 수, 불연속, 완료/실패 기록. 기존 파일 덮어쓰기 거부 |
| RX-05 상태 | GUI/CLI, `sdr_benchmark.py` | 연결/설정/수신 오류, MB/s, MS/s/ch, seq 검증, first_sample 불연속. FPGA/DMA 유실은 미확인으로 표시 |
| RX-06 신호 선택 | `sdr_replay.py` | 저장 I/Q에서 RX 선택, RF 주파수 지정, 복소 주파수 이동, 채널 LPF, 정수 간인, `.cf32` 추출 |
| RX-07 복조 | GUI FM / replay AM·FM | GUI: Fs 2.4 MS/s FM 모노 스피커. 파일: 다양한 정수 Fs에서 AM/FM → 48 kHz/16-bit 모노 WAV. 필터/위상/간인/리샘플 상태를 블록 사이에 유지 |
| RX-08 재분석 | `sdr_replay.py` | 보드 없이 저장 데이터의 스펙트럼·워터폴·신호 추출·복조. 전체 파일을 RAM에 적재하지 않음. 그래프는 파일의 선택 프레임을 요약하며 실시간 속도 재생은 아님 |

현재 PC 구현 언어는 기존 코드와 같은 Python이다. `requirements.md`의 MATLAB 목표를 구현한 것은 아니다.
TX, 방향탐지, 다중 신호 동시 복조, 스테레오/RDS, 교정된 dBm 표시와 자동 재접속은 구현 범위에 없다.

## ICD 준수와 적용값 확인

기준은 `docs/ICD/SDR_ICD_v1.0.xlsx`이다. 원본 엑셀은 수정하지 않았다.
16 B 공통 헤더, 24 B CONFIG, 4 B START, 8 B ACK, 16 B DATA 설명부와 little-endian CI16을 사용한다.
`seq`는 각 송신 방향에서 연결마다 0부터 시작하며 모든 메시지에서 증가한다.
`first_sample`은 START마다 0부터 시작하는 **서버 전송 샘플 카운터**다.

`필드 정의!F7`의 magic 숫자와 바이트 예시에 오타가 있다. 기존 서버/클라이언트와 동일하게
숫자 `0x50524453`, wire bytes `53 44 52 50`을 사용한다.

ICD에는 GET_CONFIG/STATUS/CAPABILITIES가 없다. 호환성을 유지하며 새 메시지는 추가하지 않았다.
성공 ACK만으로 보드의 실제 LO/Fs/BW를 알 수 없으므로 녹화 메타데이터는 `requested`와
`applied: null`을 구분한다. 재분석 주파수 축/필터 설정과 벤치마크 기대 데이터율도 요청 Fs 기준이다.
실제 보드의 `APPLIED in_voltage_sampling_frequency=...` 등을 함께 보관해야 한다.
메타데이터를 임의의 적용값으로 채워 넣지는 않는다.

## 최대 BW 해석

| 구분 | 값 | 의미 |
| --- | --- | --- |
| AD9361 수신 주파수 | 70 MHz ~ 6 GHz | 칩 사양. 보드별 RF 경로 특성은 별도 |
| AD9361 최대 RF 채널 BW | 56 MHz | 칩 아날로그 필터 범위. PC 전송 BW 보장값이 아님 |
| AD9361 최대 복소 Fs | 61.44 MS/s/ch | 설정/펌웨어/데이터 경로 검증이 필요 |
| 현재 개발 목표, 2 RX | 유효 BW 10 MHz/ch, Fs 각 12.8 MS/s | I/Q 본문 합계 102.4 MB/s = 819.2 Mb/s. RF 필터 초기값 12.8 MHz, 보상/보드 검증 필요 |
| 현재 개발 목표, 1 RX | 유효 BW 10 MHz, Fs 25.6 MS/s | I/Q 본문 102.4 MB/s = 819.2 Mb/s. RF 필터 초기값 12.8 MHz, 보드 검증 필요. 새 FIR 적용 보류 |
| 1GbE, 1 RX 원시 I/Q | Fs < 31.25 MS/s | 4 B/복소 샘플, 프로토콜/네트워크 오버헤드를 **제외한** 절대 상한 |
| 1GbE, 2 RX 원시 I/Q | Fs < 15.625 MS/s/ch | 같은 계산. 두 RX는 공통 LO/BW를 사용하며 서로 다른 두 대역을 독립 동조하는 기능이 아님 |

데이터율 계산은 `Fs × RX 수 × 4 bytes`이다. DATA 메시지당 추가 32 B가 있으며
TCP/IP/Ethernet 오버헤드도 발생한다. 샘플률과 RF 필터 BW는 다른 설정이다.
복소 샘플의 주파수 구간은 대략 중심 ±Fs/2지만, 필터 전이대역까지 포함한
평탄한 유효 대역폭은 이 값으로 보장할 수 없다.

### 전송 샘플량 조절

초당 본문 전송량을 결정하는 항목은 **출력 Fs, 활성 RX 수, 샘플 형식**이다.
현재 샘플 형식은 CI16으로 고정되어 있고, Fs와 RX 수는 CONFIG로 조절한다.
서버는 `fs_hz`를 IIO `in_voltage_sampling_frequency`에, `bw_hz`를
`in_voltage_rf_bandwidth`에 각각 적용한다. 적용 가능 범위와 정확한 값은 보드 드라이버에서 확인한다.

| 2 RX 설정 예 | I/Q 본문 전송량 | 의미 |
| --- | ---: | --- |
| 각 Fs 10 MS/s, RF BW 8 MHz | 80 MB/s | 이전 샘플률 목표 프리셋 |
| 각 Fs 10 MS/s, RF BW 2 MHz | 80 MB/s | RF 필터만 좁아지고 샘플 개수는 유지 |
| 각 Fs 5 MS/s, RF BW 2 MHz | 40 MB/s | 출력 샘플률을 낮춰 전송량도 감소 |

`pkt_samples`는 채널당 패킷 묶음 크기(1~65536)다. 크기를 줄이면 패킷 수가 늘어나며,
같은 Fs에서 초당 I/Q 본문 바이트 수는 같다. 패킷당 32 B의 ICD 헤더 오버헤드는 증가한다.
`n_blocks`/`--seconds`는 녹화 길이를 제한해 총 전송 바이트 수를 줄이며, 수신 중 데이터율과는 구분한다.
임의로 샘플을 버리면 앨리어싱이 생기므로 간인 전에는 해당 출력 Fs에 맞는 필터가 필요하다.

높은 획득 Fs를 유지하면서 더 좁은 신호만 전송하려면 AD9361 출력률 조절 또는 보드 PL/PS에서
DDC/LPF/간인 후 보내야 한다. **독립된 획득 Fs/전송 Fs를 갖는 보드 DDC는 아직 구현하지 않았다.**
현재 저장 파일 재생기의 PC 간인은 Ethernet을 거친 뒤에 실행되므로 보드 전송량을 줄이지 않는다.
GUI 표시폭을 줄이거나 화면 갱신률을 낮추는 것도 수신 데이터율을 바꾸지 않는다.
RF BW 8/16 MHz는 시험 시작값이며 항상 Fs의 80%로 고정되는 규칙은 아니다.
샘플률/필터 의존성은 [ADI 드라이버 문서](https://analogdevicesinc.github.io/linux/drivers/iio-transceiver/ad9361/)를 따른다.

| Fs (MS/s/ch) | 1 RX I/Q MB/s | 2 RX I/Q MB/s |
| ---: | ---: | ---: |
| 2.4 | 9.6 | 19.2 |
| 5 | 20 | 40 |
| 10 | 40 | 80 |
| 15.36 | 61.44 | 122.88 |
| 20 | 80 | 160 |
| 25 | 100 | 200 |
| 30.72 | 122.88 | 245.76 |
| 61.44 | 245.76 | 491.52 |

56 MHz 전 대역을 61.44 MS/s CI16으로 PC에 연속 전송하는 것은 1 RX도 1GbE를 초과한다.
더 넓은 관측 대역이 필요하면 PL에서 DDC/간인/FFT 후 전송하거나 더 빠른 링크가 필요하다.
주파수를 옮겨 순차 스캔하면 전체 탐색 범위는 넓어져도 동시 순시대역폭이 늘어나지는 않는다.

**현재 최대 지속 BW 측정값은 미확정이다.** 이번 세션에서 기존 주소 `192.168.10.2`의 SSH가
시간 초과되어 보드 Ethernet 링크 속도, 새 실행 파일, IIO/RF 경로를 측정하지 못했다.
기존 호스트 안내에 기록된 약 10 MB/s 환경이라면 산술상 Fs 상한은 1 RX 약 2.5 MS/s,
2 RX 약 1.25 MS/s/ch이며 추가 여유가 필요하다. 이는 과거 기록을 이용한 조건부 계산으로
현재 측정값이 아니다. 링크가 실제 1 Gb/s인지 먼저 확인한다.

공식 자료: [AD9361 제품 사양](https://www.analog.com/en/products/ad9361.html),
[AD9361 데이터시트](https://www.analog.com/media/en/technical-documentation/data-sheets/AD9361.pdf),
[IIO scan 형식](https://www.kernel.org/doc/html/v4.15/driver-api/iio/buffers.html).

## 실행 [Windows PowerShell, 저장소 루트]

```powershell
python -m pip install -r .\sw\host\requirements-live.txt
python .\sw\host\sdr_live.py --host 192.168.10.2
```

GUI의 개발 목표 버튼에서 **BW 10 MHz · 2 RX** 또는 **BW 10 MHz · 1 RX**를 고른 뒤
**수신 설정 적용**을 누른다. 두 모드 모두 102.4 MB/s의 I/Q 본문이 필요하다.
프리셋은 FM 듣기를 해제하고 RF 필터 BW는 임시 12.8 MHz, 표시폭은 10 MHz로 채운다.
설정값은 이후 직접 바꿀 수 있으며 실제 통과대역은 별도 검증한다.
버튼 선택만으로 접속/재설정하지 않는다. 초기 연결 확인용 기존 기본값과 FM 전용 Fs 2.4 MS/s는 유지한다.
녹화 파일을 지정하면 두 채널 전체를 저장하고, 표시/오디오 RX를 골라 한 채널을 분석한다.
입력/이득 모드/표시 RX 변경 후에는 수신 설정 적용을 누른다.
GUI에서 재시작/재설정할 때 기존 녹화 경로가 있으면 시각을 붙인 새 파일을 자동으로 선택한다.
CLI는 기존 파일을 거부하므로 새 이름을 지정한다. 녹화 칸을 비우면 저장을 끈다.
녹화는 모든 수신 블록을 디스크에 쓰므로 저장장치 속도도 지속 수신률에 영향을 준다.

```powershell
# 2 RX, Fs 10 MS/s/ch, BW 8 MHz: 10초 수신과 저장 (약 800 MB)
python .\sw\host\sdr_client.py --host 192.168.10.2 --profile rx2-10m --fc 89100000 --gain-mode manual --gain 30 --blocks 0 --seconds 10 --out .\captures\dual.cs16 --report-json .\captures\dual-report.json

# 1 RX, Fs 20 MS/s, BW 16 MHz: 파일 없이 10초 수신
python .\sw\host\sdr_client.py --host 192.168.10.2 --profile rx1-20m --fc 89100000 --blocks 0 --seconds 10

# BW만 2 MHz로 변경: Fs 10 MS/s/ch와 I/Q 본문 80 MB/s는 그대로
python .\sw\host\sdr_client.py --host 192.168.10.2 --profile rx2-10m --bw 2000000 --config-only

# 보드 없이 RX1 재분석
python .\sw\host\sdr_replay.py .\captures\dual.cs16 --channel 1 --plot

# 중심 89.1 MHz 캡처에서 89.2 MHz, 전체 폭 200 kHz 신호를 추출하고 FM WAV 저장
python .\sw\host\sdr_replay.py .\captures\dual.cs16 --channel 1 --signal-hz 89200000 --channel-bw 200000 --demod fm --wav .\captures\fm.wav --extract .\captures\fm-channel.cf32

# 캡처 저장 없이 샘플률별 TCP 수신 처리량 측정 (GUI 등 다른 수신 프로그램 종료)
python .\sw\host\sdr_benchmark.py --host 192.168.10.2 --channels 1,3 --rates 2.4,5,10,15.36,20,25,30.72 --seconds 10 --out .\captures\benchmark.json

# 현재 목표만 각각 시험 (수신율이 실측될 때까지 목표 성능은 미확정)
python .\sw\host\sdr_benchmark.py --host 192.168.10.2 --profile rx2-10m --seconds 30 --out .\captures\target-2rx.json
python .\sw\host\sdr_benchmark.py --host 192.168.10.2 --profile rx1-20m --seconds 30 --out .\captures\target-1rx.json
```

CLI 프리셋보다 명시한 `--fs`/`--bw`/`--ch`가 우선한다. 1 RX 프리셋에서 RX2만 쓰려면 `--ch 2`를 지정한다.
벤치마크의 `--profile`은 한 모드만 시험하며 `--rates`/`--channels`와 동시에 지정하지 않는다.
위 `rx2-10m`/`rx1-20m` 명령은 이전 샘플률 목표 예제이며 계속 지원한다.
새 유효 BW 10 MHz 목표에는 `rx2-bw10m`/`rx1-bw10m`을 사용한다.
벤치마크의 `--bw`는 RF 필터 설정을 변경하며 `--rate-tolerance`는 요청 수신률의 허용 오차를 정한다.

`captures` 폴더는 먼저 생성한다. `--seconds`는 블록 처리 사이에서 확인하므로 정확한 하드 제한 시간이 아니다.
STOP 요청 전에 전송된 DATA도 끝까지 검증/저장하고 ACK를 기다린다.
`.cs16`은 ADC 코드를 변형 없이 저장한다. `.cf32`와 분석 진폭은 기존 12-bit AD9361 경로에 맞춰
2048로 나눈 상대 진폭이며 교정된 전압/dBm은 아니다. IIO 유효 비트가 다른 장치는 추가 확인이 필요하다.
원본 녹화의 메타데이터는 확장자를 `.json`으로 바꾼 파일이고, 추출 신호는 별도 형식의 `.cf32.json`이다.
추출 신호 파일은 원본 녹화 재생기의 입력 형식과 구분한다.
인과 필터 지연/시작 과도 구간은 보존하며 끝단 필터 꼬리는 추가 출력하지 않는다.
샘플 번호가 끊긴 곳에서는 DSP 상태를 초기화하며 누락 시간을 오디오에 복원하지 않는다.

벤치마크 PASS는 지정 시간의 95% 이상, 요청 Fs 대비 수신률 95~105%, 정상 프로토콜,
전송 카운터 gap=0, STOP ACK 성공을 뜻한다. 결과는 **시험한 지점 중 최대 통과 설정**이며
미시험 구간의 최대값이나 RF 통과대역/감도/DMA 무손실 보장이 아니다.
정확한 실제 Fs는 보드 APPLIED 로그와 대조해야 한다. 한 번 통과한 설정은 더 긴 시험과
저장/복조/화면을 함께 동작시키는 시험으로 확인한다.

## 보드 빌드 [Windows PowerShell]

```powershell
$armGcc = 'C:\Xilinx\Vitis\2022.2\gnu\aarch32\nt\gcc-arm-linux-gnueabi\bin\arm-linux-gnueabihf-gcc.exe'
New-Item -ItemType Directory -Force .\tmp\icd-implementation | Out-Null
& $armGcc -std=c11 -O2 -Wall -Wextra -Werror -static -o .\tmp\icd-implementation\my_sdr.elf .\vivado_project\sdr\vitis\my_sdr\src\main.c .\vivado_project\sdr\vitis\my_sdr\src\tcp_server.c .\vivado_project\sdr\vitis\my_sdr\src\ps_server.c .\vivado_project\sdr\vitis\my_sdr\src\iio_rx.c
if ($LASTEXITCODE -ne 0) { throw 'ARM build failed' }
```

IIO 변환은 scan component별로 마스크/shift를 계산해 ARM 내부 샘플 루프의 나눗셈을 제거했다.
16-bit/shift=0인 성분은 변환을 생략한다. 실제 처리량 개선폭은 보드에서 측정해야 한다.
설치/서비스 교체/재부팅 검증은 [자동 실행 절차](autostart.md)를 따른다.
이번 산출물은 `tmp/icd-implementation/my_sdr.elf`이며 아직 보드에 설치하지 않았다.

## 검증

- Windows: `python -m unittest discover -s sw/tests -v`.
- Linux/WSL: `python3 -m unittest discover -s sw/tests -p test_sdr.py -v`.
- Windows에서 Linux C 서버 시험은 건너뛰며 해당 시험은 WSL에서 별도로 실행한다.
- 실제 TCP로 양쪽 서버의 CONFIG/START/STOP, 오류, scan 형식, 종료 정리, 지정 시간 2 RX 녹화,
  처리량 보고서와 벤치마크를 확인한다. 모의 I/Q와 임시 sysfs를 사용한다.
- DSP는 여러 Fs의 합성 AM/FM 1 kHz 복원, 임의 패킷 경계 일치, 인접 신호 억제,
  리샘플 기준값 비교를 확인한다. GUI는 재설정/종료, 2 RX 중 RX2 선택, AGC, 두 채널 녹화를 확인한다.
- 실보드 최대 지속 BW, 실제 RF 필터 통과대역, 감도, 교정 dBm, DMA 무손실은 미검증이다.

초기 확장 검증 결과: Windows 28개 통과(32개 Linux 전용 시험 skip), WSL 35개 통과
(공통 클라이언트 시험 3개 중복 포함), 고유 시험 총 60개 통과.
ARM ELF32 little-endian/EM_ARM 정적 빌드가 `-Wall -Wextra -Werror`에서 성공했다.
로그는 `tmp/icd-implementation/windows-tests.log`, `linux-tests.log`에 있다.
별도 합성 2 RX 녹화 → RX2 선택 → FM WAV/그래프 생성도 확인했다.
합성 입력의 1 kHz 오디오가 WAV에서 약 999.76 Hz로 검출되었으며 실제 RF 측정 결과는 아니다.

목표 프리셋 추가 후 검증: Windows 29개 통과, WSL 45개 통과(공통 클라이언트 시험 3개 중복),
고유 시험 총 71개 통과. 목표 CONFIG 적용, 명시한 BW 우선 적용, BW 변경 시 DATA 샘플 수 유지,
GUI의 선택/적용 분리와 목표별 벤치마크 옵션을 포함한다. 결과 로그는
`tmp/icd-implementation/target-windows-tests.log`, `target-linux-tests.log`에 있다.
프리셋 전달과 모의 TCP 시험 결과이며 보드의 80 MB/s 지속 전송을 입증한 것은 아니다.
