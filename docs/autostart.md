# 보드 PS 서버 자동 실행

Linux 부팅 후 systemd가 `/usr/local/bin/my_sdr -p 5000`을 실행하고 PC 연결을 기다리게 한다.
CONFIG/START와 FM 복조는 기존 PC 프로그램에서 수행한다.
서비스 원본은 [`sw/board/my_sdr.service`](../sw/board/my_sdr.service)이다.

## 1. 보드의 저장 위치 확인

보드 Linux 터미널에서 실행한다.

```sh
cat /proc/1/comm
findmnt -no SOURCE,FSTYPE,OPTIONS /
cat /proc/cmdline
```

PID 1이 systemd이고, `/usr/local/bin` 및 `/etc/systemd/system`이 재부팅 후 유지되는
쓰기 가능한 저장소에 있어야 한다. 예를 들어 실제 SD 파티션의 ext4가 `rw`로 마운트된
구성이면 해당 저장 경로를 사용할 수 있다. rootfs가 tmpfs/ramfs이거나 휘발성 overlay라면
아래 설치만으로 재부팅 후 유지되지 않는다. 그 경우에는 실제 SD rootfs 또는 이미지의
영구 설정 경로부터 확인한다. `/proc/cmdline`의 root 인자만으로 현재 마운트 상태를 단정하지 않는다.
이전에 IP 설정이 사라졌다면 `/etc/dhcpcd.conf`의 저장 내용이 남아 있는지도 함께 확인한다.

## 2. 파일 복사

Windows PowerShell, 저장소 루트에서 실행한다. IP는 현재 보드 주소를 사용한다.

```powershell
cd C:\02_projects\12_SDR
scp .\vivado_project\sdr\vitis\my_sdr\Debug\my_sdr.elf .\sw\board\my_sdr.service root@192.168.10.2:/tmp/
```

구형 보드에서 SFTP subsystem 오류가 나면 위 명령의 `scp`를 `scp -O`로 바꾼다.
이 단계의 `/tmp`는 복사용 임시 경로이다. 실제 서비스 실행 경로는 `/usr/local/bin/my_sdr`이다.

## 3. 보드에 설치하고 등록

PC SDR 프로그램에서 중지 후 창을 닫고, 보드에서 수동으로 실행한 서버는 Ctrl+C로 종료한다.
이미 서비스로 실행 중이었다면 `systemctl stop my_sdr.service`로 중지한다.
기존 IIO 캡처 프로그램도 종료하여 버퍼 소유권이 겹치지 않게 한다.

보드 Linux root 터미널에서 실행한다.

```sh
install -d -m 0755 /usr/local/bin
install -m 0755 /tmp/my_sdr.elf /usr/local/bin/my_sdr
install -m 0644 /tmp/my_sdr.service /etc/systemd/system/my_sdr.service
systemctl daemon-reload
systemctl enable my_sdr.service
systemctl start my_sdr.service
systemctl status my_sdr.service --no-pager -l
journalctl -u my_sdr.service -n 30 --no-pager
```

`enabled`는 다음 부팅의 자동 실행 등록이고, `active (running)`은 현재 프로세스 실행 상태이다.
`TCP server listening on port 5000` 로그와 `ss -ltnp 'sport = :5000'` 출력도 확인한다.
서버가 시작 직후 종료되고 재시작되는 상태를 실행 성공으로 판단하지 않는다.

systemd는 foreground 프로세스를 직접 관리한다. ExecStart에 `&`, `nohup`, `--fake`를 추가하지 않는다.
서비스는 root로 실행하여 기존과 같은 IIO 접근 권한을 사용한다.
IIO 장치 초기화가 늦어 시작에 실패하면 3초 후 재시도한다. 다른 원인으로 반복 실패해도
같은 정책이 적용되므로 실패 원인은 journal에서 확인한다.
기존 서버가 SIGTERM을 처리하여 자신이 시작한 IIO 버퍼를 정리하며, 종료 제한은 10초이다.

서버는 모든 IPv4 주소에 bind하므로 서비스가 특정 IP 할당을 기다릴 필요는 없다.
IP 주소 설정은 Linux 네트워크 서비스가 담당한다. 이 서비스는 IP를 설정하지 않는다.
PC는 부팅 후 `ip -4 addr show eth0`에 표시된 주소로 접속한다.

## 4. 재부팅 검증

현재 수신을 중지한 뒤 보드에서 실행한다.

```sh
sync
reboot
```

다시 로그인한 뒤 서버를 수동으로 실행하지 않고 확인한다.

```sh
systemctl is-enabled my_sdr.service
systemctl is-active my_sdr.service
journalctl -u my_sdr.service -b -n 30 --no-pager
ss -ltnp 'sport = :5000'
ip -4 addr show eth0
```

기대값은 `enabled`, `active`, 이번 부팅의 listening 로그와 TCP 5000 대기 소켓이다.
그 뒤 PC 클라이언트에서 CONFIG 성공 및 실제 DATA 수신을 확인한다.
전원 재인가 후에도 같은 확인을 통과하면 전원 투입 시 자동 실행까지 검증된 것이다.
실행 파일과 서비스가 남아 있는데 IP만 바뀌면 dhcpcd 설정의 영구 유지 여부를 별도로 확인한다.

## 관리

```sh
systemctl stop my_sdr.service
systemctl start my_sdr.service
systemctl restart my_sdr.service
journalctl -u my_sdr.service -f
```

자동 실행과 현재 실행을 함께 해제하려면 다음 명령을 사용한다.

```sh
systemctl disable --now my_sdr.service
```

실행 파일 갱신은 새 ELF를 `/tmp/my_sdr.elf`에 복사한 뒤 수행한다.

```sh
systemctl stop my_sdr.service
install -m 0755 /tmp/my_sdr.elf /usr/local/bin/my_sdr
systemctl start my_sdr.service
```

서비스 파일을 수정했다면 시작 전에 `systemctl daemon-reload`도 실행한다.

참고: [systemd.service](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html),
[systemctl](https://www.freedesktop.org/software/systemd/man/latest/systemctl.html),
[네트워크 시작 순서](https://systemd.io/NETWORK_ONLINE/).
