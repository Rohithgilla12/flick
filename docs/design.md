# flick: any arm64 Docker image, each command in its own Linux VM

Date: 2026-12-30. Machine: Apple M2 Max, macOS 27.3. Code: this repository (about 6,000 lines with its tests: Blood for the Mac side, C for the guest, Python for the importer).

```
flick run -v "$PWD:/w" -w /w python:3.14-slim-trixie python3 app.py
flick run --cpus 4 -m 4g python:3.14-slim-trixie python3 build.py
flick run -d --name web -p 8080:80 nginx:alpine
flick logs -f web
flick exec -it web sh
flick stop web
```

## Results

Whole process, sides interleaved in one run, every output checked, load average about 6 on 12 cores. "Docker" is Docker Engine 29.8.2 in OrbStack throughout, except in the next section.

| `echo hello` | n | Median | p95 |
|---|---|---|---|
| macOS launching any program (`/usr/bin/true`) | 100 | 2.9 ms | 3.6 ms |
| **flick, Alpine image** | 100 | **4.7 ms** | 5.5 ms |
| An earlier experiment, same run | 100 | 8.5 ms | 10.7 ms |
| `docker run --rm` (separate run) | 12 | 224 ms | 269 ms |

| Other | n | Median | p95 |
|---|---|---|---|
| Asking a waiting VM directly, no `flick` launch: `echo hello` | 200 | 0.77 ms | 1.12 ms |
| Same: Python, `print(7)` | 100 | 12.1 ms | 13.3 ms |
| flick, Python `print(7)` | 100 | 17.8 ms | 20.3 ms |
| `docker run` Python `print(7)` | 12 | 237 ms | 254 ms |
| flick with no waiting VM (`flick-vm once`) | 40 | 6.3 ms | 7.5 ms |
| 50 commands, 12 at once: flick 0.07 s, Docker 4.7 s | 1 | | |

That experiment measured 5.4 ms a day earlier, when the machine was quieter. Compare only within one run.

### Docker Desktop

A later run with flick 0.3.0, OrbStack, and Docker Desktop 4.103.0 (engine 29.10.2) at their default settings, sides in random order, load average 4 to 5. Median, with the range:

| | n | Docker Desktop | OrbStack | flick |
|---|---|---|---|---|
| `echo hello` | 40 | 135 ms (108 to 170) | 242 ms (213 to 310) | 5.4 ms (4.5 to 8.2) |
| Python `print(7)` | 20 | 147 ms (134 to 166) | 257 ms (220 to 289) | 13.0 ms (12.0 to 19.3) |
| `run -d` until nginx answers its first page | 10 | 99 ms (94 to 129) | 164 ms (129 to 205) | 21 ms (18 to 26) |
| `exec` `echo hi` | 30 | 36 ms (33 to 45) | 38 ms (35 to 46) | 4.1 ms (3.6 to 5.4) |
| `stop` nginx | 10 | 141 ms (126 to 164) | 183 ms (166 to 210) | 23 ms (15 to 24) |
| 100 `echo` commands | 3 | 12.5 s | 22.8 s | 0.45 s |

Docker Desktop starts containers in about half the time of OrbStack here, and is much slower with large shared folders: `find -size +100k` over 92,447 files took 8.24 s, against 0.66 s in OrbStack and 0.48 s in flick. We do not know why. The CI jobs below were measured only against OrbStack.

### Different sizes

A separate run after `--cpus` and `-m` were added, whole process, all sides in random order, load average about 3.7. "Before" is the build without them.

| Median | n (Docker) | Before | 1 CPU, 1g (default) | 2 CPUs, 1g | 4 CPUs, 4g | 8 CPUs, 8g | Docker, 12 CPUs |
|---|---|---|---|---|---|---|---|
| `echo hello` | 120 (10) | 4.5 ms | 4.6 ms | 4.7 ms | 5.0 ms | 5.2 ms | 223 ms |
| Python `print(7)` | 50 (8) | 17.8 ms | 17.8 ms | 18.3 ms | 19.2 ms | 19.9 ms | 246 ms |
| Compiling Python's standard library | 4 (4) | 1,473 ms | 1,455 ms | 970 ms | 652 ms | 482 ms | 870 ms |

The first use of a new size boots and saves it once: about 0.25 s at 1 GB, 0.33 s at 8 GB, and 1.2 s at 32 GB.

### Background servers

A separate run after `-d` was added, whole process, all sides in random order, load average about 8.

| Median | n (Docker) | flick | Docker |
|---|---|---|---|
| `run -d` returns | 40 (8) | 5.1 ms | 124 ms |
| `run -d` until nginx answers its first page | 15 (6) | 20 ms | 203 ms |
| `stop` nginx | 15 (6) | 24 ms | 174 ms |

Normal commands did not slow down in the same run: `echo` 4.6 ms against 4.5 ms before (n=150), Python 16.5 ms against 16.6 ms (n=50). 40 nginx servers started in 0.13 s, all answered, and all stopped in 0.07 s. One uses 13 to 42 MB of memory (three looked at). An idle `sleep` uses 0.08% of one CPU.

### Commands inside a running server

A separate run after `exec` was added, whole process, all sides in random order, load average about 6.

| Median | n (Docker) | flick | Docker |
|---|---|---|---|
| `exec` `echo hi` | 150 (20) | 4.6 ms | 56 ms |
| `exec` Python `print(7)` | 40 (15) | 12.2 ms | 68 ms |

In the same run, launching `/usr/bin/true` took 2.9 ms. `run` and `run -d` did not slow down: `echo` 5.3 ms against 5.2 ms before (n=150), `run -d` 5.6 ms against 5.6 ms (n=40).

Large amounts of data, two runs each: about 1,000 MB/s into a command (Docker about 690), 820 MB/s in and out again through `cat` (Docker about 295), and 235 MB/s out of `head` (Docker 235 to 290).

### Big shared folders

A test project with a 1 GB `node_modules`: 92,447 files and folders. Whole process, 1 CPU for flick and 12 for Docker, sides alternate, 5 rounds, outputs compared, load average 3 to 7. Median seconds:

| `-v "$PWD:/w"` | Docker | flick 0.2.0 | Now |
|---|---|---|---|
| `ls -lR` | 2.80 | 0.99 | 0.49 |
| `du -s` | 0.60 | 0.89 | 0.42 |
| `find -size +100k` | 0.64 | 0.91 | 0.43 |
| `find`, names only | 0.55 | 0.33 | 0.42 |
| `grep -r` | 3.56 | 4.71 | 3.31 |
| Read everything (`tar`) | 3.51 | 5.13 | 2.25 |
| `npm ls --all` | 0.60 | 0.46 | 0.46 |
| Load 15 large packages in Node | 0.63 | 0.53 | 0.51 |
| `tsc` | 0.40 | 0.39 | 0.38 |
| `eslint` | 0.37 | 0.15 | 0.14 |
| `webpack` | 0.90 | 1.06 | 1.07 |
| Unpack 15,268 files and folders | 2.95 | 2.78 | 2.90 |

The first walk after macOS has forgotten the files, 3 rounds:

| `-v "$PWD:/w"` | Docker | flick 0.2.0 | Now |
|---|---|---|---|
| `ls -lR` | 3.58 | 1.58 | 0.63 |
| `find -size +100k` | 0.97 | 1.65 | 0.61 |
| `find`, names only | 0.95 | 0.42 | 0.62 |
| `grep -r` | 14.76 | 12.27 | 7.93 |
| Read everything (`tar`) | 14.77 (4.92 to 17.23) | 15.66 | 6.39 |

This second table was measured before the last two corrections of the checks below, which did not change the first one.

What did not change: compilers, which mostly compute, and anything that creates files, because macOS itself takes about 120 us for each new file. `npm ci` of 820 packages (4 CPUs, 4 GB, 3 runs) took 20.6 to 33.2 s, against 32.5 to 35.5 s before and 30.3 to 41.8 s in Docker: too uneven to call.

Run it with `python3 bench/folders.py PROJECT`, and add `--cold` for the second table.

### CI jobs

Flask 3.1.3 with its own pinned dependencies, every job in a fresh container, 1 CPU for flick and all 12 for Docker. Sides alternate after one warm-up round, and both must pass the same number of tests. Version 0.2.0, on a Mac in normal use (load average 6 to 10).

| Median of 3 | Docker | flick | Ratio |
|---|---|---|---|
| 100 `echo` steps, one after another (12 runs for flick) | 23.05 s | 0.50 s | 46x |
| 22 test files in a fresh machine each, 4 at a time (488 tests) | 9.37 s | 1.92 s | 4.9x |
| The same, one after another | 19.23 s | 6.82 s | 2.8x |
| Whole suite on Python 3.11, 3.12, 3.13, and 3.14 (1,952 tests), again in the same checkout | 7.85 s | 3.56 s | 2.2x |
| 5 suites, each starting its own Postgres 18, a schema, and 10 checks through `exec` | 7.88 s | 3.92 s | 2.0x |
| Whole suite on the 4 Pythons in a new checkout, `mypy`, and `ruff` | 10.09 s | 6.57 s | 1.5x |

flick saves roughly 0.2 s for each container, whatever runs inside. So the ratio is large for short steps and small for long ones. The 100 steps are from a quiet Mac (load about 4). On the busier one they took 34.81 s against 0.48 s, and we quote the smaller ratio. An earlier run gave 22.39 s against 0.43 s, and one with more load 24.39 s against 0.64 s.

Version 0.1.0 on the quiet Mac, in the order of the table without the third row: 3.79, 14.04, 3.63, and 7.13 s for flick, and 5.60, 17.78, 6.81, and 8.54 s for Docker. So Docker lost up to two thirds more time to the load, while flick became faster. Two changes did that: Python modules compiled once for each image, and a thread priority that macOS respects on a busy Mac. On an idle Mac only the first one helps.

## How it works, one step at a time

**Step 1. Wake a frozen VM.** Booting takes far too long, so each image boots once and is saved.

    flick-vm ── wakes ──> [frozen Linux + image]      6.3 ms

**Step 2. Wake it before anyone asks.** A pool keeps woken VMs waiting. Each serves one command, dies, and is replaced.

    pool ── keeps 4 ──> [VM] [VM] [VM] [VM]
                          ^
    flick ── command ─────┘                           4.7 ms

- Gain: the user never waits for the wake. `flick` itself does not load Apple's VM framework, which costs about 1 ms.
- Cost: 37 MB for each waiting VM. A pool shrinks to one VM after 30 quiet seconds and ends after 10 minutes.

**Step 3. Hand over the files, not the bytes.** `flick` passes its own stdin, stdout, and stderr to the VM process. Nothing is copied through a middleman.

    flick ── stdin/stdout/stderr ──> VM process ── shared memory ──> command

**Step 4. The image is memory, not a disk.** The importer merges an image's layers into one read-only file, which is mapped into every VM. Writes go to memory and vanish with the VM.

    [VM] [VM] [VM]  each: own writes on top
       \   |   /
      one image file in the Mac's file cache

- Gain: no disk driver, and all VMs share one copy.
- Cost: an image takes its full uncompressed size on disk, and everything a command writes counts against its 1 GB of memory.

**Step 5. Folders and network, answered by the VM process.** The guest's kernel turns file access in a `-v` folder into messages. A relay in the guest does the same for TCP connections. The VM process answers with ordinary macOS calls.

    command ── file or socket ──> guest kernel ── message ──> VM process ── open(), connect()

**Step 6. One frozen VM for each size.** A frozen VM has a fixed number of CPUs and a fixed amount of memory. So each size of an image is its own snapshot with its own pool. The first use of a size creates both.

    flick run IMAGE                  ──> pool 1 CPU, 1 GB   ──> [VM] [VM] ...
    flick run --cpus 4 -m 4g IMAGE   ──> pool 4 CPUs, 4 GB  ──> [VM] [VM] ...
                                           both read the same image file

- Gain: the default keeps its speed, and `nproc` and `free` inside show the real size, so programs size themselves correctly.
- Cost: each size tried leaves a snapshot of about 50 MB (1 GB VM) to 650 MB (32 GB VM), and has its own waiting VMs. `flick pull` removes an image's old snapshots. Deleting a `.snap` file by hand is also safe once its pool has stopped.

**Step 7. Only the first CPU may use devices.** Each CPU is a thread of the VM process.

    CPU 0 thread ── guest code, and all devices ──> files, sockets, output
    CPU 1..n     ── guest code only
                    touches a device? the VM ends

- Gain: the file and network code stays single-threaded, so a hostile guest cannot make two threads race in it. No locks.
- Cost: input and output of one VM never use more than one CPU.

While a VM waits, its extra CPUs are stopped. When a command arrives, all clocks move forward by the same amount, so time never runs backwards between CPUs.

**Step 8. A background server looks after itself.** `flick run -d` makes a folder for the server and hands its log and a small control socket to the VM process, in the place where a normal command gets the user's stdin and stdout. Once the server's program runs, `flick` leaves.

    1. flick ── log, control socket, request ──> VM process
    2. flick <── "it runs", or the error ─────── VM process
    3. (flick is gone)                           VM process ──> servers/web/log
    4. flick stop web ── signal ──> servers/web/control ──> VM process

- Alive or not: the VM process holds a lock on the log. macOS drops the lock when the process ends, even in a crash. So `ps` never trusts an old process number.
- Errors: a taken port or a missing command is reported by `run -d` itself, with Docker's exit codes, and leaves no server behind.
- `stop` sends the signal the image asks for, waits 10 seconds, then ends the VM.
- Gain: no background service. Nothing central can crash, need an update, or take all servers down.
- Cost: nothing restarts a server that ends, and none come back after a restart of the Mac.

**Step 9. `exec` is one more stream of the network relay.** The server's folder gets a third socket, `exec`. The VM process treats it like a published port, and it leads to PID 1 in the guest instead of to a program's port.

    1. flick exec ── connects ──> servers/web/exec ──> VM process ── stream ──> relay in the guest
    2. relay ── hands over the stream ──> PID 1 ── starts ──> one small session process
    3. session ── joins the server's processes and files, starts ──> command
    4. flick exec <══ input, output, signals, exit status ══> session <══> command

- `flick exec` copies the input and output itself. `run` hands its files to the VM process (step 3), but a server's VM process has one thread for all of its files and sockets. If that thread waited for a user who paused a long listing, the whole server would stop.
- Gain: a paused `exec` stops only its own command. The relay's numbering and waiting were already built and tested.
- Cost: every byte is copied once more, and each `exec` adds a small process in the guest.
- The command gets the server's user, folder, and `-e` values, as in Docker. It works with `--network none`, and the server's own programs cannot reach the socket.
- When its client is killed, the command ends too. Docker leaves it running. `exec -d` starts one that stays.
- A server can only end once every process in it has been cleaned up. So the session process never waits for its client while the command lives, and PID 1 takes over if a session process dies.

**Step 10. Big shared folders: fewer questions, and answers prepared early.** Step 5 costs one message for each question. A `node_modules` with 92,000 files means 92,000 questions just to list it with sizes. Each took about 12 us: 7 for macOS to look, and 5 for the message.

First, one answer carries a whole page of a folder:

    before   guest ── "names in this folder?" ──> VM process
             guest ── "details of a?" ──────────> VM process
             guest ── "details of b?" ──────────> VM process      ... once for each file

    now      guest ── "names in this folder?" ──> VM process ── one macOS call for all of them
                   <══ names and all details ════

Second, a small file's contents go along with the answer to its open:

    before   open, read, read again for the end, close            5 messages
    now      open <══ contents (up to 64 KB)                      2 messages

Third, once a walk goes two folders deep, four helper threads work ahead of it:

    guest ── folder 1 ──> VM process           helpers ──> folders 2, 3, 4 ... 17
    guest ── folder 2 ──> VM process           (already read: checks it, and answers)

- Gain: listing with details is about twice as fast as in 0.2.0, and so is reading everything.
- Cost: a listing of names alone is about 0.1 s slower for 92,000 files, because the details come along.
- Step 7 still holds. Only the first CPU's thread talks to the guest and touches the folder's state. A helper gets a copy of a name and a folder to look in, and what it finds is checked again before use.

The difficult part is not speed but staying right when the Mac changes a file. The rule is that **a program that opens a file sees it as it is now**:

    1. guest ── "open f" ──> VM process: is f still what the guest was last told?
    2.   yes  <── "go on, and keep the contents you have"
    3.   no   <── "forget the details, and look the name up again"
         guest ── "look up f", "open f" ──> new size, new contents

Without an open, the guest may use a file's details and its name for up to a second, as before.

The guest's clock runs on a counter that stands still while the Mac sleeps. The VM process compares it with the Mac's clock every 5 seconds and has the guest set its clock again when they differ by more than 0.2 s. This also covers long normal commands.

| Choice | Alternative | Why |
|---|---|---|
| Relay TCP streams | A full network stack on the Mac | A few hundred lines instead of thousands, and VPNs just work. Cost: no UDP except DNS, and no ping |
| Answer file messages in the VM process | A separate file server | Nothing extra to start. Cost: that process must not trust the guest |
| One snapshot for each size | One large VM with Linux limits, as Docker does | Extra CPUs cost every small command 0.1 to 0.6 ms. Cost: a short wait the first time |
| One snapshot for each size | Add CPUs and memory after waking | That work would happen while the user waits. Not built or measured |
| Compile Python's modules once, when an image is prepared | Leave the image exactly as it is | Official Python images hold no bytecode, so every new container compiled the standard library again: 60% of the work of importing pytest and Flask. Cost: files that the image does not have, about 20 MB, and a longer first use. `FLICK_PYC=0` turns it off |
| Compile Python's modules once, when an image is prepared | Keep a bytecode cache that VMs write to | One VM could then change what the next one runs |
| A set thread priority, 37 | macOS's quality of service | macOS drops that for good once a thread has asked to run at once, as the CPU thread does when a command arrives, and ignores it in programs that some apps start. On a very busy Mac such a VM got 2% of a core. Cost: a long command in flick goes ahead of ordinary background work |
| 1 CPU by default | 4 by default | Most commands are short. `FLICK_CPUS` and `FLICK_MEMORY` change it. Cost: heavy commands are slower unless you ask |
| Fresh memory for the empty parts of a snapshot | Read them from the file | Using 3 GB took 0.66 s instead of 0.9 s, and no longer fills the Mac's file cache with another 3 GB of zeros |
| Each server looks after itself | One background service, as Docker has | Less code, and no single point of failure. Cost: no restart policy |
| Each server looks after itself | Leave a hidden `flick` running for each | One process less, and start errors reach the user |
| `exec` over the relay, copied by the client | Hand the files over, as `run` does | A paused reader cannot freeze the server. Cost: one more copy |
| End an `exec` command with its client | Leave it running, as Docker does | Timed-out commands do not pile up in a server. Cost: use `-d` for those that should stay |
| One log with both streams marked | Plain text | `logs` can keep stdout and stderr apart, in order. Cost: read it with `flick logs`, not `tail` |
| Better answers to the same messages | A virtio file device, as Docker's VMs have | It would make each message cheaper, but not fewer, and give a hostile guest a much larger program to attack. Still possible later |
| Better answers to the same messages | Copy `node_modules` into the image | Fastest of all, but then the folder in the VM is not the one on the Mac |
| Send the program back to look again after a change | Only tell the guest that its details are old | Linux appends at the size it remembers, so `echo x >> log` wrote over what the Mac had just added. Cost: two or three more messages, only for files that changed |
| Ignore a listing's details once the guest has looked up something newer in that folder | Trust them for half a second | An old listing could bring back an old size, or a file that had been replaced |
| Details at most half a second old from a helper or a listing | Always ask macOS again | Asking again is what made listings slow |
| Reuse contents only on Apple's own file system (APFS) | On every disk | Others note changes too coarsely to tell two quick ones apart. Cost: shared folders on such disks are not faster to read again |
| One VM for each command | Reuse VMs | Nothing leaks from one command to the next. Cost: the pool |

## Checks on the finished build

| Check | Result |
|---|---|
| 68 commands over 17 images, compared with Docker: stdout, stderr, exit status | 68 the same |
| 10,000 commands, 8 at once | 0 wrong |
| 5 images asking for more VMs than macOS allows | 3,500 commands, 0 wrong, but slow (about 105 ms each) |
| Random file operations in a shared folder, compared with Linux's own file system | 40 of 40 runs the same, 3,000 operations each |
| Hostile guest sending its own file messages | Nothing outside the folder read or changed: aimed attacks, plus 16 random runs of 20,000 messages |
| Network: 200 MB each way, 400 connections, published ports, `pip`, `npm`, `apk`, `apt`, `git clone` | 14 of 14 |
| Terminals, signals, killed clients, bursts, idle shutdown | 20 of 20 |

After adding sizes, and on a rebuilt guest kernel, these ran again at 1 CPU and at 4 CPUs:

| Check | Result |
|---|---|
| Docker comparison | 68 of 68 the same at 1 CPU and 1 GB, and at 4 CPUs and 4 GB |
| Commands at 1, 4, and 8 CPUs, 8 at once | 16,000, no wrong answers. One had the "frozen" line of a first use in its stderr |
| Network, and terminals, signals, and lifecycle | 14 of 14 and 20 of 20 at both sizes |
| Random file operations | 24 of 24 runs the same at 4 CPUs, 12 of 12 at 1 CPU |
| Hostile guest | Nothing outside the folder read or changed at either size |
| `tools/sizes.py`: options, fresh memory, clocks across CPUs, devices from the wrong CPU, first use in several sizes at once | 10 of 10 |
| Signals sent while a shell starts a program | 5 of 1,000 lost. The build before lost 9 of 1,000 in the same run |

After adding `-d`, these ran on the new guest and VM program:

| Check | Result |
|---|---|
| `tools/servers.py`: start errors, names, logs, stopping, crashes, closed terminals, interrupted starts, idle cost | 21 of 21, and all but the interrupted starts (added later) also at 4 CPUs |
| Real servers: nginx, Redis, and Postgres answer, and end with status 0 on `stop` | 3 of 3. Data in a `-v` folder was there for the next server (Postgres and Redis) |
| Full disk while a server floods its log | The server lived on and stopped normally. Output that did not fit was lost |
| Clock correction, forced about 1,000 times a second in a test build | 1,560 commands, 0 wrong. The Mac itself was not put to sleep |
| Earlier suites: Docker comparison, lifecycle, sizes, file operations, hostile guest, 4,000 commands | 68 of 68, 20 of 20, 10 of 10, 12 of 12, 8 of 8, 0 wrong |
| Network | 13 of 14 while other suites ran, then the failed one passed 12 of 12 alone. See the limit on connections below |

After adding `exec`, everything ran again on the new guest and VM program:

| Check | Result |
|---|---|
| `tools/exec.py`: 31 commands compared with `docker exec`, paused readers, signals, terminals, killed clients, 1,800 commands at up to 150 at once, a server ending under its commands, nonsense on the socket | 16 of 16, at 1 CPU and at 4 CPUs |
| Clients interrupted at a random moment within 12 ms | About 71,000. No command left behind, no server harmed |
| Session processes killed while their command runs (test build) | 20 in each of 2 servers. Both still ended normally |
| Postgres: `psql` and `pg_dump` through `exec` | 50,000 rows in and out |
| Earlier suites: Docker comparison, servers, lifecycle, sizes, file operations, hostile guest, network, 4,000 commands | 68 of 68, 21 of 21, 20 of 20, 10 of 10, 12 of 12, 8 of 8, 14 of 14, 0 wrong |

After making big shared folders fast, everything ran again. `tools/folders.py` is new, and the hostile guest now also attacks a single shared file:

| Check | Result |
|---|---|
| 92,446 files and folders and 3,937 awkward ones: every detail and all contents, compared with the Mac | The same at 1 and 4 CPUs |
| Files changed on the Mac at random moments while the guest reads the whole tree, then opened | 1,516,724 changes, 0 missed, at 1 and 4 CPUs |
| The Mac and the guest taking turns: appending, renaming, replacing one of two names, rotating a log | 0 wrong at 1, 4, and 8 CPUs |
| Files changed or replaced in the middle of a listing, and files that 8 processes open at once | 0 wrong at 1, 4, and 8 CPUs |
| Random file operations | 24 of 24 runs the same at 1 CPU, 32 of 32 at 4 CPUs |
| Hostile guest | Nothing outside the folder read or changed: 16 of 16 random runs at 1 CPU, 8 of 8 at 4 CPUs |
| Servers, lifecycle, sizes, `exec`, 4,000 commands | 21 of 21, 23 of 23, 10 of 10, 16 of 16, 0 wrong |
| Docker comparison | 66 of 66 the same. Two more could not run, because the registry refused Docker the image |
| Network | 13 of 14. The 400 connections at once fail now and then, as they did in 0.2.0: each passed 33 of 40 alternating runs |

Faults in 0.2.0 that these checks and a review found, now fixed:

- **A hostile command could reach the whole folder around a single shared file**, as with `-v ~/.ssh/config:/x`, and change it unless the share was read-only.
- Appending in the guest (`echo x >> log`) within a second of the Mac appending to the same file overwrote what the Mac had added.
- After a change on the Mac, a program could read the old size or the old contents for up to a second.
- A file with two names, or a log that the Mac rotated, could open as the old file.
- Folders that had changed places, together with more than 2,000 others, ended the VM.

Differences from `docker exec` that stay: new files get the usual rights (umask 022, where `docker exec` under OrbStack used 000), and flick's own errors, such as an unknown user, end with status 125 instead of 1.

Lost signals are a race in Alpine's own shell, which also happens in Docker.

Speeds over the network relay to a server on the same Mac: about 450 MB/s in, 270 to 340 MB/s out. nginx answered about 6,300 requests/s through `-p`.

Bugs these checks found, now fixed: hard-linked files showed stale contents; Ctrl-C was lost when it arrived while a shell was starting a program; pools gave up when macOS ran out of VM slots, and so did the first use of a new size.

## Limits

- arm64 images only. Intel-only images are refused with a message.
- 1 to 12 whole CPUs on this Mac (32 at most on larger ones), and 256 MB to 32 GB of memory, rounded up to 64 MB. No fractions such as `--cpus 1.5`. The guest's kernel uses part of the memory.
- Memory a VM has used stays taken until its command ends. Nothing stops several large VMs from asking for more than the Mac has.
- No named volumes, `docker build`, or compose. Unknown options are refused.
- Servers: no `start` for a stopped one, and no restart policy. What a server writes inside its VM is gone when it ends, so keep a database's files in a `-v` folder.
- A server's log grows without a limit, as Docker's does by default. `flick rm` removes it.
- `exec` works only with servers started with `-d`, and not with ones started by an older flick. If somebody has paused the output of an `exec`, `stop` takes about 2.5 s, because it waits for that output to leave.
- `flick ps` lists only servers started with `-d`. `--name` needs `-d`.
- A program on the Mac holds at most 128 connections it has not accepted yet, and macOS resets the rest. When a VM opens hundreds at the same moment to a busy one, some fail. This was so before `-d` too.
- Network: outgoing TCP and DNS. No other UDP, no ping, no outgoing IPv6. A refused connection looks like a reset one. DNS uses the first server in `/etc/resolv.conf`, so per-domain VPN name rules may not apply.
- Networking is on by default, as in Docker, so a command can reach services on the Mac at `host.docker.internal`. `--network none` turns it off.
- `-p` opens on 127.0.0.1 unless another address is given. Docker opens on every address.
- macOS runs at most 128 VMs at once, across all programs. Every image and size in use keeps up to 4 waiting. When there is no room, a first use can wait about 30 s.
- The first use of an image downloads and prepares it. Alpine took 5.6 s. Tags are not refreshed until `flick pull`. Images fetched before `-d` was added need one `flick pull` before `stop` uses their own stop signal.
- Inside a shared folder, the command has the Mac user's rights, even as root.
- After a change on the Mac, a program that opens the file sees it at once. Details asked for without opening it, such as a size in `ls`, can be up to a second old.
- A file that the Mac replaces more than a thousand times a second can, rarely, answer an open with "stale file handle": 20 of 285,000 opens in a test with about 1,700 replacements a second. 0.2.0 did this too, and also gave half-old contents.
- If a Mac program changes a file through shared memory (`mmap`), the guest may not notice until macOS writes the change out. If both sides append to a file they keep open, they can overwrite each other.
- A folder that is moved out of the shared folder while a command works in it stays reachable for that command, as on Linux.
- `npm ci` of a large project needs more than the default 1 GB of memory, in this and earlier versions. Use `-m 4g`. Docker used up to 2.1 GB for the same install.
- Not tested: the first run after a reboot, other Mac models, and other macOS versions. A snapshot may need `dev-refreeze.sh` after a macOS update.
- Tested against a hostile guest, but not reviewed by a security specialist. Do not rely on it alone for truly hostile code.

## Rebuild

```
kernel/build.sh       # the guest kernel, in Docker. Downloads the source the first time
guest/build.sh        # the guest's startup program
./build.sh            # flick and flick-vm
./dev-refreeze.sh     # boot and save every stored image again
python3 tools/sizes.py && python3 tools/servers.py && python3 tools/exec.py && python3 tools/conform.py && python3 tools/lifecycle.py && python3 tools/network.py
```
