#!/bin/sh
# Installs or updates flick for this user:
#   curl -fsSL https://raw.githubusercontent.com/Rohithgilla12/flick/main/install.sh | sh
# FLICK_HOME chooses the folder (default ~/.flick), and FLICK_LINK where the `flick` command goes (default ~/.local/bin).
# To remove it: flick stop; rm -r ~/.flick ~/.local/bin/flick
set -eu
home=${FLICK_HOME:-$HOME/.flick}
link=${FLICK_LINK:-$HOME/.local/bin}
from=${FLICK_FROM:-https://github.com/Rohithgilla12/flick/releases/latest/download}
say() { printf 'flick: %s\n' "$*" >&2; }
stop() { say "$*"; exit 1; }

[ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] || stop "this needs a Mac with Apple silicon"
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 15 ] || stop "this needs macOS 15 or later"
[ "$(sysctl -n kern.hv_support 2>/dev/null)" = 1 ] || stop "this Mac cannot run VMs. Inside another VM, such as a hosted CI runner, that is normal"
xcode-select -p >/dev/null 2>&1 || stop "flick needs Apple's command line tools. Run: xcode-select --install"

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
name=flick-macos-arm64.tar.gz
say "downloading"
curl -fsSL -o "$tmp/$name" "$from/$name"
curl -fsSL -o "$tmp/$name.sha256" "$from/$name.sha256"
(cd "$tmp" && shasum -a 256 -c "$name.sha256" >/dev/null) || stop "the download is damaged"

# Waiting VMs and saved ones belong to the version before. Images and servers stay.
if [ -x "$home/bin/flick" ]; then "$home/bin/flick" stop >/dev/null 2>&1 || true; fi
mkdir -p "$home" "$link"
find "$home/store" -name '*.snap' -maxdepth 2 -delete 2>/dev/null || true
tar -xzf "$tmp/$name" -C "$home" --strip-components 1
ln -sf "$home/bin/flick" "$link/flick"
say "installed $("$home/bin/flick" --version) in $home"
case ":$PATH:" in *":$link:"*) ;; *) say "add $link to your PATH, or run $link/flick" ;; esac
say "try: flick run alpine echo hello"
