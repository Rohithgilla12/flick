#!/bin/sh
# Builds the guest kernel in a container; writes Image and the final config next to this file.
# The source tree stays in the Docker volume flick-kernel, so rebuilds are quick. Remove it with: docker volume rm flick-kernel
set -eu
cd "$(dirname "$0")"
V=${V:-6.18.60}
docker run --rm -v "$PWD:/w" -v flick-kernel:/src alpine:3 sh -euc '
apk add -q build-base bison flex bc perl linux-headers elfutils-dev openssl-dev bash findutils diffutils xz curl gmp-dev mpc1-dev mpfr-dev
cd /src
[ -f linux-'$V'/Makefile ] || {
curl -fsSLO https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-'$V'.tar.xz
curl -fsSL https://cdn.kernel.org/pub/linux/kernel/v6.x/sha256sums.asc | grep " linux-'$V'.tar.xz$" | sha256sum -c -
tar xf linux-'$V'.tar.xz; rm linux-'$V'.tar.xz; }
cd linux-'$V'
make -s KCONFIG_ALLCONFIG=/w/flick.config allnoconfig
grep -E "^CONFIG_.*=" /w/flick.config | while IFS= read -r l; do
  k=${l%%=*}; case $l in *=n) grep -q "^$k=" .config && echo "UNWANTED $l" ;; *) grep -qxF "$l" .config || echo "MISSING $l" ;; esac; done || true
cp .config /w/built.config
nice make -s -j8 Image
cp arch/arm64/boot/Image /w/Image; ls -la /w/Image'
