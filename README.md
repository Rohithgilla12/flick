# flick

Run any arm64 Docker image on an Apple silicon Mac, with every command in its own Linux VM, in about 5 ms.

```
$ flick run alpine echo hello
hello
```

![A hurdle race: 100 containers one after another. flick is done after 0.50 s, when Docker is on its second](docs/race.gif)

Every hurdle is a container, cleared at its recorded time. [Watch the whole film (30 s)](https://github.com/Rohithgilla12/flick/releases/download/v0.2.0/flick-launch.mp4), in which Docker finishes too. "Docker" there is OrbStack. Docker Desktop needed 12.5 s for the same 100 containers, about half as long as OrbStack.

There is no service to install or start. It is written in [Blood](https://github.com/anomalyco/blood), with a small C program inside the VM.

## Install

Needs an Apple silicon Mac, macOS 15 or later, and Apple's command line tools. Docker is not needed.

```
curl -fsSL https://raw.githubusercontent.com/Rohithgilla12/flick/main/install.sh | sh
```

This puts everything in `~/.flick` and links the command from `~/.local/bin`. To remove it: `flick stop; rm -r ~/.flick ~/.local/bin/flick`.

It has been tested on one machine so far, an M2 Max with macOS 27.3. Reports from other Macs are welcome.

## Use

The options are Docker's.

```
flick run -v "$PWD:/w" -w /w python:3.14-slim python3 app.py    # one command, in a fresh VM
flick run --cpus 4 -m 4g python:3.14-slim python3 build.py      # a bigger VM
flick run -d --name web -p 8080:80 nginx:alpine                 # a server in the background
flick exec -it web sh                                           # a shell inside it
flick logs -f web
flick stop web
```

The first use of an image downloads it and saves a frozen VM of it, which takes a few seconds. After that, it is ready.

## How fast

Apple M2 Max, 12 cores, macOS 27.3. OrbStack has Docker Engine 29.8.2, and Docker Desktop 4.103.0 has 29.10.2, both with their default settings. Times are medians of the whole command, as a user would see it, and all three took turns in one run.

| | flick | Docker Desktop | OrbStack | flick against the faster one |
|---|---|---|---|---|
| `run alpine echo hello` | 5.4 ms | 135 ms | 242 ms | **25x** |
| `run python python3 -c 'print(7)'` | 13 ms | 147 ms | 257 ms | **11x** |
| `run -d nginx` until its first page | 21 ms | 99 ms | 164 ms | **4.8x** |
| `exec` in a running server, `echo` | 4.1 ms | 36 ms | 38 ms | **8.7x** |
| `stop` nginx | 23 ms | 141 ms | 183 ms | **6.2x** |
| 100 `echo` commands, one after another | 0.45 s | 12.5 s | 22.8 s | **28x** |

10 to 40 runs each, and 3 for the last row. Run it yourself with `python3 bench/short.py`. macOS itself needs 2.9 ms to launch any program at all.

### Big projects

A shared folder (`-v "$PWD:/w"`) with a `node_modules` of 92,447 files and folders:

| | flick | OrbStack | Docker Desktop | flick against the faster one |
|---|---|---|---|---|
| `ls -lR` | 0.50 s | 2.71 s | 6.83 s | **5.4x** |
| Read every file (`tar`) | 2.44 s | 4.40 s | 15.5 s | **1.8x** |
| `du -s` | 0.45 s | 0.66 s | 8.05 s | **1.5x** |
| `find -size +100k` | 0.48 s | 0.66 s | 8.24 s | **1.4x** |
| `find`, names only | 0.50 s | 0.67 s | 2.08 s | 1.3x |
| `grep -r` | 3.76 s | 3.93 s | 14.2 s | about the same |
| `npm ls --all` | 0.52 s | 0.63 s | 0.56 s | about the same |

Medians of 3 runs, with 1 CPU for flick and 12 for the others. Compilers gain nothing: `tsc` took 0.38 s against 0.40 s in OrbStack, and `webpack` 1.07 s against 0.90 s. Run it yourself with `python3 bench/folders.py PROJECT`. A large `npm ci` needs more than the default 1 GB of memory: use `-m 4g`.

### CI jobs

flick removes the waiting around the work, and not the work itself. So the gain depends on how long your steps are.

| Job | OrbStack | flick | |
|---|---|---|---|
| 100 short steps, one after another | 23.0 s | 0.50 s | **46x** |
| Flask's 22 test files, each in a fresh machine, 4 at a time | 9.4 s | 1.9 s | **4.9x** |
| The same, one after another | 19.2 s | 6.8 s | **2.8x** |
| Flask's whole suite on Python 3.11 to 3.14 (1,952 tests), run again in the same checkout | 7.8 s | 3.6 s | **2.2x** |
| 5 test suites, each with its own new Postgres | 7.9 s | 3.9 s | **2.0x** |
| The whole suite on the 4 Pythons in a new checkout, with type check and lint | 10.1 s | 6.6 s | **1.5x** |

These jobs were not measured with Docker Desktop, which starts containers in about half the time of OrbStack. So expect smaller ratios against it.

Every job ran in a fresh container on both sides, sides alternated, and both had to pass the same number of tests. Medians of 3 runs, or 12 for flick's short steps. Images were already on the machine, so downloads do not count.

The first row was measured on a quiet Mac, and the others on a Mac in normal use (load average 6 to 10). OrbStack loses more time there, so expect smaller ratios on an idle Mac. Much of the gain in the Python rows comes from one thing: official Python images have no compiled standard library, so every new container compiles it again. flick does that once, when it prepares the image. A Docker image that you build with compiled modules would gain that part too.

Run it yourself with `python3 bench/ci.py FOLDER`.

**Where this applies:** a Mac you own that runs CI jobs, or the same checks on your laptop before you push. flick does not run on Linux, and GitHub's hosted macOS runners [do not support nested virtualisation](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), so it cannot run there either.

**When Docker is faster:** one long, heavily parallel job at the default size. Docker uses all cores, and flick gives a VM 1 CPU unless you ask for more. Compiling Python's standard library took 1.46 s with 1 CPU, 0.48 s with `--cpus 8`, and 0.87 s in OrbStack.

## How it works

**1. Boot once, and freeze.** Linux and the image start one time. The running VM is saved to a file.

    [Linux + image, running] ── save ──> snapshot

**2. Wake copies before anyone asks.** A small pool keeps a few woken VMs waiting. They share the image and unchanged memory.

    snapshot ── wake ──> [VM] [VM] [VM] [VM]   waiting

**3. Hand over the command.** `flick` passes the command, and its own input and output, to a waiting VM.

    flick ── command, stdin, stdout, stderr ──> [VM] ── runs it ──> exit status

**4. Throw the VM away.** Nothing leaks into the next command, because each VM serves only one. The pool wakes a replacement.

    [VM] ✕        snapshot ── wake ──> [VM]

What this costs: about 37 MB for each waiting VM, an uncompressed copy of every image on disk, and a snapshot for each size you use. The pool shrinks after 30 quiet seconds and is gone after 10 minutes.

[docs/design.md](docs/design.md) has the rest: files, network, sizes, servers, `exec`, every trade-off, and all measurements.

## Limits

- Apple silicon Macs and arm64 images only.
- No `docker build`, compose, or named volumes. Unknown options are refused, and never ignored.
- Outgoing TCP and DNS work. Other UDP, ping, and outgoing IPv6 do not.
- Servers have no restart policy, and what they write is gone when they end, unless it is in a `-v` folder.
- macOS allows 128 VMs at a time.

**Security:** each command has its own kernel, and the program that answers it was tested with a hostile guest. No security specialist has reviewed it, so do not rely on it alone for truly hostile code. A command can use the network, and it has your rights inside the folders you share with `-v`. `--network none` turns the network off.

## Build it

Needs [Blood](https://github.com/anomalyco/blood) 0.0.26, Docker (for the Linux parts), and `dtc`.

```
kernel/build.sh && guest/build.sh && ./build.sh
bin/flick run alpine echo hello
```

The tests are in `tools/`. Most compare flick with Docker, so they need both.

## Licence

MIT. Releases also contain a Linux kernel (GPL-2.0), and its source is attached to each release. See [THIRD-PARTY.md](THIRD-PARTY.md).
