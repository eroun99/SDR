#!/usr/bin/env bash
# Build an offline ARM Linux diagnostic binary from a checksum-pinned ESnet release.
set -euo pipefail
project_root=$(cd -- "$(dirname -- "$0")/../.." && pwd)
out="$project_root/tmp/iperf3-linux-armhf"
version=3.21
archive="iperf-$version.tar.gz"
expected=656e4405ebd620121de7ceca3eaf43a88f79ea1b857d041a6a0b1314801acdd8
command -v arm-linux-gnueabihf-gcc >/dev/null
mkdir -p "$out"
cd "$out"
if [ ! -f "$archive" ]; then
    curl -fLsS --connect-timeout 15 --max-time 120 \
        "https://downloads.es.net/pub/iperf/$archive" -o "$archive.part"
    mv -- "$archive.part" "$archive"
fi
printf '%s  %s\n' "$expected" "$archive" | sha256sum -c -
if [ ! -f "iperf-$version/configure" ]; then
    tar -xzf "$archive" --no-same-owner
fi
mkdir -p build
cd build
../iperf-"$version"/configure --host=arm-linux-gnueabihf \
    --disable-shared --enable-static --enable-static-bin --without-openssl \
    CC=arm-linux-gnueabihf-gcc \
    CFLAGS='-O2 -mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard' \
    > "$out/configure.log" 2>&1
make -j2 > "$out/build.log" 2>&1
cp src/iperf3 "$out/iperf3"
cp ../iperf-"$version"/LICENSE "$out/LICENSE"
cd "$out"
arm-linux-gnueabihf-readelf -h -l iperf3 > elf-info.txt
if grep -q INTERP elf-info.txt; then
    echo 'ERROR: executable is dynamically linked' >&2
    exit 1
fi
sha256sum iperf3 > iperf3.sha256
{
    printf 'Source: https://downloads.es.net/pub/iperf/%s\nSource SHA256: %s\n' "$archive" "$expected"
    printf 'Target: ARM Linux hard-float Cortex-A9, static; OpenSSL disabled\n'
    arm-linux-gnueabihf-gcc --version | head -n 1
    cat iperf3.sha256
} > provenance.txt
if command -v qemu-arm >/dev/null; then
    qemu-arm -cpu cortex-a9 ./iperf3 --version | tee version.txt
fi
cat iperf3.sha256
