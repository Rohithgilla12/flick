/* PID 1 of every flick guest. Boots once, rehearses, freezes; each woken copy then serves one command. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#include <linux/random.h>
#include <net/if.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/eventfd.h>
#include <sys/ioctl.h>
#include <sys/klog.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <termios.h>
#include "exec.h"
#include "net.h"
#include <time.h>
#include <unistd.h>

/* Device registers. Each access stops the guest and is answered by the VM program (vm/main.blood). */
enum { R_FREEZE = 0x00, R_WAIT = 0x08, R_WALLNS = 0x10, R_EXIT = 0x18, R_OUT = 0x20, R_EVENT = 0x28, R_INACK = 0x30, R_SEED = 0x38, R_FUSE = 0x40, R_LOG = 0x48, R_QUEUE = 0x50, R_STARTED = 0x58 };
enum { EV_STDIN = 1, EV_SIGNAL = 2, EV_EOF = 4, EV_CLOCK = 8 };

/* Memory shared with the VM program. */
#define SHARE_PA 0x43000000
#define SHARE_SIZE 0x400000
enum { S_FUSELEN = 0x0, S_ROWS = 0x8, S_COLS = 0xc, S_SEED = 0x100, S_REQ = 0x1000, S_IN = 0x40000, S_OUT = 0x80000, S_FUSEREQ = 0x100000, S_FUSEREP = 0x180000, S_NETOUT = 0x200000, S_NETIN = 0x280000 };
#define OUT_MAX 0x80000
#define FUSE_REQ_MAX 0x80000
#define MAX_VOLUMES 8

static volatile uint8_t *dev;
static uint8_t *share;
static int irq = -1, rnd = -1, self = -1, fuse_fd[MAX_VOLUMES];
static struct net_link *net;
static char hostname[13] = "flick";
static char *image_spec; /* the image's defaults: tag byte, text, NUL, repeated; ends with an empty tag */

static void w64(int r, uint64_t v) { __sync_synchronize(); *(volatile uint64_t *)(dev + r) = v; __sync_synchronize(); }
static uint64_t r64(int r) { __sync_synchronize(); uint64_t v = *(volatile uint64_t *)(dev + r); __sync_synchronize(); return v; }

static void die(const char *what) {
  int n = snprintf(share ? (char *)share + S_OUT : hostname, share ? 256 : 1, "flick: guest: %s: %s\n", what, strerror(errno));
  if (dev) {
    w64(R_LOG, n);
    if (share && getenv("flick_debug") && (n = klogctl(3, (char *)share + S_OUT, 65536)) > 0) w64(R_LOG, n);
    w64(R_EXIT, 125);
  }
  for (;;) pause();
}
static void must(int r, const char *what) { if (r < 0) die(what); }
static void put_file(const char *path, const char *text) {
  int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (fd < 0) return;
  if (write(fd, text, strlen(text)) < 0) { }
  close(fd);
}

/* A woken copy shares its random state, clock, and name with every other copy until this runs. */
static void set_clock(void) {
  uint64_t ns = r64(R_WALLNS);
  struct timespec ts = { ns / 1000000000, ns % 1000000000 };
  must(clock_settime(CLOCK_REALTIME, &ts), "clock");
}
static void become_unique(void) {
  struct { int ent, size; uint8_t b[32]; } s = { 256, 32, { 0 } };
  r64(R_SEED);
  memcpy(s.b, share + S_SEED, 32);
  must(ioctl(rnd, RNDADDENTROPY, &s), "seed");
  must(ioctl(rnd, RNDRESEEDCRNG), "reseed");
  set_clock();
  uint8_t id[6]; char text[256];
  must(read(rnd, id, sizeof id), "random");
  snprintf(hostname, sizeof hostname, "%02x%02x%02x%02x%02x%02x", id[0], id[1], id[2], id[3], id[4], id[5]);
  must(sethostname(hostname, 12), "hostname");
  snprintf(text, sizeof text, "%s\n", hostname);
  put_file("/r/etc/hostname", text);
  snprintf(text, sizeof text, "127.0.0.1\tlocalhost\n::1\tlocalhost ip6-localhost ip6-loopback\n172.17.0.2\t%s\n192.168.65.254\thost.docker.internal\n", hostname);
  put_file("/r/etc/hosts", text);
}

/* Looks `name` up in the image's passwd or group file. Fields: name, _, id, gid, _, home. */
struct account { int found; unsigned uid, gid; char home[256]; };
static int parse_id(const char *s, unsigned *out) { char *e; if (!*s) return 0; unsigned long v = strtoul(s, &e, 10); if (*e) return 0; *out = v; return 1; }
static void find_account(const char *file, const char *name, struct account *a) {
  FILE *f = fopen(file, "re"); char line[1024]; unsigned id = 0, numeric = parse_id(name, &id);
  a->found = 0;
  if (!f) return;
  while (!a->found && fgets(line, sizeof line, f)) {
    char *p = line, *v[7] = { 0 }; line[strcspn(line, "\n")] = 0;
    for (int i = 0; i < 7 && p; i++) v[i] = strsep(&p, ":");
    unsigned uid, gid = 0;
    if (!v[2] || !parse_id(v[2], &uid)) continue;
    if (strcmp(v[0], name) && !(numeric && uid == id)) continue;
    if (v[3]) parse_id(v[3], &gid);
    *a = (struct account){ 1, uid, gid, "" };
    if (v[5]) snprintf(a->home, sizeof a->home, "%s", v[5]);
  }
  fclose(f);
}
static int member_groups(const char *name, gid_t *out, int max) {
  FILE *f = fopen("/etc/group", "re"); char line[4096]; int n = 0;
  if (!f) return 0;
  while (n < max && fgets(line, sizeof line, f)) {
    char *p = line, *v[4] = { 0 }; line[strcspn(line, "\n")] = 0;
    for (int i = 0; i < 4 && p; i++) v[i] = strsep(&p, ":");
    unsigned gid;
    if (!v[3] || !parse_id(v[2], &gid)) continue;
    for (char *m; (m = strsep(&v[3], ",")); ) if (!strcmp(m, name)) { out[n++] = gid; break; }
  }
  fclose(f);
  return n;
}

/* Only the first CPU may use the devices, so this program and the relay stay on it. Commands may use all of them. */
static void use_cpus(unsigned long which) { cpu_set_t set; memset(&set, 0, sizeof set); memcpy(&set, &which, sizeof which); must(sched_setaffinity(0, sizeof set, &set), "CPUs"); }

/* The command process. Everything up to `go` runs ahead of time; only the rest happens while the user waits. */
struct kid { pid_t pid; int pidfd, in, out, err, go, mounted; };

/* What the command process tells PID 1 before it becomes the command: how many folders it mounted, and whether it gave up. */
#define REFUSED (1ULL << 32)
static void tell_parent(int fd, uint64_t what) { if (write(fd, &what, 8) != 8) _exit(125); }
static int parent = -1;
int complain = 2, terminal;
char *server_request;
static void __attribute__((noreturn)) refuse(int code, const char *what, const char *why) { dprintf(complain, "flick: %s: %s\n", what, why); if (parent >= 0) tell_parent(parent, REFUSED); _exit(code); }

static void set_env(char **env, int *n, char *entry) {
  size_t k = strcspn(entry, "=");
  for (int i = 0; i < *n; i++) if (!strncmp(env[i], entry, k) && env[i][k] == '=') { env[i] = entry; return; }
  if (entry[k] && *n < 1022) env[(*n)++] = entry;
}

static void make_target(char *path, int is_dir) {
  for (char *p = path + 1; (p = strchr(p, '/')); p++) { *p = 0; mkdir(path, 0755); *p = '/'; }
  if (is_dir) mkdir(path, 0755); else close(open(path, O_CREAT | O_WRONLY | O_CLOEXEC, 0644));
}

/* Runs what `req` asks for on top of the image's defaults. A `flick exec` takes the server's environment, folder, and
   user from the server's `req`, and the rest from `exec_req`. */
void run_command(char *req, char *exec_req) {
  static char *argv[4096], *env[1024];
  char *user = "", *cwd = "/", *image_argv[256], *image_entry[256], *args[4096];
  int nenv = 0, n_ia = 0, n_ie = 0, na = 0, n = 0, volume = 0, tty = 0, no_entry = exec_req != 0;
  char home[300] = "HOME=/", host[32], *entry = "";
  env[nenv++] = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";
  snprintf(host, sizeof host, "HOSTNAME=%s", hostname); env[nenv++] = host;
  for (char *p = image_spec; *p; p += strlen(p) + 1) switch (*p) {
    case 'E': set_env(env, &nenv, p + 1); break;
    case 'W': cwd = p + 1; break;
    case 'U': user = p + 1; break;
    case 'N': if (n_ie < 255) image_entry[n_ie++] = p + 1; break;
    case 'A': if (n_ia < 255) image_argv[n_ia++] = p + 1; break;
  }
  /* A user's own env, folder, or terminal setting beats the image's. */
  char *asked[2] = { req, exec_req };
  for (int l = 0; l < 2; l++) for (char *p = asked[l]; p && *p; p += strlen(p) + 1) {
    if (exec_req && !l && !strchr("EWU", *p)) continue;
    switch (*p) {
    case 'E': set_env(env, &nenv, p + 1); break;
    case 'W': cwd = p + 1; break;
    case 'U': user = p + 1; break;
    case 'N': entry = p + 1; no_entry = 1; break;
    case 'A': if (na < 4000) args[na++] = p + 1; break;
    case 'T': tty = 1; break;
    case 'Z': syscall(SYS_execveat, self, "", (char *[]){ "noop", 0 }, (char *[]){ "FLICK_NOOP=1", 0 }, AT_EMPTY_PATH); _exit(126);
    case 'V': { /* V, then d or f (folder or file), r or w, then the path inside the guest */
      char opt[128], *target = p + 3; int is_dir = p[1] == 'd';
      if (volume == MAX_VOLUMES || *target != '/') refuse(125, target, "cannot mount here");
      make_target(target, is_dir);
      snprintf(opt, sizeof opt, "fd=%d,rootmode=%o,user_id=0,group_id=0,allow_other,default_permissions", fuse_fd[volume], is_dir ? S_IFDIR : S_IFREG);
      if (mount("flick", target, "fuse", MS_NODEV | MS_NOSUID | (p[2] == 'r' ? MS_RDONLY : 0), opt)) refuse(125, target, strerror(errno));
      volume++;
      tell_parent(parent, 1);
    }
    }
  }
  setsid();
  if (tty) {
    char slave[32]; snprintf(slave, sizeof slave, "/dev/pts/%d", terminal);
    int fd = open(slave, O_RDWR); if (fd < 0) refuse(125, "terminal", strerror(errno));
    ioctl(fd, TIOCSCTTY, 0); dup2(fd, 0); dup2(fd, 1); dup2(fd, 2); if (fd > 2) close(fd);
    set_env(env, &nenv, "TERM=xterm-256color");
  }
  if (no_entry) { if (*entry) argv[n++] = entry; } else for (int i = 0; i < n_ie; i++) argv[n++] = image_entry[i];
  if (na) for (int i = 0; i < na; i++) argv[n++] = args[i];
  else if (!no_entry) for (int i = 0; i < n_ia; i++) argv[n++] = image_argv[i];
  if (!n) refuse(125, "no command", "the image has no default, so name one");

  struct account who = { 0, 0, 0, "" };
  char name[256]; snprintf(name, sizeof name, "%s", user);
  char *group = strchr(name, ':'); if (group) *group++ = 0;
  find_account("/etc/passwd", *name ? name : "0", &who);
  if (!who.found && *name && !parse_id(name, &who.uid)) refuse(125, name, "no such user in the image");
  gid_t groups[64]; int ng = 0;
  if (group && *group) {
    struct account g; find_account("/etc/group", group, &g);
    if (g.found) who.gid = g.uid; else if (!parse_id(group, &who.gid)) refuse(125, group, "no such group in the image");
  } else if (who.found) ng = member_groups(*name ? name : "root", groups, 63);
  if (*who.home) snprintf(home, sizeof home, "HOME=%s", who.home);
  int has_home = 0; for (int i = 0; i < nenv; i++) has_home |= !strncmp(env[i], "HOME=", 5);
  if (!has_home) env[nenv++] = home;
  env[nenv] = 0; argv[n] = 0;

  if (chdir(cwd)) { if (exec_req) refuse(127, cwd, strerror(errno)); make_target(cwd, 1); if (chdir(cwd)) refuse(125, cwd, strerror(errno)); }
  if (who.uid || who.gid || ng) {
    groups[ng++] = who.gid;
    struct stat io; /* Not /dev/null, which others use too. */
    for (int i = 0; i < 3; i++) if (tty || (!fstat(i, &io) && S_ISFIFO(io.st_mode))) if (fchown(i, who.uid, -1)) { }
    if (setgroups(ng, groups) || setresgid(who.gid, who.gid, who.gid) || setresuid(who.uid, who.uid, who.uid)) refuse(125, user, strerror(errno));
  }
  use_cpus(~0UL);
  environ = env;
  execvpe(argv[0], argv, env);
  int e = errno;
  refuse(e == ENOENT ? 127 : 126, argv[0], e == ENOENT ? "command not found in the image" : strerror(e));
}

/* Starts a process for a `flick exec` that arrived. It ends without a signal, so it is never mistaken for the server.
   Should it die before its command, PID 1 inherits the command. From the first exec on, `orphans` tells of such. */
static int orphans = -1;
static void admit(int door, int server) {
  sigset_t child; sigemptyset(&child); sigaddset(&child, SIGCHLD);
  if (orphans < 0) { sigprocmask(SIG_BLOCK, &child, 0); orphans = signalfd(-1, &child, SFD_CLOEXEC | SFD_NONBLOCK); }
  char byte; union { struct cmsghdr h; char b[CMSG_SPACE(sizeof(int))]; } c;
  struct iovec v = { &byte, 1 }; struct msghdr m = { .msg_iov = &v, .msg_iovlen = 1, .msg_control = &c, .msg_controllen = sizeof c };
  while (recvmsg(door, &m, MSG_CMSG_CLOEXEC) == 1) {
    int sock = *(int *)CMSG_DATA(&c.h);
    struct { uint64_t flags, pidfd, child_tid, parent_tid, exit_signal, stack, stack_size, tls; } a = { 0 };
    if (!syscall(SYS_clone3, &a, sizeof a)) { sigprocmask(SIG_UNBLOCK, &child, 0); parent = -1; server_request = (char *)share + S_REQ; exec_session(sock, server); }
    close(sock);
    while (waitpid(-1, 0, __WCLONE | WNOHANG) > 0) ;
    m.msg_controllen = sizeof c;
  }
}

/* The server cannot end while a dead command of its namespace waits here. The server itself is left to `serve`. */
static void bury(pid_t server) {
  struct signalfd_siginfo news; siginfo_t who = { 0 };
  while (read(orphans, &news, sizeof news) > 0) ;
  while (!waitid(P_ALL, 0, &who, WEXITED | WNOHANG | WNOWAIT) && who.si_pid && who.si_pid != server) { waitpid(who.si_pid, 0, 0); who.si_pid = 0; }
}

static struct kid prepare(void) {
  struct kid k; int in[2], out[2], err[2], go[2], mounted = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
  must(pipe2(in, O_CLOEXEC) | pipe2(out, O_CLOEXEC) | pipe2(err, O_CLOEXEC) | pipe2(go, O_CLOEXEC), "pipe");
  struct { uint64_t flags, pidfd, child_tid, parent_tid, exit_signal, stack, stack_size, tls; } a = { CLONE_NEWPID | CLONE_NEWNS | CLONE_PIDFD, (uintptr_t)&k.pidfd, 0, 0, SIGCHLD, 0, 0, 0 };
  k.pid = syscall(SYS_clone3, &a, sizeof a);
  must(k.pid, "clone");
  if (!k.pid) {
    must(mount("", "/", 0, MS_REC | MS_PRIVATE, 0), "private");
    must(mount("proc", "/r/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, 0), "proc");
    must(chdir("/r"), "chdir"); must(mount(".", "/", 0, MS_MOVE, 0), "move"); must(chroot("."), "chroot"); must(chdir("/"), "chdir");
    dup2(in[0], 0); dup2(out[1], 1); dup2(err[1], 2);
    char c;
    if (read(go[0], &c, 1) != 1) _exit(0);
    parent = mounted;
    run_command((char *)share + S_REQ, 0);
  }
  close(in[0]); close(out[1]); close(err[1]); close(go[0]);
  k.in = in[1]; k.out = out[0]; k.err = err[0]; k.go = go[1]; k.mounted = mounted;
  fcntl(k.in, F_SETFL, O_NONBLOCK); fcntl(k.out, F_SETFL, O_NONBLOCK); fcntl(k.err, F_SETFL, O_NONBLOCK);
  return k;
}

/* Moves whatever is waiting on `fd` to the VM program. Answers 0 once the pipe is closed. */
static int forward(int fd, int as) {
  ssize_t n = read(fd, share + S_OUT, OUT_MAX);
  if (n > 0) { w64(R_OUT, (uint64_t)as << 32 | n); return 1; }
  return n < 0 && (errno == EAGAIN || errno == EINTR);
}

/* PID 1 of a namespace ignores signals it has no handler for. A user pressing Ctrl-C expects an exit. */
enum { UNHANDLED, HANDLED, BLOCKED };
static int handles(pid_t pid, int sig) {
  char path[64], line[256]; unsigned long long mask, handled = 0, blocked = 0;
  snprintf(path, sizeof path, "/proc/%d/status", pid);
  FILE *f = fopen(path, "re"); if (!f) return HANDLED;
  while (fgets(line, sizeof line, f)) {
    if (sscanf(line, "SigCgt: %llx", &mask) == 1 || sscanf(line, "SigIgn: %llx", &mask) == 1) handled |= mask;
    else if (sscanf(line, "SigBlk: %llx", &mask) == 1) blocked = mask;
  }
  fclose(f);
  return handled >> (sig - 1) & 1 ? HANDLED : blocked >> (sig - 1) & 1 ? BLOCKED : UNHANDLED;
}

/* The signal a typed key stands for, when the command itself is in the foreground and would ignore it only for being PID 1. */
static int typed_signal(int tty, pid_t pid, const uint8_t *typed, size_t n) {
  struct termios t; pid_t front;
  if (tcgetattr(tty, &t) || !(t.c_lflag & ISIG) || ioctl(tty, TIOCGPGRP, &front) || front != pid) return 0;
  int sig = memchr(typed, t.c_cc[VINTR], n) ? SIGINT : memchr(typed, t.c_cc[VQUIT], n) ? SIGQUIT : 0;
  return sig;
}

/* Runs one command to its end. `as` names the outputs: 1 and 2 are the user's, 0 discards during rehearsal. */
static int serve(struct kid k, int real) {
  int tty = -1, wants_stdin = 0, killed_by = 0, volumes = 0, unsure = 0, server = 0, refused = 0;
  size_t in_at = 0, in_len = 0;
  if (real) for (char *p = (char *)share + S_REQ; *p; p += strlen(p) + 1) {
    if (*p == 'T') { tty = open("/r/dev/pts/ptmx", O_RDWR | O_NOCTTY | O_CLOEXEC | O_NONBLOCK); must(tty, "ptmx"); int z = 0; ioctl(tty, TIOCSPTLCK, &z);
      struct winsize w = { *(uint32_t *)(share + S_ROWS), *(uint32_t *)(share + S_COLS), 0, 0 }; ioctl(tty, TIOCSWINSZ, &w); }
    if (*p == 'I') wants_stdin = 1;
    if (*p == 'D') server = 1;
    if (*p == 'X') must(net_route(0), "leaving the network");
  }
  if (!wants_stdin) { close(k.in); k.in = -1; }
  else if (tty >= 0) { close(k.in); k.in = dup(tty); }
  int out = tty >= 0 ? tty : k.out;
  must(write(k.go, "g", 1), "go");
  /* The other end of `go` closes when the command process becomes the command, or ends. */
  struct pollfd p[8] = { { k.pidfd, POLLIN, 0 }, { out, POLLIN, 0 }, { k.err, POLLIN, 0 }, { irq, POLLIN, 0 }, { k.mounted, POLLIN, 0 }, { server ? k.go : -1, 0, 0 }, { -1, POLLIN, 0 }, { -1, POLLIN, 0 } };
  enum { DONE, OUT, ERR, IRQ, MOUNTED, STARTED, DOOR, ORPHANS, FUSE };
  for (;;) {
    int blocked = in_at < in_len;
    struct pollfd q[9 + MAX_VOLUMES]; memcpy(q, p, sizeof p); q[FUSE + MAX_VOLUMES] = (struct pollfd){ blocked ? k.in : -1, POLLOUT, 0 };
    for (int i = 0; i < MAX_VOLUMES; i++) q[FUSE + i] = (struct pollfd){ i < volumes ? fuse_fd[i] : -1, POLLIN, 0 };
    if (poll(q, 9 + MAX_VOLUMES, unsure ? 2 : -1) < 0) { if (errno == EINTR) continue; die("poll"); }
    if (q[OUT].revents && !forward(out, real ? 1 : 0)) p[OUT].fd = -1;
    if (q[ERR].revents && !forward(k.err, real ? 2 : 0)) p[ERR].fd = -1;
    if (q[MOUNTED].revents | q[STARTED].revents) { uint64_t c; if (read(k.mounted, &c, 8) == 8) { volumes += (uint32_t)c; refused |= c >= REFUSED; } }
    if (q[STARTED].revents) { p[STARTED].fd = -1; if (!refused) { w64(R_STARTED, 1); p[DOOR].fd = net->door; } }
    if (q[DOOR].revents) { admit(net->door, k.pidfd); p[ORPHANS].fd = orphans; }
    if (q[ORPHANS].revents) bury(k.pid);
    for (int i = 0; i < volumes; i++) if (q[FUSE + i].revents & POLLIN) {
      /* The kernel pins the buffer, which it cannot do with memory mapped by physical address, hence the copy. */
      static char message[FUSE_REQ_MAX];
      ssize_t n = read(fuse_fd[i], message, sizeof message);
      if (n <= 0) continue;
      memcpy((char *)share + S_FUSEREQ, message, n);
      w64(R_FUSE, (uint64_t)i << 32 | n);
      uint64_t m = *(volatile uint64_t *)(share + S_FUSELEN);
      if (!m || m > sizeof message) continue;
      memcpy(message, (char *)share + S_FUSEREP, m);
      /* Notices for the kernel can come before the reply. A write fails when the kernel forgot the file, or when the caller was interrupted. */
      for (size_t at = 0, len; at < m; at += (len + 7) & ~7UL) { len = *(uint32_t *)(message + at); if (write(fuse_fd[i], message + at, len) < 0) { } }
    }
    if (q[IRQ].revents) {
      uint32_t c, on = 1; if (read(irq, &c, 4) != 4) die("irq");
      uint64_t e = r64(R_EVENT);
      if (e & EV_SIGNAL) {
        int sig = e >> 8 & 0xff;
        if (sig == SIGWINCH && tty >= 0) { struct winsize w = { *(uint32_t *)(share + S_ROWS), *(uint32_t *)(share + S_COLS), 0, 0 }; ioctl(tty, TIOCSWINSZ, &w); }
        else if (sig != SIGWINCH || server) { /* Ctrl-C reaches every process in a terminal's foreground, so it does here too. */ if (sig != SIGINT || kill(-k.pid, sig)) kill(k.pid, sig); if (sig != SIGKILL) unsure = sig; }
      }
      if (e & EV_CLOCK) set_clock();
      if (e & EV_STDIN) { in_at = 0; in_len = e >> 32; }
      if (e & EV_EOF && k.in >= 0 && tty < 0) { close(k.in); k.in = -1; }
      if (write(irq, &on, 4) != 4) die("irq on");
    }
    if (in_at < in_len) {
      ssize_t n = k.in < 0 ? (ssize_t)(in_len - in_at) : write(k.in, share + S_IN + in_at, in_len - in_at);
      int sig = tty >= 0 && n > 0 ? typed_signal(tty, k.pid, (uint8_t *)share + S_IN + in_at, n) : 0;
      if (sig) unsure = sig;
      if (n > 0) in_at += n; else if (n < 0 && errno != EAGAIN) in_at = in_len;
      if (in_at == in_len) w64(R_INACK, 1);
    }
    if (q[DONE].revents) break;
    /* Programs block signals for a moment while they start another one, and Linux drops what arrives then. So ask again. */
    if (unsure) {
      int state = handles(k.pid, unsure);
      if (state == UNHANDLED) { killed_by = unsure; kill(k.pid, SIGKILL); }
      if (state != BLOCKED) unsure = 0;
    }
  }
  int st; must(waitpid(k.pid, &st, 0), "wait");
  /* Commands added with `flick exec` ended with the server. Give their last words a moment to leave. */
  for (int i = 0, r = 0; server && i < 600 && (r = waitpid(-1, 0, __WCLONE | WNOHANG)) >= 0; ) if (!r) { usleep(500); i++; }
  for (int left = 1; left; ) { struct pollfd q[2] = { { p[OUT].fd, POLLIN, 0 }, { p[ERR].fd, POLLIN, 0 } };
    left = poll(q, 2, 0) > 0;
    if (q[0].revents && !forward(out, real ? 1 : 0)) p[OUT].fd = -1;
    if (q[1].revents && !forward(k.err, real ? 2 : 0)) p[ERR].fd = -1; }
  close(k.pidfd); close(k.out); close(k.err); close(k.go); close(k.mounted); if (k.in >= 0) close(k.in); if (tty >= 0) close(tty);
  return killed_by ? 128 + killed_by : WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st);
}

static void rehearse(struct kid k, const char *req, size_t n) { memcpy(share + S_REQ, req, n); serve(k, 0); }

/* The first touch of a page costs a trip to the Mac's kernel. Do it here, before the user is waiting: once for each
   page that holds programs and libraries, and once for enough free memory to start a typical program. */
#define IMAGE_PA 0x900000000
#define HOST_PAGE 16384
#define SPARE (32UL << 20)
static void touch_ahead(int mem, size_t hot) {
  volatile uint8_t *image = mmap(0, hot, PROT_READ, MAP_SHARED, mem, IMAGE_PA);
  if (hot && image != MAP_FAILED) { for (size_t at = 0; at < hot; at += HOST_PAGE) (void)image[at]; munmap((void *)image, hot); }
  void *spare = mmap(0, SPARE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_POPULATE, -1, 0);
  if (spare != MAP_FAILED) munmap(spare, SPARE);
}

static void node(const char *path, int major, int minor) { mknod(path, S_IFCHR | 0666, makedev(major, minor)); chmod(path, 0666); }

int main(int argc, char **argv) {
  if (getenv("FLICK_NOOP")) { if (write(1, "ready\n", 6)) { } _exit(0); }
  must(mount("devtmpfs", "/dev", "devtmpfs", 0, 0), "devtmpfs");
  must(mount("proc", "/proc", "proc", 0, 0), "proc");
  while (open("/dev/null", O_RDWR) < 2) ;
  irq = open("/dev/uio0", O_RDWR | O_CLOEXEC);
  int mem = open("/dev/mem", O_RDWR | O_CLOEXEC);
  if (irq < 0 || mem < 0) for (;;) pause();
  use_cpus(1);
  dev = mmap(0, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, irq, 0);
  share = mmap(0, SHARE_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, mem, SHARE_PA);
  if (share == MAP_FAILED) { share = 0; die("share"); }
  rnd = open("/dev/urandom", O_RDWR | O_CLOEXEC); must(rnd, "urandom");
  self = open("/proc/self/exe", O_RDONLY | O_CLOEXEC); must(self, "self");

  size_t n = 0; char *s = (char *)share + S_REQ;
  while (s[n]) n += strlen(s + n) + 1;
  image_spec = calloc(1, n + 1); memcpy(image_spec, s, n);
  size_t hot = 0;
  for (char *p = image_spec; *p; p += strlen(p) + 1) if (*p == 'H') hot = strtoul(p + 1, 0, 10);

  /* The kernel finds the image in the background, so it may not be there yet. */
  int found = -1;
  for (int i = 0; i < 2000 && (found = mount("/dev/pmem0", "/lower", "erofs", MS_RDONLY, "dax=always")); i++) usleep(1000);
  must(found, "image");
  must(mount("rw", "/rw", "tmpfs", 0, "mode=755,size=90%"), "tmpfs");
  must(mkdir("/rw/u", 0755) | mkdir("/rw/w", 0755), "mkdir");
  must(mount("overlay", "/r", "overlay", 0, "lowerdir=/lower,upperdir=/rw/u,workdir=/rw/w"), "overlay");
  const char *dirs[] = { "/r/proc", "/r/sys", "/r/dev", "/r/etc", "/r/tmp" };
  for (int i = 0; i < 5; i++) mkdir(dirs[i], i == 4 ? 01777 : 0755);
  if (access("/lower/tmp", F_OK)) chmod("/r/tmp", 01777);
  must(mount("sysfs", "/r/sys", "sysfs", MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC, 0), "sysfs");
  must(mount("cgroup", "/r/sys/fs/cgroup", "cgroup2", MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC, 0), "cgroup");
  must(mount("dev", "/r/dev", "tmpfs", MS_NOSUID, "mode=755,size=64k"), "dev");
  must(mkdir("/r/dev/pts", 0755) | mkdir("/r/dev/shm", 01777) | mkdir("/r/dev/mqueue", 01777), "mkdir");
  must(mount("devpts", "/r/dev/pts", "devpts", MS_NOSUID | MS_NOEXEC, "newinstance,ptmxmode=0666,mode=620,gid=5"), "devpts");
  must(mount("shm", "/r/dev/shm", "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, "mode=1777"), "shm");
  must(mount("mqueue", "/r/dev/mqueue", "mqueue", MS_NOSUID | MS_NODEV | MS_NOEXEC, 0), "mqueue");
  umask(0);
  node("/r/dev/null", 1, 3); node("/r/dev/zero", 1, 5); node("/r/dev/full", 1, 7); node("/r/dev/random", 1, 8); node("/r/dev/urandom", 1, 9); node("/r/dev/tty", 5, 0);
  umask(022);
  must(symlink("pts/ptmx", "/r/dev/ptmx") | symlink("/proc/self/fd", "/r/dev/fd") | symlink("/proc/self/fd/0", "/r/dev/stdin") | symlink("/proc/self/fd/1", "/r/dev/stdout") | symlink("/proc/self/fd/2", "/r/dev/stderr"), "links");

  int sock = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0); struct ifreq ifr = { .ifr_name = "lo" };
  ifr.ifr_flags = IFF_UP | IFF_RUNNING; if (ioctl(sock, SIOCSIFFLAGS, &ifr)) { } close(sock);
  struct rlimit files = { 20480, 1048576 }; setrlimit(RLIMIT_NOFILE, &files);
  struct rlimit core = { 0, RLIM_INFINITY }; setrlimit(RLIMIT_CORE, &core);
  put_file("/proc/sys/net/ipv4/ip_unprivileged_port_start", "0");
  put_file("/proc/sys/net/ipv4/ping_group_range", "0 2147483647");
  for (int i = 0; i < MAX_VOLUMES; i++) must(fuse_fd[i] = open("/dev/fuse", O_RDWR | O_CLOEXEC | O_NONBLOCK), "fuse");

  unlink("/r/etc/resolv.conf"); put_file("/r/etc/resolv.conf", "nameserver 172.17.0.1\n");
  const char *failed = net_start(share + S_NETOUT, share + S_NETIN, &net); if (failed) die(failed);

  static const char noop[] = "Z\0", shell[] = "N/bin/sh\0A-c\0A:\0";
  int has_shell = !faccessat(AT_FDCWD, "/r/bin/sh", X_OK, 0);
  /* Rehearse the whole path so that nothing after the freeze runs for the first time. */
  struct kid k = prepare();
  for (int i = 0; i < 6; i++) {
    become_unique();
    if (has_shell && i % 2) rehearse(k, shell, sizeof shell); else rehearse(k, noop, sizeof noop);
    k = prepare();
  }
  w64(R_FREEZE, 1);
  /* From here on this is one of many copies. Rehearse again so its memory is already private when the user arrives. */
  become_unique();
  /* All of this only makes the wait shorter for someone who has not arrived yet. If someone has, skip the rest. */
  if (!r64(R_QUEUE)) touch_ahead(mem, hot);
  for (int i = 0; i < 3 && !r64(R_QUEUE); i++) { if (has_shell && i) rehearse(k, shell, sizeof shell); else rehearse(k, noop, sizeof noop); k = prepare(); }
  r64(R_WAIT);
  set_clock();
  int code = serve(k, 1);
  net_drain(net);
  w64(R_EXIT, code);
  for (;;) pause();
}
