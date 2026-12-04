# Linux TCP 단독 성능 측정

목적은 현재 PlutoSky의 Linux TCP 처리량을 표준 iperf3로 확인하는 것이다.
자체 SDR 서버나 tcp-source 도구의 결과를 Linux 절대 한계로 간주하지 않는다.
그래픽 서비스를 임시 마스크한 조건은 유지하고 다른 수신/속도 시험은 종료한다.

## 준비된 실행 파일

- PC: `C:\iperf3.21\iperf3.exe`, iperf3 3.21, Cygwin x86-64.
- 보드: `tmp/iperf3-linux-armhf/iperf3`, iperf3 3.21, ARM Linux hard-float 정적 빌드.
- 빌드 재현: WSL에서 `bash sw/tools/build_iperf3.sh`.
- 빌드 도구: ARM Linux GCC, make, curl, tar. QEMU가 있으면 버전 실행도 확인한다.
- 공식 소스: https://downloads.es.net/pub/iperf/iperf-3.21.tar.gz
- 공식 소스 SHA256: `656e4405ebd620121de7ceca3eaf43a88f79ea1b857d041a6a0b1314801acdd8`
- 실행 파일 SHA256: `dc63334b43e1788818b3ddf9ba291fbdd9a0d13072a143983f150d92e276d6cd`
- 소스 라이선스 및 빌드 정보: 같은 출력 폴더의 LICENSE, provenance.txt, elf-info.txt.

readelf로 동적 로더가 없음을 확인했다. QEMU Cortex-A9에서 버전 실행 및
PC와 단일/4개 병렬 TCP 연결 기능을 확인했다. QEMU 실행의 성능·TCP 재전송
통계는 실제 보드 측정값으로 사용하지 않는다. 실제 보드 실행은 별도 확인해야 한다.

## 일반 TCP: 보드 송신, PC 수신

Windows PowerShell, 저장소 루트:

```powershell
scp -O .\tmp\iperf3-linux-armhf\iperf3 root@192.168.10.2:/tmp/
```

보드 Linux:

```sh
chmod +x /tmp/iperf3
/tmp/iperf3 --version
/tmp/iperf3 -s -B 192.168.10.2 -p 5201
```

PC PowerShell:

```powershell
& C:\iperf3.21\iperf3.exe -c 192.168.10.2 -p 5201 -R -P 1 -t 60 -O 3 -i 5 --forceflush | Tee-Object -FilePath .\iperf-linux-p1.txt
```

`-R`로 보드가 송신한다. 최초 3초를 제외한 60초의 receiver Bitrate를 읽는다.
단위가 Mbits/sec이면 8로 나눠 MB/s로 환산한다. 목표 I/Q 본문은 819.2 Mb/s이고,
ICD 비용 및 동시 IIO/변환 처리의 여유가 추가로 필요하다.

같은 서버에서 `-P 4`로 반복하면 여러 연결의 합산 처리량을 확인할 수 있다.
합산 수치는 기존 단일 소켓 SDR 서버의 성능으로 간주하지 않는다.

## Zero-copy는 별도 시험

현재 PC Cygwin iperf3는 sendfile을 지원하지 않아 `-R -Z`를 명령행에서 거부한다.
따라서 zero-copy 송신은 Linux 보드를 클라이언트로, PC를 서버로 두어 `-Z`를 지정한다.
이 경우 PC 서버 리스너와 해당 경로의 방화벽 상태를 먼저 확인해야 한다.
일반 TCP/zero-copy/다중 연결 결과는 섞지 않고 보관한다.

성능 결정에는 여러 차례의 평균, 최저 구간, 송신 CPU, 재전송을 함께 확인한다.
TCP 단독 속도가 충분해도 ADC 무손실 연속 수신을 입증하지는 않는다.

공식 문서:
- https://software.es.net/iperf/invoking.html
- https://software.es.net/iperf/news.html
