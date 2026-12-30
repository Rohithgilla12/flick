#!/bin/sh
# Builds the guest's startup program, its initial file system, and the device tree template.
set -eu
cd "$(dirname "$0")"
docker run --rm -v "$PWD:/w" -w /w alpine:3 sh -euc 'apk add -q gcc musl-dev linux-headers cpio
gcc -O2 -static -Wall -Wextra -Wno-unused-parameter -o init init.c exec.c net.c
rm -rf /t; mkdir -p /t/dev /t/proc /t/lower /t/rw /t/r; cp init /t/init; cd /t; find . | cpio -o -H newc -R 0:0 2>/dev/null > /w/initrd.cpio'
dtc -q -I dts -O dtb -o guest.dtb guest.dts
ls -la init initrd.cpio guest.dtb
