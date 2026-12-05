#!/bin/sh
# Debian host tests with mocked NEXUS/tuner calls (no hardware).
set -eu
cd "$(dirname "$0")"
gcc -g0 -ffile-prefix-map="$PWD"=/src -UNDEBUG -std=c11 -Wall -Wextra -Werror -Wno-pointer-to-int-cast -Wno-int-to-pointer-cast -O1 -g0 -pthread \
    -DMUXES_FILE='"test-muxes.txt"' -o test-manager test-manager.c -ldl
./test-manager
