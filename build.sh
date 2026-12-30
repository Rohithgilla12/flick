#!/bin/sh
# Builds and signs the host programs into bin/. BLOOD names the compiler (https://github.com/anomalyco/blood), tested with 0.0.26.
set -eu
cd "$(dirname "$0")"
mkdir -p bin
B=${BLOOD:-blood}
(cd vm && "$B" build flickvm.main -o ../bin/flick-vm)
codesign -s - --entitlements vm/entitlements.plist -f bin/flick-vm 2>/dev/null
(cd client && "$B" build flick.main -o ../bin/flick)
