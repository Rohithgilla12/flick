/* `flick exec`: one more command inside a running server. PID 1 starts one process like this for each. It joins the
 * server's namespaces, starts the command, and moves bytes between it and the client on the Mac (client/exec.blood).
 *
 * The server's first process can only end once every command in its namespace has been reaped. So as long as the
 * command lives, nothing here may wait for the client. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>
#include "exec.h"

/* Both directions carry frames: kind, number, and for the first four kinds that many bytes. */
enum { F_REQUEST = 1, F_INPUT, F_OUT, F_ERR, F_END, F_SIGNAL, F_SIZE, F_TAKEN, F_EXIT };
struct frame { uint32_t kind, n; };
#define REQUEST_MAX 0x3f000
#define INPUT_MAX 0x20000
#define OUTPUT_MAX 0x20000

static uint8_t from_client[sizeof(struct frame) + REQUEST_MAX + 1], typed[INPUT_MAX], to_client[OUTPUT_MAX + 256];
static size_t have, used, typed_at, typed_len, out_at, out_len;
static int client = -1, nonsense;

/* The next whole frame, if one is there. Its bytes stay valid until the next call. */
static struct frame *next_frame(void) {
  if (used) { memmove(from_client, from_client + used, have - used); have -= used; used = 0; }
  struct frame *f = (void *)from_client;
  if (have < sizeof *f) return 0;
  size_t n = f->kind <= F_ERR ? f->n : 0;
  if (n > REQUEST_MAX) { nonsense = 1; return 0; }
  if (have < sizeof *f + n) return 0;
  used = sizeof *f + n;
  return f;
}
/* Answers 0 once the client has gone, or sends what no client would. */
static int hear(void) {
  if (nonsense) return 0;
  ssize_t n = read(client, from_client + have, sizeof from_client - 1 - have);
  if (n > 0) have += n;
  return n > 0 || (n < 0 && (errno == EAGAIN || errno == EINTR));
}

static void say(uint32_t kind, uint32_t n) {
  if (!out_len) out_at = 0;
  struct frame f = { kind, n }; memcpy(to_client + out_at + out_len, &f, sizeof f); out_len += sizeof f;
}
static int flush(void) {
  while (out_len) {
    ssize_t n = send(client, to_client + out_at, out_len, MSG_NOSIGNAL);
    if (n < 0) return errno == EAGAIN || errno == EINTR;
    out_at += n; out_len -= n;
  }
  return 1;
}
/* Takes what waits in a pipe. Only called with nothing left to send. Answers 0 once the pipe is closed. */
static int collect(int fd, uint32_t kind) {
  ssize_t n = read(fd, to_client + sizeof(struct frame), OUTPUT_MAX);
  if (n > 0) { say(kind, n); out_len += n; return 1; }
  return n < 0 && (errno == EAGAIN || errno == EINTR);
}

static void set_oom(const char *score) { int fd = open("/proc/self/oom_score_adj", O_WRONLY | O_CLOEXEC); if (fd >= 0) { if (write(fd, score, strlen(score)) < 0) { } close(fd); } }

/* The last frame must arrive even if the client was sending just now: closing with unread input would discard it. */
static void __attribute__((noreturn)) leave(int status) {
  say(F_EXIT, status);
  fcntl(client, F_SETFL, 0);
  if (flush()) { shutdown(client, SHUT_WR); while (read(client, from_client, sizeof from_client) > 0) ; }
  _exit(0);
}

void exec_session(int sock, int server) {
  client = sock;
  set_oom("-1000"); /* Killed for memory, it would leave the command to nobody. */
  struct frame *f;
  while (!(f = next_frame())) { struct pollfd p = { client, POLLIN, 0 }; poll(&p, 1, -1); if (!hear()) _exit(0); }
  if (f->kind != F_REQUEST) _exit(125);
  static char request[REQUEST_MAX + 1]; struct winsize size = { 0 }; memcpy(request, f + 1, f->n);
  int tty = -1, wants_input = 0, detached = 0;
  for (char *p = request; *p; p += strlen(p) + 1) { if (*p == 'T') tty = 0; if (*p == 'I') wants_input = 1; if (*p == 'D') detached = 1; }
  if (detached) { tty = -1; wants_input = 0; for (char *p = request; *p; p += strlen(p) + 1) if (*p == 'T') *p = '-'; }

  int in[2], out[2], err[2];
  if (!tty) { /* The program may ask for the size at once, so it comes right after the request. */
    while (!(f = next_frame())) { struct pollfd p = { client, POLLIN, 0 }; poll(&p, 1, -1); if (!hear()) _exit(0); }
    size.ws_row = f->n & 0xffff; size.ws_col = f->n >> 16;
  }
  if (pipe2(in, O_CLOEXEC) | pipe2(out, O_CLOEXEC) | pipe2(err, O_CLOEXEC)) leave(125);
  if (!tty) {
    tty = open("/r/dev/pts/ptmx", O_RDWR | O_NOCTTY | O_CLOEXEC | O_NONBLOCK);
    int unlock = 0; if (tty < 0 || ioctl(tty, TIOCSPTLCK, &unlock) || ioctl(tty, TIOCGPTN, &terminal) || ioctl(tty, TIOCSWINSZ, &size)) leave(125);
  }
  int nothing = open("/dev/null", O_RDWR | O_CLOEXEC);
  if (setns(server, CLONE_NEWPID | CLONE_NEWNS)) leave(137); /* The server has just ended. */
  pid_t pid = fork();
  if (pid < 0) leave(125);
  if (!pid) {
    set_oom("0");
    if (detached) { complain = err[1]; dup2(nothing, 0); dup2(nothing, 1); dup2(nothing, 2); } else { dup2(in[0], 0); dup2(out[1], 1); dup2(err[1], 2); }
    run_command(server_request, request);
  }
  close(in[0]); close(out[1]); close(err[1]); close(nothing);
  signal(SIGPIPE, SIG_IGN); /* The command may close its input early. */
  int pidfd = syscall(SYS_pidfd_open, pid, 0), input = tty >= 0 ? tty : in[1], output = tty >= 0 ? tty : out[0], errors = err[0], ending = 0, answered = 0, complained = 0;
  if (tty < 0 && !wants_input) { close(input); input = -1; }
  fcntl(in[1], F_SETFL, O_NONBLOCK); fcntl(out[0], F_SETFL, O_NONBLOCK); fcntl(err[0], F_SETFL, O_NONBLOCK);

  for (;;) {
    /* First what has already been read: input may have come together with the request. */
    while (client >= 0 && (f = next_frame())) {
      if (f->kind == F_INPUT && f->n <= INPUT_MAX && !typed_len) { memcpy(typed, f + 1, f->n); typed_at = 0; typed_len = f->n; }
      else if (f->kind == F_END) ending = 1;
      else if (f->kind == F_SIGNAL && !answered) { if (f->n != SIGINT || kill(-pid, SIGINT)) kill(pid, f->n); }
      else if (f->kind == F_SIZE && tty >= 0) { struct winsize w = { f->n & 0xffff, f->n >> 16, 0, 0 }; ioctl(tty, TIOCSWINSZ, &w); }
    }
    if (typed_len) {
      ssize_t n = input < 0 ? (ssize_t)typed_len : write(input, typed + typed_at, typed_len);
      if (n > 0) { typed_at += n; typed_len -= n; } else if (n < 0 && errno != EAGAIN && errno != EINTR) typed_len = 0;
      if (!typed_len) say(F_TAKEN, 0);
    }
    if (ending && !typed_len && tty < 0 && input >= 0) { close(input); input = -1; }
    if (client >= 0) flush();
    enum { CLIENT, DONE, OUT, ERR, IN };
    int idle = !out_len;
    struct pollfd p[5] = { { client, POLLIN | (idle ? 0 : POLLOUT), 0 }, { pidfd, POLLIN, 0 }, { idle ? output : -1, POLLIN, 0 }, { idle ? errors : -1, POLLIN, 0 }, { typed_len ? input : -1, POLLOUT, 0 } };
    if (poll(p, 5, nonsense ? 0 : -1) < 0) continue;
    if (nonsense || (p[CLIENT].revents & ~POLLOUT && !hear())) {
      nonsense = 0;
      if (answered) { close(client); client = -1; continue; }
      /* Nobody wants the answer any more. */
      if (tty >= 0) close(tty);
      kill(-pid, SIGKILL); kill(pid, SIGKILL); waitpid(pid, 0, 0); _exit(0);
    }
    if (p[DONE].revents) break;
    if (!out_len && p[OUT].revents && !collect(output, F_OUT)) output = -1;
    if (!out_len && p[ERR].revents) {
      if (!collect(errors, F_ERR)) {
        errors = -1;
        /* Closed without a complaint: the command runs, and the client need not wait for its end. */
        if (detached && !complained) { answered = 1; say(F_EXIT, 0); }
      } else if (out_len) complained = 1;
    }
  }
  int st; waitpid(pid, &st, 0);
  if (answered) { if (client >= 0) flush(); _exit(0); }
  fcntl(client, F_SETFL, 0);
  /* What it wrote before it ended fits in this many pieces. Something it left behind may go on writing for ever. */
  for (int i = 0; i < 64; i++) {
    if (!flush()) _exit(0);
    if (output >= 0 && collect(output, F_OUT) && out_len) continue;
    if (errors >= 0 && collect(errors, F_ERR) && out_len) { complained = 1; continue; }
    break;
  }
  leave(detached && !complained ? 0 : WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st));
}
