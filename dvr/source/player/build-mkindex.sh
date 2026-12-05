#!/bin/sh
# Debian: cross-build mkindex and player-status.so. mkindex links against the vendor glibc 2.18 and libnexus.so from the
# preserved playback runtime (so no Debian glibc symbol versions leak in).
# Build in a writable checkout on the build host. Set VENDOR_RUNTIME first.
#   VENDOR_RUNTIME="$PWD/inputs/vendor-runtime" sh source/player/build-mkindex.sh
set -eu
cd "$(dirname "$0")"
relocations=${ARM_RELOCATIONS_LD:-../../build/arm-relocations.ld}
# Matching device libraries are obtained separately.
runtime=${VENDOR_RUNTIME:?Set VENDOR_RUNTIME to an unpacked matching vendor chroot}
v=$runtime/opt/playback-test/lib
for name in libnexus.so libnxclient.so libc.so.6 ld-linux-armhf.so.3 libpthread.so.0 librt.so.1 libdl.so.2 libm.so.6; do
    [ -f "$v/$name" ] || { echo "Missing vendor build input: $v/$name" >&2; exit 1; }
done
arm-linux-gnueabihf-gcc -g0 -ffile-prefix-map="$PWD"=/src -fdebug-prefix-map="$PWD"=/src -fmacro-prefix-map="$PWD"=/src -std=gnu11 -O2 -Wall -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard \
    -fno-pie -no-pie -nostdlib -fno-builtin -fno-stack-protector -U_TIME_BITS -D_TIME_BITS=32 \
    -Wl,--dynamic-linker=/lib/ld-linux-armhf.so.3 -Wl,--build-id=none -Wl,-T,"$relocations" -Wl,-rpath-link,"$v" \
    -o mkindex mkindex.c "$v/libnexus.so" "$v/libpthread.so.0" "$v/librt.so.1" "$v/libdl.so.2" "$v/libm.so.6" "$v/libc.so.6" -lgcc
arm-linux-gnueabihf-readelf -d mkindex | grep -E 'NEEDED|INTERP' || true
arm-linux-gnueabihf-readelf -l mkindex | grep -i interpreter || true
if arm-linux-gnueabihf-nm -D --undefined-only mkindex | grep -E '@GLIBC_2\.(19|2[0-9]|3[0-9])'; then
    echo INCOMPATIBLE_GLIBC_SYMBOL; exit 1
fi
sha256sum mkindex
# The overlay's status preload (same flags as player-controls.so).
arm-linux-gnueabihf-gcc -g0 -ffile-prefix-map="$PWD"=/src -fdebug-prefix-map="$PWD"=/src -fmacro-prefix-map="$PWD"=/src -std=c11 -O2 -Wall -fPIC -shared -nostdlib -fno-builtin -fno-stack-protector \
    -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard -Wl,--build-id=none -Wl,-T,"$relocations" \
    -o player-status.so player-status.c
if arm-linux-gnueabihf-nm -D --undefined-only player-status.so | grep -E '__isoc23|__.*64'; then
    echo INCOMPATIBLE_GLIBC_SYMBOL; exit 1
fi
sha256sum player-status.so
# Remote mapping preload (Left/Right skip via player-status.so). Host-test first.
gcc -g0 -O2 -ffile-prefix-map="$PWD"=/src -std=c11 -fno-builtin -o test-player-controls test_player_controls.c player-controls.c
./test-player-controls && echo PLAYER_CONTROL_MAPPING_TESTS_PASSED
arm-linux-gnueabihf-gcc -g0 -ffile-prefix-map="$PWD"=/src -fdebug-prefix-map="$PWD"=/src -fmacro-prefix-map="$PWD"=/src -std=c11 -O2 -fPIC -shared -nostdlib -fno-builtin -fno-stack-protector \
    -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard -Wl,--build-id=none -Wl,-T,"$relocations" \
    -o player-controls.so player-controls.c
sha256sum player-controls.so
# Live TV buffer reader (waits at the end of the growing buffer file instead of EOF).
arm-linux-gnueabihf-gcc -g0 -ffile-prefix-map="$PWD"=/src -fdebug-prefix-map="$PWD"=/src -fmacro-prefix-map="$PWD"=/src -std=c11 -O2 -Wall -fPIC -shared -nostdlib -fno-builtin -fno-stack-protector     -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard -Wl,--build-id=none -Wl,-T,"$relocations"     -o player-livefile.so player-livefile.c
sha256sum player-livefile.so
# Our own player (replaces the vendor play app and the preloads above). Host-test first.
gcc -g0 -O1 -ffile-prefix-map="$PWD"=/src -std=c11 -Wall -Wextra -Werror -UNDEBUG -o test-phoenix-player test_phoenix_player.c
./test-phoenix-player
arm-linux-gnueabihf-gcc -g0 -ffile-prefix-map="$PWD"=/src -fdebug-prefix-map="$PWD"=/src -fmacro-prefix-map="$PWD"=/src \
    -U_TIME_BITS -D_TIME_BITS=32 -std=c11 -Wall -Wextra -Werror -O2 -nostdlib -fno-builtin -fno-stack-protector \
    -fno-unwind-tables -fno-asynchronous-unwind-tables -fno-pie -no-pie -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard \
    -Wl,--dynamic-linker=/lib/ld-linux-armhf.so.3 -Wl,--build-id=none -Wl,--no-as-needed -Wl,-T,"$relocations" -Wl,-rpath-link,"$v" \
    -o phoenix-player phoenix-player.c "$v/libnexus.so" "$v/libnxclient.so" "$v/libpthread.so.0" "$v/librt.so.1" "$v/libdl.so.2" "$v/libc.so.6" -lgcc
if arm-linux-gnueabihf-nm -D --undefined-only phoenix-player | grep -E '__isoc23|@GLIBC_2\.(19|2[0-9]|3[0-9])|__[[:alnum:]_]*64($|@)'; then
    echo INCOMPATIBLE_GLIBC_SYMBOL; exit 1
fi
sha256sum phoenix-player
