# ICD 기반 PS 서버와 CONFIG 확인

과거 Linux용 Vitis 앱 `vivado_project/sdr/vitis/my_sdr/src/`는 현재 작업 폴더에서 빠져 있다.
해당 앱을 참조하는 빌드 스크립트와 일부 시험에는 그 소스가 필요하다.
보드 전원 투입 후 PS 서버 자동 실행은 [`docs/autostart.md`](../../docs/autostart.md)를 따른다.
아래의 단일 파일 서버는 별도로 사용할 수 있는 Linux ICD 구현이다.

현재 bare-metal AD9361 펌웨어와 PC 도구는 [Vitis `sdr` 프로젝트](../../vivado_project/sdr/vitis/sdr/README.md)에 있다.

`sdr_server.c`는 Zynq의 **Linux에서 실행하는 C 프로그램**이다.
PC에서 TCP 5000으로 명령을 받아 AD9361을 IIO sysfs로 설정하고,
START 이후에만 IIO 버퍼를 읽어 DATA 메시지로 전송한다.
기준 문서는 [`SDR_ICD_v1.0.xlsx`](../../docs/ICD/SDR_ICD_v1.0.xlsx)이다.

## 프로토콜 대응

| 메시지 | Payload | 동작 |
| --- | ---: | --- |
| CONFIG (0x10) | 24 B | fc_hz, fs_hz, bw_hz, ch_mask, gain_mode, gain_db, pkt_samples 적용 |
| START (0x11) | 4 B | CONFIG 성공 후 버퍼 준비, ACK, DATA 전송 |
| STOP (0x12) | 0 B | 블록 사이에 종료 요청 확인, 버퍼 정리, ACK |
| ACK (0x20) | 8 B | cmd_type, 예약 3 B, status |
| DATA (0x30) | 16 + N x C x 4 B | first_sample, num_ch, fmt, n_samples, CI16 샘플 |

- 공통 헤더는 16 B, 정수는 Little-endian이며 암묵적 패딩은 없다.
- `seq`는 연결마다 각 송신 방향에서 0부터 시작하고, ACK를 포함한 모든 메시지에서 증가한다.
- `first_sample`은 START마다 0부터 다시 시작한다. 이 값은 서버가 전송한 샘플 수이며, FPGA/DMA 내부의 샘플 유실을 직접 검출하는 하드웨어 카운터는 아니다.
- 스트리밍 중 CONFIG/START는 상태 오류(-22), 미지원 명령은 -38로 응답한다.
- START는 버퍼 준비가 성공한 경우에만 성공 ACK를 보낸다. 자동 종료 때도 ACK(STOP)를 보낸다.
- CONFIG는 선택한 RX 채널의 이득만 변경한다. 중심 주파수, 샘플레이트, 대역폭은 공통 RX 설정이다.
- CONFIG 성공 후 실제 sysfs 값을 읽어 `APPLIED` 로그를 출력한다. 드라이버가 지원 범위와 반올림을 결정하므로 요청값과 적용값이 조금 다를 수 있다.
- CONFIG 실패 시 일부 하드웨어 설정이 이미 바뀌었을 수 있다. 자동 복구는 하지 않으며, 다시 CONFIG가 성공하기 전에는 START를 차단한다.

**ICD 오타:** `필드 정의!F7`에는 숫자값 `0x50524453`과 전송 바이트 `53 44 52 00`이 함께 적혀 있다.
이 구현과 PC 클라이언트는 숫자값을 기준으로 **`53 44 52 50`**을 사용한다.
Excel 원본은 이번 코드 수정에서 변경하지 않았다.

## 1. Windows PowerShell에서 ARM 실행 파일 빌드

프로젝트 루트에서 실행한다. 아래 Vitis 2022.2 컴파일러는 이 PC에서 확인했다.

```powershell
Set-Location C:\02_projects\12_SDR
$armGcc = 'C:\Xilinx\Vitis\2022.2\gnu\aarch32\nt\gcc-arm-linux-gnueabi\bin\arm-linux-gnueabihf-gcc.exe'
New-Item -ItemType Directory -Force .\tmp\ps-icd-check | Out-Null
& $armGcc -std=c11 -O2 -Wall -Wextra -Werror -static -o .\tmp\ps-icd-check\sdr_server_arm .\sw\board\sdr_server.c -lm
if ($LASTEXITCODE -ne 0) { throw 'PS 서버 빌드 실패' }
```

결과는 Linux용 ARM 32-bit Little-endian 정적 ELF이다. Windows에서 실행하는 프로그램이 아니다.
WSL에서 ARM용으로 빌드하는 경우에는 `arm-linux-gnueabihf-gcc`로 같은 소스와 `-lm`을 사용한다.

## 2. 보드에 복사하고 실행

수신 확인 때 사용한 **실제 보드 IP와 SSH 계정**으로 바꾼다. `root@192.168.10.2`는 예시다.

Windows PowerShell:

```powershell
$boardTarget = 'root@192.168.10.2'
scp .\tmp\ps-icd-check\sdr_server_arm "${boardTarget}:/tmp/sdr_server"
ssh $boardTarget
```

구형 보드에서 SFTP subsystem 오류가 나면 복사 명령에 `scp -O`를 사용한다.
보드의 `/tmp`는 재부팅 후 사라질 수 있으므로 이번 확인은 임시 실행으로 진행한다.

보드 Linux 셸에서는 기존 IIO Oscilloscope, `iio_readdev`, Python 캡처 등 수신 프로그램을 종료한 뒤 실행한다.
root가 아닌 계정이면 `sudo -i` 등 기존에 사용한 방법으로 root 셸을 연다.

```sh
uname -m
chmod +x /tmp/sdr_server
/tmp/sdr_server -p 5000
```

Zynq 보드의 아키텍처는 `armv7l`이어야 한다. 콘솔에 아래와 같이 출력되고 접속을 기다린다.
장치 번호는 보드마다 다를 수 있다.

```text
phy=/sys/bus/iio/devices/iio:deviceN
rx=/sys/bus/iio/devices/iio:deviceM (/dev/iio:deviceM)
listening on tcp/5000
```

이 콘솔을 유지하고, PC에서 별도 PowerShell을 연다.

## 3. PC에서 CONFIG만 전송

CONFIG만 확인하는 경우 Python 표준 라이브러리만 사용한다.
아래 주파수·샘플레이트·대역폭은 기존 수신 파일의 설정 기록을 바탕으로 한 시작값이다.

```powershell
Set-Location C:\02_projects\12_SDR
$boardIp = '192.168.10.2'  # 실제 보드 IP로 변경
python .\sw\host\sdr_client.py --host $boardIp --config-only --fc 89100000 --fs 10000000 --bw 300000 --ch 1 --gain-mode manual --gain 30 --pkt-samples 2048
```

PC 기대 결과:

```text
CONFIG fc_hz=89100000 fs_hz=10000000 bw_hz=300000 ch_mask=1 gain_mode=manual gain_db=30 pkt_samples=2048
ACK cmd=0x10 status=0
CONFIG 완료. 보드 콘솔 APPLIED 로그와 sysfs 값을 확인하세요. START는 전송하지 않았습니다.
```

보드 콘솔에는 다음 항목의 `APPLIED ...=실제값`과 CONFIG 결과 `-> 0`이 출력된다.

```text
APPLIED out_altvoltage0_RX_LO_frequency=...
APPLIED in_voltage_sampling_frequency=...
APPLIED in_voltage_rf_bandwidth=...
APPLIED in_voltage0_gain_control_mode=manual
APPLIED in_voltage0_hardwaregain=...
CONFIG fc_hz=89100000 fs_hz=10000000 bw_hz=300000 ch_mask=1 gain_mode=0 gain_db=30 pkt_samples=2048 -> 0
```

## 4. 보드에서 실제 설정값을 다시 확인

다른 SSH/시리얼 콘솔에서 실행한다. 서버가 출력한 PHY 경로를 직접 사용해도 된다.

```sh
PHY=
RX=
for d in /sys/bus/iio/devices/iio:device*; do
    case "$(cat "$d/name" 2>/dev/null)" in
        ad9361-phy) PHY=$d ;;
        cf-ad9361-lpc) RX=$d ;;
    esac
done
if [ -n "$PHY" ] && [ -n "$RX" ]; then
    for attr in out_altvoltage0_RX_LO_frequency in_voltage_sampling_frequency in_voltage_rf_bandwidth in_voltage0_gain_control_mode in_voltage0_hardwaregain; do
        printf '%s=' "$attr"
        cat "$PHY/$attr"
    done
    printf 'RX buffer/enable='
    cat "$RX/buffer/enable"
else
    echo 'ad9361-phy 또는 cf-ad9361-lpc 장치가 없습니다.'
fi
```

완료 기준은 ACK(CONFIG)의 `status=0`, APPLIED 로그 및 sysfs 값 확인이다.
샘플레이트는 10000000, 이득 모드는 manual, 수동 이득은 30 dB에 대응하는 값을 확인한다.
LO/대역폭은 드라이버의 반올림 가능성을 감안해 기록한다.
CONFIG 전후 `buffer/enable=0`이며 DATA가 오지 않는 것이 정상이다.
채널 마스크와 `pkt_samples`는 서버가 저장해 두었다가 START 시 버퍼에 적용한다.

## 5. CONFIG 확인 후 짧은 DATA 수신

같은 서버에 아래 명령으로 새 연결을 연다. 파일 저장 없이 DATA 20개와 자동 종료 ACK를 확인한다.

```powershell
python .\sw\host\sdr_client.py --host $boardIp --fc 89100000 --fs 10000000 --bw 300000 --ch 1 --gain-mode manual --gain 30 --pkt-samples 2048 --blocks 20
```

`ACK cmd=0x10`, `ACK cmd=0x11`, `ACK cmd=0x12`의 status가 모두 0이고
`seq_err=0, gap=0`이면 프로토콜의 메시지 순서와 전송 샘플 번호가 연속이다.
이 결과만으로 RF 품질이나 DMA 내부의 무손실 수신까지 판정하지는 않는다.
`--out capture.cf32`로 저장하려면 PC에 numpy가 필요하다.
샘플 형식은 기존 AD9361 RX 경로의 16-bit Little-endian I/Q 배열을 전제로 하므로
다른 IIO scan layout을 쓰는 펌웨어에서는 먼저 `scan_elements/*_type`, `*_index`를 확인해야 한다.

## 오류 확인

| 증상 | 확인할 내용 |
| --- | --- |
| 접속 거부 | 보드 IP, 서버의 listening 출력, TCP 5000 |
| status=-22 | CONFIG/START/STOP 길이, 0인 주파수·샘플 수, 채널 마스크, 이득 모드, CONFIG 성공 여부, 보드가 지원하는 설정 범위 |
| status=-5 | 보드 콘솔의 실패한 sysfs 경로, 실행 권한, 다른 수신 프로그램이 활성화한 버퍼, IIO 장치 상태 |
| status=-38 | ICD에 없는 명령 코드 |
| bad header 후 연결 종료 | magic, version, reserved=0, 송신 방향별 seq, 비정상적으로 큰 제어 Payload |

설정 실패 후에는 보드 콘솔의 오류와 현재 sysfs 값을 확인하고 CONFIG를 다시 전송한다.
다른 수신 프로그램과 동시에 IIO 장치를 조작하지 않는다.
STOP은 블록 사이에서 처리하므로 IIO 읽기나 TCP 전송이 멈춘 상황의 즉시 정지는 보장하지 않는다.

## 로컬 회귀 시험

WSL/Linux에서 프로젝트 루트를 기준으로 실행한다. gcc와 Python 3이 필요하다.

```sh
python3 -m unittest discover -s sw/tests -v
```

실제 TCP로 오류 응답, CONFIG 상태, DATA 배열/길이, STOP/재시작, seq를 확인한다.
임시 sysfs 파일로 선택 채널 설정과 CONFIG-only의 동작도 확인한다.
이 시험과 ARM 크로스 컴파일은 보드 실행·드라이버·RF 수신 검증과 구분한다.
