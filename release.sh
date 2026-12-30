#!/bin/sh
# Packs what is built into dist/. Run kernel/build.sh, guest/build.sh, and build.sh first.
# usage: BLOOD_HOME=FOLDER ./release.sh    BLOOD_HOME holds Blood's LICENSE and THIRD-PARTY-NOTICES.md
set -eu
cd "$(dirname "$0")"
t=dist/flick-macos-arm64
rm -rf dist; mkdir -p $t/bin $t/kernel $t/guest $t/licenses
cp bin/flick bin/flick-vm $t/bin/
cp kernel/Image kernel/flick.config kernel/built.config kernel/build.sh $t/kernel/
cp guest/init guest/initrd.cpio guest/guest.dtb $t/guest/
cp import.py LICENSE THIRD-PARTY.md README.md $t/
V=$(sed -n 's/^V=.*:-\(.*\)}$/\1/p' kernel/build.sh)
cp licenses/musl.txt $t/licenses/
cp "$BLOOD_HOME/LICENSE" $t/licenses/blood.txt; cp "$BLOOD_HOME/THIRD-PARTY-NOTICES.md" $t/licenses/blood-third-party.md
curl -fsSL "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-$V.tar.xz" -o "dist/linux-$V.tar.xz"
curl -fsSL https://cdn.kernel.org/pub/linux/kernel/v6.x/sha256sums.asc | grep " linux-$V.tar.xz\$" | (cd dist && shasum -a 256 -c -)
for f in COPYING LICENSES/preferred/GPL-2.0 LICENSES/exceptions/Linux-syscall-note; do tar -xOf "dist/linux-$V.tar.xz" "linux-$V/$f"; done > $t/kernel/COPYING
(cd dist && tar --no-xattrs --no-mac-metadata --uid 0 --gid 0 --uname root --gname wheel -czf flick-macos-arm64.tar.gz flick-macos-arm64 && shasum -a 256 flick-macos-arm64.tar.gz > flick-macos-arm64.tar.gz.sha256)
ls -la dist
