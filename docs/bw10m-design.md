# 유효 BW 10 MHz 설계와 가능성 판단

2026-11-02. 대상은 PlutoSky/Zynq-7020/AD9361, CI16 원시 I/Q를 1GbE TCP로 보내는 현재 구조다.
**판정: 설계상 조건부 가능. 2 RX에서 기존 Fs 10 MS/s/ch는 12.8 MS/s/ch로 올린다.**
실보드에서 10 MHz 전체의 RF 통과대역과 지속 전송을 확인한 상태는 아니다.

최신 지시 반영: **1 RX는 25.6 MS/s**, 2 RX는 각 12.8 MS/s로 진행한다.
새 프로그래머블 FIR 계수 적용은 보류하고 기존 보드 필터 상태를 유지한다.
유효 BW 10 MHz 목표는 유지하며, Fs 증가만으로 실제 통과대역이 확정되는 것은 아니다.

## BW의 정의와 목표

여기서 BW 10 MHz는 **중심 주파수 fc-5 MHz ~ fc+5 MHz의 전체 유효 수신 대역**이다.
2 RX에서도 각 RX가 같은 중심 주파수의 10 MHz를 동시에 수신한다. 두 RX를 합해 20 MHz로 계산하지 않는다.
설계 출발점은 `Fs >= 1.28 × 유효 BW`다. 이는 일부 계측기의 분석 대역 설계 방식이며 AD9361의 보장 규격이 아니다.
실제로 만족할지는 필터 통과대역/전이대역, 클록과 RF 응답을 확인해야 한다.

| 모드 | 출력 Fs/ch | 목표 유효 BW/ch | 초기 RF 필터 설정 | I/Q 본문 |
| --- | ---: | ---: | ---: | ---: |
| 2 RX, 주 설계 | 12.8 MS/s | 10 MHz | 12.8 MHz, 미확정 | 102.4 MB/s = 819.2 Mb/s |
| 1 RX, 현재 목표 | 25.6 MS/s | 10 MHz | 12.8 MHz, 미확정 | 102.4 MB/s = 819.2 Mb/s |
| 1 RX, 이전에 비교한 최소 Fs | 12.8 MS/s | 10 MHz | 12.8 MHz, 미확정 | 51.2 MB/s = 409.6 Mb/s |

RF 필터 설정 12.8 MHz는 통과대역 검증을 위한 **임시 시작값**이다.
RF 필터 BW 속성은 아날로그 필터를 제어하므로, BW=10 MHz를 써 넣는 것만으로 끝단까지
평탄한 유효 BW 10 MHz가 보장되지 않는다. 설정 12.8 MHz도 같은 이유로 보장값은 아니다.
AD936x Filter Wizard에서 전체 아날로그/HB/FIR 응답을 고려해 최종 RF BW와 FIR 계수를 함께 정한다.
이번 RF 승인 기준의 시작값은 ±5 MHz에서 기준 이득 대비 ±0.5 dB다. DC/LO 근처 응답도 별도로 확인한다.

## 신호 경로와 필터

목표 경로는 RF → AD9361 아날로그 필터/HB/보상 FIR → PL ADC/DMA → DDR/Linux IIO
→ PS CI16 변환 → TCP → PC의 10 MHz 분석 대역이다.
아날로그/HB 감쇠는 AD9361 FIR에서 보상하는 구성을 우선한다. PC의 필터로 전송 전 앨리어싱을 되돌릴 수 없다.
기존 FPGA/부팅 파일은 이번 설계에서 변경하지 않았다.
보상 FIR은 향후 검토 사항이며 현재 적용하지 않는다. 아래 12.8/20 MS/s FIR 표는 이전 오프라인 검토 자료다.
현재 1 RX 25.6 MS/s의 적용 필터를 의미하지 않으며, 이번 샘플률 변경에서 새 FIR을 설계/적용하지 않았다.

2 RX의 Fs 12.8 MS/s는 중심 ±6.4 MHz를 표현한다. ±5 MHz를 통과대역으로 쓰면 각 측면에 1.4 MHz의
여유가 생긴다. 다음은 **디지털 FIR만의 구현 여유를 확인한 후보**다.

| 항목 | 2 RX용 과거 후보 | 이전 1 RX 20 MS/s용 후보 |
| --- | ---: | ---: |
| 후보 FIR 입력률 | 25.6 MS/s | 40 MS/s |
| 후보 간인비 | 2 | 2 |
| 출력률 | 12.8 MS/s | 20 MS/s |
| 한쪽 통과대역 끝 Fpass | 5 MHz | 5 MHz |
| 한쪽 정지대역 시작 Fstop | 6.4 MHz | 10 MHz |
| 탭/계수 | 128 tap, signed Q1.15 | 128 tap, signed Q1.15 |
| 디지털 모델 리플 | 약 0.002846 dB | 약 0.002576 dB |
| 디지털 모델 정지대역 감쇠 | 약 71.18 dB | 약 73.11 dB |
| 간인 후 -4 MHz로 접히는 방해 톤 억제 | 약 85.39 dB | 약 97.34 dB |

모델 통과 조건은 통과대역 리플 ≤0.1 dB, 정지대역/방해 톤 억제 ≥60 dB로 잡았고 두 후보가 만족했다.
16-bit **계수** 양자화를 포함했으며 실제 ADC/누산기/곱셈기/출력 양자화는 포함하지 않았다.
AD9361의 아날로그/HB 응답, FIR 고정 이득, 클록/탭 제한과 보상은 포함하지 않았다.
따라서 이 결과는 필요한 전이대역을 128탭 안에서 만들 수 있다는 근거이며 **완성된 AD9361 필터 설정이 아니다.**
생성된 JSON 계수를 그대로 `filter_fir_config`에 쓰지 않는다.
최종 필터는 ADI 도구로 설계하고 적용 클록/FIR 활성 상태를 읽은 뒤 전체 응답을 검증한다.

## 전송과 버퍼

2 RX 주 설계의 본문은 `12.8e6 × 2 × 4 = 102.4e6 bytes/s`다.
채널당 패킷 샘플 수 65536일 때 DATA마다 추가되는 32 B를 포함하면 약 819.25 Mb/s다.
MTU 1500/IPv4/TCP의 꽉 찬 세그먼트로 보낸다고 가정하면 다음과 같다.

| 모드 | 본문 | ICD + TCP/IP + Ethernet의 계산상 링크 사용량 |
| --- | ---: | ---: |
| 2 RX × 12.8 MS/s | 102.4 MB/s | 약 863.0 Mb/s, TCP timestamp 사용 시 약 870.2 Mb/s |
| 1 RX × 25.6 MS/s | 102.4 MB/s | 약 863.1 Mb/s, TCP timestamp 사용 시 약 870.2 Mb/s |

기본 헤더 효율 `1460/1538`, timestamp 포함 효율 `1448/1538`을 사용했다.
VLAN/재전송/짧은 세그먼트/CPU 지연/스케줄링은 포함하지 않은 이상적인 평균 계산이다.
**2 RX도 MTU 1500의 1GbE로 수학적으로 수용 가능**하며, 100 Mb/s 링크로는 불가능하다.
1GbE라는 이유만으로 PS 코드의 102.4 MB/s 처리 성능이 보장되지는 않는다.

현재 PS 서버는 IIO 읽기 → CI16 변환 → TCP 보내기를 순서대로 처리한다.
TCP가 오래 막히면 IIO 읽기도 멈추므로 병목은 PS 변환/복사/소켓 처리와 DMA 버퍼 유실이다.
CLI 기본 65536 samples/ch의 블록 시간은 5.12 ms, 현재 4블록 IIO 버퍼는 명목상 20.48 ms다.
GUI는 8192 samples/ch이므로 블록 0.64 ms, 4블록 버퍼 2.56 ms다. 버퍼 확대만으로 처리량 부족을 해결할 수는 없다.
위 버퍼 시간은 2 RX의 Fs 12.8 MS/s 기준이며, 1 RX 25.6 MS/s에서는 각각 절반이다.
처음에는 화면/녹화를 끈 CLI로 시험하고, GUI/디스크/복조를 단계적으로 추가한다.
실측이 부족하면 버퍼와 스레드 분리, 복사/변환 최적화를 진행한다. 12-bit 패킹은 ICD 변경을 동반하는 대안이다.

## 구현 상태

- 새 프리셋: `rx2-bw10m` = Fs 12.8 MS/s/ch/RF 필터 12.8 MHz/2 RX,
  `rx1-bw10m` = Fs 25.6 MS/s/RF 필터 12.8 MHz/1 RX. 두 모드 모두 본문 102.4 MB/s다.
- GUI의 개발 목표 버튼은 위 두 프리셋을 선택하고 표시폭은 10 MHz로 채운다. 수신 설정 적용을 눌러야 접속/재설정한다.
- 기존 `rx2-10m`, `rx1-20m` 샘플률 프리셋은 CLI에서 계속 쓸 수 있다.
- 벤치마크는 프리셋 RF BW를 사용하도록 수정했다. 더 이상 프리셋과 다른 `Fs × 0.8` 값을 대신 보내지 않는다.
- `--bw`로 벤치마크 RF BW를 바꿀 수 있고, `--rate-tolerance 0.01`로 수신률 허용 오차를 1%로 설정할 수 있다.
- 프리셋과 표시폭을 추가했지만 **AD9361 보상 FIR은 아직 하드웨어에 구현/적용하지 않았다.**

## 재현과 승인 조건

디지털 후보와 링크 계산 재현 [Windows PowerShell, 저장소 루트]:

```powershell
python .\sw\tools\design_bw10m.py
```

결과: `tmp/bw10m-design/design-report.json`, `digital-response.png`.
이번 결과는 오프라인 디지털 설계이며 실보드 캡처나 RF 측정이 아니다.
Windows 29개, WSL 49개가 통과했고 공통 클라이언트 시험 3개를 제외한 고유 시험은 75개다.
설정 전달/GUI/녹화/복조/모의 TCP 시험이며 보드 전송 성능 시험은 아니다.
로그는 같은 폴더의 `windows-tests.log`, `linux-tests.log`에 있다.

2026-11-02 기존 보드 주소 `192.168.10.2`로 읽기 전용 SSH 접속을 시도했으나 timeout되었다.
따라서 링크 속도와 IIO 설정값도 이번에 읽지 못했다. 다음 실보드 단계는 다음 순서다.

1. 링크가 1000 Mb/s인지 확인한다. [Tera Term/Linux] `cat /sys/class/net/eth0/speed`.
2. 현재 부팅 이미지/서비스 버전/IIO 장치와 FIR/클록 상태를 기록하고 기존 필터로 시험한다.
   새 FIR 계수 설계/적용은 보류하며, 나중에 재개할 때 ADI 도구와 전체 응답 검증을 진행한다.
3. 네트워크 단독 보드→PC TCP 전송을 측정한다. 2 RX에는 I/Q 본문 819.2 Mb/s가 필요하므로 단독 TCP 약 900 Mb/s를 여유 목표로 삼는다.
4. 새 설정으로 실제 IIO→PS→TCP 60초 이상, 이후 10분 이상 지속 시험한다. 요청값 대신 실제 적용 Fs로 전송률을 확인한다.
5. RX1/RX2를 각각 고정 이득/동일 입력 전력으로 fc±5 MHz까지 SG sweep해 리플/끝단 감쇠를 측정한다.
   중심과 양 끝만으로 판정하지 않으며, 100 kHz 이하 간격과 전이대역/대역 밖 방해 신호를 확인한다.
6. PC 표시/녹화/복조를 추가해 반복한다. ADC clipping, IIO/DMA overflow와 실제 샘플 유실 증거를 확인한다.
   `first_sample`/`seq`만 연속인 것은 하드웨어 무손실의 증거가 아니다.

연결/필터 상태 확인 후 준비된 전송 시험 [Windows PowerShell]:

```powershell
python .\sw\host\sdr_benchmark.py --host 192.168.10.2 --profile rx2-bw10m --seconds 60 --rate-tolerance 0.01 --out .\tmp\bw10m-design\board-2rx.json
```

이 명령은 실제로 CONFIG/START를 수행한다. 결과는 전송 경로 시험이며 RF 통과대역 승인을 대신하지 않는다.
설계 목표를 확정 성능으로 바꾸는 조건은 **두 RX의 10 MHz 통과대역, 지속 102.4 MB/s, 실제 유실 검증**을 모두 충족하는 것이다.

## 근거

- [Keysight Fs = 1.28 × span](https://helpfiles.keysight.com/csg/89600B/Webhelp/Subsystems/pulse/content/dlg_pulseproperties_time_samplerate.htm)
- [ADI 샘플률·아날로그 BW·FIR 설정과 제한](https://analogdevicesinc.github.io/linux/drivers/iio-transceiver/ad9361/)
- [ADI Filter Wizard](https://github.com/analogdevicesinc/ad936x-filter-wizard)
- [Dell MTU 1500/TCP overhead](https://infohub.delltechnologies.com/en-us/l/dell-powerscale-network-design-considerations/ip-packet-overhead-3/)
