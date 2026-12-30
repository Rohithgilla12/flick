# Other people's work in a flick release

The code in this repository is MIT (see `LICENSE`). A release archive also contains:

| File | What it is | Licence |
|---|---|---|
| `kernel/Image` | Linux 6.18.60, unmodified, built with `kernel/flick.config` by `kernel/build.sh` | GPL-2.0, text in `kernel/COPYING`. The complete source is attached to each release as `linux-6.18.60.tar.xz` |
| `guest/init`, `guest/initrd.cpio` | flick's startup program, linked with musl | musl: MIT, text in `licenses/musl.txt` |
| `bin/flick`, `bin/flick-vm` | flick, compiled with Blood, and parts of its standard library | Blood: MIT, text in `licenses/blood.txt` and `licenses/blood-third-party.md` |

Images you run come from their own publishers, under their own licences. flick contains none.
