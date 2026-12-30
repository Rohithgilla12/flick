#!/bin/sh
# Freezes every stored snapshot again at its own size, after a change to the guest or kernel.
cd "$(dirname "$0")"; bin/flick stop
for s in store/*/*.snap; do
  z=$(basename "$s" .snap); bin/flick-vm freeze "$(dirname "$s")" "$s.part" kernel/Image guest "${z%x*}" "${z#*x}" 2>&1 | grep -v "^<" | sed "s|^|$s: |"
  [ -f "$s.part" ] || { echo "$s failed"; exit 1; }; mv "$s.part" "$s"
done
