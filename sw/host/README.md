# PC 수신 프로그램

ICD 기능 확장, 2 RX 녹화/재분석, AM/FM WAV와 최대 BW 측정은
[현재 구현 스펙과 실행 방법](../../docs/implemented-spec.md)을 참고합니다.
`sdr_replay.py`는 저장 파일 분석, `sdr_benchmark.py`는 실제 연결의 수신 처리량 시험 도구입니다.

현재 개발 목표는 **유효 BW 10 MHz/ch**입니다. 2 RX는 각 Fs 12.8 MS/s/본문 합계 102.4 MB/s,
1 RX는 Fs 25.6 MS/s/본문 102.4 MB/s입니다. 새 프로그래머블 FIR 적용은 보류하고 기존 보드 필터 상태를 유지합니다.
[설계와 조건부 가능성 판단](../../docs/bw10m-design.md)을 참고합니다.
GUI의 개발 목표 버튼 또는 CLI `--profile rx2-bw10m` / `--profile rx1-bw10m`으로 선택합니다.
RF 필터 12.8 MHz는 보상/통과대역 검증 전 임시값이고 표시폭은 10 MHz입니다. BW만 낮추면 전송량은 그대로이고,
Fs를 낮춰야 초당 전송 샘플 수가 줄어듭니다. `--pkt-samples`는 패킷 묶음 크기입니다.
이전 샘플률 목표 프리셋 `rx2-10m`/`rx1-20m`도 CLI에서 유지합니다.

ICD 기반 PS 서버와 CONFIG-only 확인 절차는
[`sw/board/README.md`](../board/README.md)를 참고합니다.
`sdr_client.py --config-only`는 CONFIG와 ACK만 확인하며,
기존 `rx_capture.py`는 아래의 libiio 수신 경로입니다.

## 실시간 SDR 화면

보드에서 `/tmp/my_sdr -p 5000`을 실행해 둔 뒤 PC PowerShell에서 실행합니다.
Windows의 Python, NumPy, Matplotlib, Tkinter를 사용합니다. libiio 설치는 필요 없습니다.

```powershell
cd C:\02_projects\12_SDR
python .\sw\host\sdr_live.py --host 192.168.10.2
```

- 시작: CONFIG와 START를 보내고 RX1/RX2/둘 다 연속 수신합니다. 표시/오디오 RX 한 채널을 선택합니다.
- 수신 설정 적용: 기존 스트림의 STOP 응답을 받은 뒤 새 설정으로 재접속합니다.
  manual/slow_attack/fast_attack을 선택하며, 주파수·Fs·대역폭·이득은 보드가 지원하는 값이어야 합니다.
- 녹화 파일: `.cs16` 또는 `.cf32` 경로를 선택하면 전체 RX 데이터와 `.json` 설정을 저장합니다.
  빈칸이면 저장하지 않습니다. GUI 재설정/재시작 시 기존 파일이 있으면 시각을 붙인 새 이름을 사용합니다.
- 위쪽은 원본 I/Q 시간 파형, 가운데는 선형 전력으로 평활한 FFT, 아래는 워터폴입니다.
- 표시폭은 화면에 볼 주파수 폭입니다. Fs와 별개이며 전체 대역을 보려면 Fs와 같은 값으로 설정합니다.
- 최소/최대 dB와 눈금 적용은 그래프 및 워터폴의 표시 범위를 바꿉니다.
- 기준 저장은 현재 평균 FFT를 점선으로 보관합니다. 수신 설정이나 DC 제거를 변경하면 초기화합니다.
- 중지와 창 닫기는 STOP을 보내고 응답을 확인한 뒤 연결을 정리합니다.

### FM 방송 듣기

```powershell
python -m pip install -r .\sw\host\requirements-live.txt
python .\sw\host\sdr_live.py --host 192.168.10.2
```

실행 중이던 화면은 닫고 다시 엽니다. FM MHz에 방송 주파수(예: 서울 KBS CoolFM 89.1)를
입력하고 **FM 듣기**를 선택합니다. 시작 버튼을 별도로 누를 필요 없이 수신을 시작하거나
기존 스트림을 중지하고 설정을 바꿔 재연결합니다. Fs=2.4 MS/s, 대역폭/표시폭=0.6 MHz,
중심=FM 주파수+0.1 MHz로 설정됩니다. 예를 들어 FM 89.1을 들을 때 중심은 89.2입니다.
FM MHz는 들을 방송 주파수이고 중심 MHz는 하드웨어 LO 주파수입니다.
수동 RF 이득과 RX 채널은 현재 값을 사용합니다. Fs 설정이 보드에서 거부되면 오류와
보드 APPLIED 로그를 확인합니다.

음량 슬라이더는 재접속 없이 적용되며 왼쪽 끝은 음소거입니다. 초기 음량은 20%입니다.
다른 방송은 FM MHz를 바꾼 뒤 **수신 설정 적용**을 누르면 중심도 같이 이동합니다.
FM 듣기를 해제하면 오디오를 닫고 스펙트럼 수신을 계속합니다. 중지는 수신과 재생을 모두 멈춥니다.
PC의 기본 오디오 출력 장치로 48 kHz 모노를 재생하며, 장치가 없으면 오류를 표시합니다.
음성이 약하거나 잡음만 들리면 방송을 확인한 것으로 판단하지 않습니다. 자동 스켈치는 없습니다.

복조 경로는 주파수 이동 → 100 kHz 채널 LPF → 240 kS/s → 위상차 FM 복조 →
15 kHz 음성 LPF → 48 kHz → DC 제거/50 us 디엠퍼시스 → 스피커입니다.
스테레오 및 RDS는 복호하지 않습니다. 필터 상태, 발진기 위상과 다운샘플 위치를 패킷 사이에
유지하며, 화면에서 생략한 블록도 모두 오디오 복조에 사용합니다. 서버 샘플 번호가 끊기면
복조 상태와 재생 버퍼를 초기화합니다. 이 번호는 IIO 내부의 실제 손실을 검출하지 못할 수 있습니다.

재생 전 약 100 ms를 버퍼링하고 최대 500 ms로 제한합니다. 하단의 오디오 부족/초과는
재생 버퍼 및 오디오 장치 상태에 대한 카운터입니다. PC 수신량은 Fs=2.4 MS/s에서 I/Q 본문만
9.6 MB/s이며 TCP 헤더 등이 추가됩니다. 전송이나 처리 속도가 부족하면 소리가 끊길 수 있습니다.
기존 10 MS/s 설정은 본문 40 MB/s가 필요하므로, 측정된 약 10 MB/s 전송 환경에서 그대로
실시간 청취하기 어렵습니다. Fs를 낮춰도 DMA 내부 무손실이나 방송 수신을 보장하지 않습니다.

검증은 합성 FM의 1 kHz 음성 복원, 패킷 경계 일치, 인접 대역 억제, 재생 버퍼,
모의 TCP 보드의 모든 블록 처리와 GUI 재설정/종료를 포함합니다.
실제 RF 방송 음성 청취는 보드 및 안테나 연결 후 별도로 확인해야 합니다.

참고: [GNU Radio FM 복조](https://wiki.gnuradio.org/index.php/Quadrature_Demod),
[SciPy 스트리밍 필터 상태](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.sosfilt.html),
[sounddevice 출력 스트림](https://python-sounddevice.readthedocs.io/en/latest/api/streams.html).

FM 방송 확인은 다음 순서로 진행합니다.

1. 안테나가 연결된 RX 채널을 선택하고, 해당 지역에서 실제로 방송하는 주파수를 입력합니다.
   89.1 MHz는 기존 실습의 기본값입니다. 기본 Fs=10 MS/s, 대역폭=0.3 MHz,
   수동 이득=30 dB, 표시폭=1 MHz에서 시작할 수 있습니다.
2. 시작을 누르고 I/Q, FFT, 워터폴이 계속 갱신되는지 확인합니다.
3. 설정과 이득을 고정한 채 안테나를 분리한 상태에서 기준 저장을 누릅니다.
   안테나를 다시 연결했을 때 특정 대역이 기준보다 올라오는지 비교합니다.
4. 중심 부근의 피크가 DC인지 비교하려면 대역폭=1 MHz, 표시폭=2 MHz로 넓히고,
   중심 주파수를 89.1 -> 89.2 MHz처럼 조금 바꿔 수신 설정 적용을 누릅니다.
   실제 RF 성분은 절대 주파수 축에서 같은 위치 근처에 남고,
   수신기의 DC 성분은 새 중심 주파수를 따라 움직이는지 확인합니다.
   실제 방송 주파수가 다르면 그 주파수 주위에서 같은 방식으로 비교합니다.

안테나 연결에 따른 변화는 RF 반응을 확인하는 근거입니다.
특정 방송국의 신호라는 판정에는 주파수 일치와 복조 등 추가 근거가 필요합니다.
FFT 세로축은 진폭 1 기준 dB이며, RF 전력 dBm이나 SNR을 뜻하지 않습니다.
DC 제거는 FFT에만 적용되며 실제 0 Hz 성분도 제거할 수 있습니다.
주파수 축은 입력한 중심 주파수와 Fs를 기준으로 합니다. 실제 반올림된 값은 보드 APPLIED 로그에서 확인합니다.

수신 스레드는 모든 TCP 메시지를 읽고 화면에는 최신 블록을 약 10회/초 표시합니다.
워터폴 한 행은 표시 프레임 하나이며, 한 열에 여러 FFT bin이 있으면 최대값을 표시합니다.
gap은 서버가 보낸 샘플 번호의 불연속 횟수입니다. DMA 내부 손실을 직접 측정하는 값은 아닙니다.
화면 갱신률은 PC 성능에 따라 달라집니다. 파일 수신 CLI 등 다른 클라이언트는 먼저 종료합니다.

GUI 및 수신 시험은 로컬 TCP 모의 보드와 알려진 합성 신호로 수행합니다.
실제 보드에서의 연속 수신·안테나 반응 시험과 구분합니다.

```powershell
python -m unittest discover -s sw/tests -p test_sdr_live.py -v
python -m unittest discover -s sw/tests -p test_fm_audio.py -v
```

구현 참고: [Tk에 Matplotlib 삽입](https://matplotlib.org/stable/gallery/user_interfaces/embedding_in_tk_sgskip.html).

## 파일로 저장하고 분석

CONFIG와 DATA 수신이 확인되면 Windows PowerShell에서 파일로 저장합니다.
보드 서버는 계속 실행해 둡니다.

```powershell
python -m pip install numpy matplotlib
New-Item -ItemType Directory -Force .\captures | Out-Null
python .\sw\host\sdr_client.py --host 192.168.10.2 --fc 89100000 --fs 10000000 --bw 300000 --ch 1 --gain-mode manual --gain 30 --pkt-samples 2048 --blocks 20 --out .\captures\rx1.cf32
python .\sw\host\plot_spectrum.py .\captures\rx1.cf32 --fs 10000000 --lo 89100000 --nfft 8192
Invoke-Item .\captures\rx1.cf32.png
```

위 명령은 저장소 루트에서 실행합니다. 정상 수신 시 40960개의 복소 샘플을
float32 I, float32 Q 순서로 저장하며, 파일 크기는 327680바이트입니다.
파일에는 패킷 헤더와 주파수 메타데이터가 없으므로 그릴 때 fs와 lo를 지정합니다.
그림 위쪽은 처음 1000개 샘플의 I/Q 시간 파형, 아래쪽은 Hann 창을 적용한 FFT입니다.
FFT 세로축은 파일 진폭 1 기준 dB이며, 보정된 RF 전력 dBm을 뜻하지 않습니다.
클라이언트는 AD9361의 I/Q 정수값을 2048로 나누어 저장합니다.
중심의 DC를 제거한 FFT는 분석 명령에 --remove-dc를 추가해 확인합니다.
시간 파형은 원본을 표시합니다. DC 제거 시 실제 0 Hz 신호도 제거될 수 있습니다.
2채널로 저장했다면 분석에는 --ch 2를 사용합니다. 분석의 --ch는 파일의 채널 수입니다.

보드에서 libiio로 IQ를 받아 `.cs16` + `.json`으로 저장합니다.

- 설치와 사용 절차: [`docs/bringup.md`](../../docs/bringup.md) 0단계, 8~9단계
- 파일 형식: [`docs/interface.md`](../../docs/interface.md)

```bash
pip install -r sw/host/requirements.txt
```

```bash
python sw/host/rx_capture.py --uri ip:192.168.1.10 --lo 1842.5e6 --fs 5e6 --seconds 0.5 --out captures/test --plot
```

전체 옵션은 `python sw/host/rx_capture.py --help`로 확인합니다.
