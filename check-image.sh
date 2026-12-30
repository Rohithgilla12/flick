#!/bin/sh
# usage: check-image.sh REF DIR   Compares rootfs.erofs, as read by erofs-utils, with docker's export: names, types, modes, owners, link counts, sizes, times, contents.
set -eu
c=$(docker create "$1" none 2>/dev/null || docker create "$1")
docker export "$c" -o "$2/export.tar"; docker rm "$c" >/dev/null
docker run --rm --mount "type=bind,source=$(cd "$2" && pwd),target=/w" alpine:3 sh -euc '
apk add -q erofs-utils tar findutils coreutils
fsck.erofs /w/rootfs.erofs | tail -1
mkdir /a /b; fsck.erofs --extract=/a --preserve /w/rootfs.erofs >/dev/null; tar -C /b --numeric-owner -xpf /w/export.tar
for d in a b; do (cd /$d
  find . -mindepth 1 \( -path ./dev -o -path ./proc -o -path ./sys -o -path ./.dockerenv -o -path ./etc/hosts -o -path ./etc/hostname -o -path ./etc/resolv.conf -o -path ./etc/mtab \) -prune -o \( -type d -printf "%p %y %m %U %G\n" -o -printf "%p %y %m %U %G %n %s %l %T@\n" \) | sed "s/\.[0-9]*$//" | sort > /$d.meta
  find . \( -path ./dev -o -path ./proc -o -path ./sys -o -path ./etc/hosts -o -path ./etc/hostname -o -path ./etc/resolv.conf -o -path ./.dockerenv \) -prune -o -type f -print0 | sort -z | xargs -0 -r sha256sum > /$d.sum); done
diff /a.meta /b.meta | head -8 && diff /a.sum /b.sum | head -8; echo "compared $(wc -l < /a.meta) entries, $(wc -l < /a.sum) file contents, differences: $(diff /a.meta /b.meta | grep -c "^[-+][^-+]" || true) $(diff /a.sum /b.sum | grep -c "^[-+][^-+]" || true)"'
rm "$2/export.tar"
