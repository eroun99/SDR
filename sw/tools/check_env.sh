#!/usr/bin/env bash
# check_env.sh : WSL2 Ubuntu 쪽 개발 환경 "설치 확인" (U-Boot / 커널 / Device Tree / PC측 도구)
#   - 설치 전에 먼저 실행해 무엇이 빠졌는지 확인하고, 설치 후 다시 실행해 전부 OK 인지 확인한다.
#   - 사용법 : bash check_env.sh      (작업 폴더를 바꾸려면 WORK=$HOME/sdr bash check_env.sh)
#   - HDL(Vivado) / FSBL / bootgen 은 Windows 에서 하므로 check_env.ps1 로 확인한다.
WORK=${WORK:-$HOME/sdr}
P=0; F=0; W=0
ok()   { printf '  [ OK ] %s\n' "$*"; P=$((P+1)); }
miss() { printf '  [MISS] %s\n' "$*"; F=$((F+1)); }
warn() { printf '  [WARN] %s\n' "$*"; W=$((W+1)); }
has()  { command -v "$1" >/dev/null 2>&1; }

echo "== 1. 호스트 OS / 자원"
. /etc/os-release
case "$VERSION_ID" in
  20.04|22.04) ok "$PRETTY_NAME" ;;
  *)           warn "$PRETTY_NAME (Ubuntu 20.04/22.04 권장)" ;;
esac
grep -qi microsoft /proc/version && ok "WSL2 환경" || ok "네이티브 리눅스"
mem=$(awk '/MemTotal/ {print int($2/1024/1024)}' /proc/meminfo)
[ "$mem" -ge 8 ] && ok "WSL 메모리 ${mem} GB" || warn "WSL 메모리 ${mem} GB (커널 빌드에 8 GB 이상 권장, .wslconfig 의 memory 조정)"
disk=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc '0-9')
[ "$disk" -ge 30 ] && ok "여유 디스크 ${disk} GB" || warn "여유 디스크 ${disk} GB (30 GB 이상 권장)"
case "$WORK" in /mnt/*) warn "작업 폴더가 /mnt 아래($WORK) : 빌드가 매우 느림 → 리눅스 홈으로 이동" ;; esac

echo "== 2. 필수 패키지 (apt)"
for p in build-essential git bc bison flex libssl-dev libncurses-dev u-boot-tools \
         device-tree-compiler python3-pip python3-venv cmake libxml2-dev libzstd-dev \
         libusb-1.0-0-dev libaio-dev libavahi-client-dev picocom unzip xz-utils pv \
         gcc-arm-linux-gnueabihf lzop; do
  dpkg -s "$p" >/dev/null 2>&1 && ok "$p" || miss "$p"
done

echo "== 3. ARM 크로스 컴파일러"
if has arm-linux-gnueabihf-gcc; then
  ok "$(arm-linux-gnueabihf-gcc --version | head -1)"
else
  miss "arm-linux-gnueabihf-gcc (sudo apt install gcc-arm-linux-gnueabihf)"
fi

echo "== 4. 소스 코드 ($WORK)"
chk_repo() {  # $1=dir  $2=기대 브랜치/태그
  if [ -d "$WORK/$1/.git" ]; then
    b=$(git -C "$WORK/$1" rev-parse --abbrev-ref HEAD 2>/dev/null)
    t=$(git -C "$WORK/$1" describe --tags --exact-match 2>/dev/null)
    case "$b $t" in *"$2"*) ok "$1 ($b $t)" ;; *) warn "$1 : $b $t (기대값 $2)" ;; esac
  else
    miss "$1 미클론"
  fi
}
chk_repo linux       2022_R2
chk_repo u-boot-xlnx xilinx-v2022.2

echo "== 5. PC측 I/Q 수신 도구 (WSL 에서 받을 경우. venv 사용 시 활성화 후 실행)"
has iio_info    && ok "iio_info"    || miss "libiio 유틸 (iio_info)"
has iio_readdev && ok "iio_readdev" || miss "libiio 유틸 (iio_readdev)"
python3 -c 'import iio' >/dev/null 2>&1 && ok "pylibiio" || miss "pylibiio (python3 -c 'import iio')"
python3 -c 'import adi' >/dev/null 2>&1 && ok "pyadi-iio" || miss "pyadi-iio"
python3 -c 'import numpy, matplotlib' >/dev/null 2>&1 && ok "numpy/matplotlib" || miss "numpy/matplotlib"

echo "== 6. 참고 (이 가이드에서는 사용하지 않음)"
[ -d "$HOME/petalinux-v2022.2" ] && ok "PetaLinux 2022.2 가 설치되어 있음 (미사용)" || ok "PetaLinux 없음 (불필요)"
v=$(command -v vivado 2>/dev/null)
case "$v" in /mnt/*) ok "WSL 의 vivado 는 Windows 실행 파일($v) : 빌드에는 Windows 쪽을 사용" ;; esac

echo
echo "결과 : OK=$P  MISS=$F  WARN=$W"
[ "$F" -eq 0 ] && echo "=> 설치 확인 통과" || echo "=> MISS 항목만 설치한 뒤 다시 실행"
