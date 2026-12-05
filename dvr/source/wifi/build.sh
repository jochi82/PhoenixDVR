#!/bin/sh
# Cross-build the Wi-Fi DMA helper against the matching vendor runtime.
#   VENDOR_RUNTIME="$PWD/inputs/vendor-runtime" sh source/wifi/build.sh
set -eu
cd "$(dirname "$0")"
relocations=${ARM_RELOCATIONS_LD:-../../build/arm-relocations.ld}
runtime=${VENDOR_RUNTIME:?Set VENDOR_RUNTIME to an unpacked matching vendor chroot}
v=$runtime/opt/playback-test/lib
for name in libnexus.so libnxclient.so libc.so.6 ld-linux-armhf.so.3 libpthread.so.0 librt.so.1 libdl.so.2 libm.so.6; do
    [ -f "$v/$name" ] || { echo "Missing vendor build input: $v/$name" >&2; exit 1; }
done
# Stock glibc 2.18 ARM time ABI and start-up path, as the tuner manager.
arm-linux-gnueabihf-gcc -g0 -ffile-prefix-map="$PWD"=/src -fdebug-prefix-map="$PWD"=/src -fmacro-prefix-map="$PWD"=/src \
    -U_TIME_BITS -D_TIME_BITS=32 -std=c11 -Wall -Wextra -Werror -O2 -nostdlib -fno-builtin -fno-stack-protector -fno-unwind-tables -fno-asynchronous-unwind-tables \
    -fno-pie -no-pie -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard \
    -Wl,--dynamic-linker=/lib/ld-linux-armhf.so.3 -Wl,--build-id=none -Wl,--no-as-needed -Wl,-T,"$relocations" \
    -Wl,-rpath-link,"$v" -o wifi-dma wifi-dma.c \
    "$v/libnexus.so" "$v/libnxclient.so" "$v/libpthread.so.0" "$v/librt.so.1" "$v/libdl.so.2" "$v/libm.so.6" "$v/libc.so.6" -lgcc
arm-linux-gnueabihf-readelf -h wifi-dma | grep -E 'Class:|Machine:|Flags:'
if arm-linux-gnueabihf-nm -D --undefined-only wifi-dma | grep -E '__isoc23|@GLIBC_2\.(19|2[0-9]|3[0-9])|__[[:alnum:]_]*64($|@)'; then
 echo 'ERROR: incompatible versioned runtime symbol'; exit 1
fi
sha256sum wifi-dma
