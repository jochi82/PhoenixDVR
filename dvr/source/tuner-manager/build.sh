#!/bin/sh
# Cross-build the standalone tuner manager against the matching vendor runtime.
#   VENDOR_RUNTIME="$PWD/inputs/vendor-runtime" sh source/tuner-manager/build.sh
set -eu
cd "$(dirname "$0")"
relocations=${ARM_RELOCATIONS_LD:-../../build/arm-relocations.ld}
runtime=${VENDOR_RUNTIME:?Set VENDOR_RUNTIME to an unpacked matching vendor chroot}
v=$runtime/opt/playback-test/lib
for name in libnexus.so libnxclient.so libc.so.6 ld-linux-armhf.so.3 libpthread.so.0 libdl.so.2; do
    [ -f "$v/$name" ] || { echo "Missing vendor build input: $v/$name" >&2; exit 1; }
done
# Preserve the stock glibc 2.18 ARM time ABI, not Debian's time64 default. No Debian crt
# files: manager.c has its own _start that enters the vendor __libc_start_main.
arm-linux-gnueabihf-gcc -g0 -ffile-prefix-map="$PWD"=/src -fdebug-prefix-map="$PWD"=/src -fmacro-prefix-map="$PWD"=/src \
    -U_TIME_BITS -D_TIME_BITS=32 -std=c11 -Wall -Wextra -Werror -O2 -nostdlib -fno-builtin -fno-stack-protector -fno-unwind-tables -fno-asynchronous-unwind-tables \
    -fno-pie -no-pie -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard \
    -Wl,--dynamic-linker=/lib/ld-linux-armhf.so.3 -Wl,--build-id=none -Wl,--no-as-needed -Wl,-T,"$relocations" \
    -Wl,-rpath-link,"$v" -o tuner-manager manager.c \
    "$v/libnexus.so" "$v/libnxclient.so" "$v/libpthread.so.0" "$v/libdl.so.2" "$v/libc.so.6" -lgcc
arm-linux-gnueabihf-readelf -h tuner-manager | grep -E 'Class:|Machine:|Flags:'
arm-linux-gnueabihf-readelf -d tuner-manager | grep -E 'NEEDED' || true
if arm-linux-gnueabihf-nm -D --undefined-only tuner-manager | grep -E '__isoc23|@GLIBC_2\.(19|2[0-9]|3[0-9])|__[[:alnum:]_]*64($|@)'; then
 echo 'ERROR: incompatible versioned runtime symbol'; exit 1
fi
sha256sum tuner-manager
