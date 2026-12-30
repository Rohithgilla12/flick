/* The guest's side of the network. Every address counts as local, and a kernel filter hands each new
 * outgoing TCP connection to this process, whatever its port. It passes the bytes to the VM program,
 * which makes the real connection with an ordinary macOS socket. DNS questions travel the same way,
 * one datagram at a time. Published ports run in the other direction. No other traffic leaves. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/bpf.h>
#include <linux/rtnetlink.h>
#include <net/if.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>
#include "net.h"

/* Registers. These match vm/net.blood. */
enum { N_OPEN = 0x00, N_SEND = 0x08, N_SENT = 0x10, N_SHUT = 0x18, N_CLOSE = 0x20, N_MORE = 0x28, N_DNS = 0x30, N_EVENT = 0x38, N_WHEN_WRITABLE = 0x40 };
enum { E_DATA = 1, E_EOF, E_WRITABLE, E_RESET, E_ACCEPT, E_DNS };
#define SELF_IP 0xac110002u /* 172.17.0.2 */
#define GATE_IP 0xac110001u
#define HALF 1024 /* The guest numbers its own streams from 0, the VM program numbers accepted ones from HALF. */
#define CHUNK 0x40000
enum { AT_LISTENER = 2 * HALF, AT_DNS, AT_IRQ, AT_DRAIN };

struct stream { int fd; uint32_t events; uint8_t *in, *out; size_t in_at, in_len, out_at, out_len; char connecting, guest_done, host_done; };
static struct stream streams[2 * HALF];
static struct { struct sockaddr_in who; uint16_t id; } asked[256];
static volatile uint8_t *regs;
static uint8_t *to_host, *from_host;
static int ep, door;

static void put(int r, uint64_t v) { __sync_synchronize(); *(volatile uint64_t *)(regs + r) = v; __sync_synchronize(); }
static uint64_t get(int r) { __sync_synchronize(); uint64_t v = *(volatile uint64_t *)(regs + r); __sync_synchronize(); return v; }
static struct sockaddr_in at_ip(uint32_t ip, int port) { return (struct sockaddr_in){ .sin_family = AF_INET, .sin_port = htons(port), .sin_addr.s_addr = htonl(ip) }; }
static void watch(int fd, uint32_t key, uint32_t events, int op) { struct epoll_event e = { .events = events, .data.u32 = key }; epoll_ctl(ep, op, fd, &e); }

static void arrange(int id) {
  struct stream *s = &streams[id];
  uint32_t want = (s->out_len || s->guest_done || s->connecting ? 0 : EPOLLIN) | (s->in_len || s->connecting ? EPOLLOUT : 0);
  if (want != s->events) { watch(s->fd, id, want, EPOLL_CTL_MOD); s->events = want; }
}
static void end(int id, int reset) {
  struct stream *s = &streams[id];
  if (s->fd < 0) return;
  if (reset) { struct linger now = { 1, 0 }; setsockopt(s->fd, SOL_SOCKET, SO_LINGER, &now, sizeof now); }
  close(s->fd); free(s->in); free(s->out);
  *s = (struct stream){ .fd = -1 };
  put(N_CLOSE, (uint64_t)reset << 16 | id);
}
static void begin(int id, int fd, int connecting) {
  int on = 1; setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
  streams[id] = (struct stream){ .fd = fd, .connecting = connecting, .events = connecting ? EPOLLOUT : EPOLLIN };
  watch(fd, id, streams[id].events, EPOLL_CTL_ADD);
}
static void settle(int id) {
  struct stream *s = &streams[id];
  if (s->guest_done && s->host_done && !s->in_len && !s->out_len) end(id, 0); else arrange(id);
}

/* Offers bytes to the Mac's socket. What it cannot take yet is kept, and the guest's program waits meanwhile. */
static void send_out(int id, const uint8_t *data, size_t n) {
  struct stream *s = &streams[id];
  if (data != to_host) memcpy(to_host, data, n);
  put(N_SEND, (uint64_t)n << 16 | id);
  size_t took = get(N_SENT);
  if (took < n) {
    if (s->out) s->out_at += took; else { s->out = malloc(n - took); if (!s->out) { end(id, 1); return; } memcpy(s->out, to_host + took, n - took); s->out_at = 0; }
    s->out_len = n - took;
    put(N_WHEN_WRITABLE, id);
    return;
  }
  free(s->out); s->out = 0; s->out_len = 0;
  if (s->guest_done) put(N_SHUT, id);
}

/* Passes what arrived to the guest's program. The Mac's socket is not read again until all of it is taken. */
static void take_in(int id) {
  struct stream *s = &streams[id];
  while (s->in_len) {
    ssize_t n = send(s->fd, s->in + s->in_at, s->in_len, MSG_NOSIGNAL);
    if (n < 0) { if (errno != EAGAIN) end(id, 1); return; }
    s->in_at += n; s->in_len -= n;
  }
  free(s->in); s->in = 0;
  if (s->host_done) shutdown(s->fd, SHUT_WR); else put(N_MORE, id);
}

static void on_stream(int id, uint32_t events) {
  struct stream *s = &streams[id];
  if (s->fd < 0) return;
  if (s->connecting) {
    int e = 0; socklen_t n = sizeof e; getsockopt(s->fd, SOL_SOCKET, SO_ERROR, &e, &n);
    if (e) { end(id, 1); return; }
    s->connecting = 0; put(N_MORE, id); arrange(id); return;
  }
  if (events & EPOLLERR) { end(id, 1); return; }
  if (events & EPOLLHUP && s->guest_done && !s->out_len) { end(id, 0); return; }
  if (events & EPOLLOUT && s->in_len) take_in(id);
  if (s->fd >= 0 && events & (EPOLLIN | EPOLLHUP) && !s->out_len && !s->guest_done) {
    ssize_t n = read(s->fd, to_host, CHUNK);
    if (n > 0) send_out(id, to_host, n);
    else if (n == 0) { s->guest_done = 1; put(N_SHUT, id); }
    else if (errno != EAGAIN) { end(id, 1); return; }
  }
  if (s->fd >= 0) settle(id);
}

static void on_new(int listener) {
  for (;;) {
    int fd = accept4(listener, 0, 0, SOCK_NONBLOCK | SOCK_CLOEXEC); if (fd < 0) return;
    struct sockaddr_in to; socklen_t n = sizeof to; getsockname(fd, (void *)&to, &n);
    int id = 0; while (id < HALF && streams[id].fd >= 0) id++;
    if (id == HALF) { close(fd); continue; }
    put(N_OPEN, (uint64_t)ntohl(to.sin_addr.s_addr) << 32 | (uint64_t)ntohs(to.sin_port) << 16 | id);
    begin(id, fd, 0);
  }
}

/* A `flick exec` arrived. PID 1 gets one end of a new pair of sockets, and the other end becomes a stream like any other. */
static int open_door(void) {
  int ends[2], room = 1 << 20; char byte = 0;
  if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, ends)) return -1;
  for (int i = 0; i < 2; i++) setsockopt(ends[i], SOL_SOCKET, SO_SNDBUFFORCE, &room, sizeof room);
  union { struct cmsghdr h; char b[CMSG_SPACE(sizeof(int))]; } c = { .h = { .cmsg_len = CMSG_LEN(sizeof(int)), .cmsg_level = SOL_SOCKET, .cmsg_type = SCM_RIGHTS } };
  memcpy(CMSG_DATA(&c.h), &ends[1], sizeof(int));
  struct iovec v = { &byte, 1 }; struct msghdr m = { .msg_iov = &v, .msg_iovlen = 1, .msg_control = &c, .msg_controllen = sizeof c };
  int sent = sendmsg(door, &m, MSG_NOSIGNAL) == 1;
  close(ends[1]); if (!sent) close(ends[0]);
  return sent ? ends[0] : -1;
}

static void on_events(int dns) {
  for (uint64_t e; (e = get(N_EVENT)); ) {
    int kind = e & 0xff, id = e >> 8 & 0xffff; size_t n = e >> 32;
    struct stream *s = id < 2 * HALF ? &streams[id] : 0;
    if (kind == E_DNS) {
      int slot = from_host[1];
      if (n < 12 || !asked[slot].who.sin_port) continue;
      memcpy(from_host, &asked[slot].id, 2);
      sendto(dns, from_host, n, 0, (void *)&asked[slot].who, sizeof asked[slot].who); asked[slot].who.sin_port = 0;
    } else if (kind == E_ACCEPT && !n) {
      int fd = open_door(); if (fd < 0) { put(N_CLOSE, 1 << 16 | id); continue; }
      begin(id, fd, 0); put(N_MORE, id);
    } else if (kind == E_ACCEPT) {
      int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0); struct sockaddr_in from = at_ip(GATE_IP, 0), to = at_ip(SELF_IP, n);
      if (fd < 0 || bind(fd, (void *)&from, sizeof from) || (connect(fd, (void *)&to, sizeof to) && errno != EINPROGRESS)) { if (fd >= 0) close(fd); put(N_CLOSE, 1 << 16 | id); continue; }
      begin(id, fd, 1);
    } else if (!s || s->fd < 0) continue;
    else if (kind == E_DATA) {
      s->in = malloc(n); if (!s->in) { end(id, 1); continue; }
      memcpy(s->in, from_host, n); s->in_at = 0; s->in_len = n; take_in(id); if (s->fd >= 0) settle(id);
    } else if (kind == E_EOF) { s->host_done = 1; if (!s->in_len) shutdown(s->fd, SHUT_WR); settle(id); }
    else if (kind == E_WRITABLE) { if (s->out_len) send_out(id, s->out + s->out_at, s->out_len); if (s->fd >= 0) settle(id); }
    else if (kind == E_RESET) end(id, 1);
  }
}

static void on_question(int dns) {
  static int next; struct sockaddr_in who; socklen_t w = sizeof who; ssize_t n;
  while ((n = recvfrom(dns, to_host, 4096, 0, (void *)&who, &w)) >= 12) {
    int slot = next++ & 255; asked[slot].who = who; memcpy(&asked[slot].id, to_host, 2);
    to_host[0] = 0x5a; to_host[1] = slot;
    put(N_DNS, n);
  }
}

static int busy(void) { for (int i = 0; i < 2 * HALF; i++) if (streams[i].fd >= 0 && (streams[i].out_len || (!streams[i].guest_done && !streams[i].connecting))) { struct pollfd p = { streams[i].fd, POLLIN, 0 }; if (streams[i].out_len || (poll(&p, 1, 0) > 0 && !(p.revents & POLLERR))) return 1; } return 0; }

static void relay(int irq, int listener, int dns, struct net_link *link) {
  ep = epoll_create1(EPOLL_CLOEXEC);
  for (int i = 0; i < 2 * HALF; i++) streams[i].fd = -1;
  watch(listener, AT_LISTENER, EPOLLIN, EPOLL_CTL_ADD); watch(dns, AT_DNS, EPOLLIN, EPOLL_CTL_ADD); watch(irq, AT_IRQ, EPOLLIN, EPOLL_CTL_ADD); watch(link->drain, AT_DRAIN, EPOLLIN, EPOLL_CTL_ADD);
  int draining = 0;
  for (;;) {
    struct epoll_event e[64]; int n = epoll_wait(ep, e, 64, draining ? 20 : -1);
    /* Streams first. The rest may give the number of an ended stream to a new one, which must not get old events. */
    for (int i = 0; i < n; i++) if (e[i].data.u32 < 2 * HALF) on_stream(e[i].data.u32, e[i].events);
    for (int i = 0; i < n; i++) {
      uint32_t key = e[i].data.u32;
      if (key == AT_DRAIN) { uint64_t c; if (read(link->drain, &c, 8)) { } draining = 1; }
      else if (key == AT_DNS) on_question(dns);
      else if (key == AT_LISTENER) { link->used = 1; on_new(listener); }
      else if (key == AT_IRQ) { link->used = 1; uint32_t c, on = 1; if (read(irq, &c, 4) != 4) _exit(1); on_events(dns); if (write(irq, &on, 4) != 4) _exit(1); }
    }
    if (draining && !busy()) { uint64_t one = 1; if (write(link->drained, &one, 8)) { } draining = 0; }
  }
}

/* Before the command's end reaches the user, everything it sent must have left. */
void net_drain(struct net_link *link) {
  if (!link->used) return;
  uint64_t one = 1; struct pollfd p = { link->drained, POLLIN, 0 };
  if (write(link->drain, &one, 8) == 8) poll(&p, 1, 2000);
}

static int bpf(int cmd, union bpf_attr *a) { return syscall(SYS_bpf, cmd, a, sizeof *a); }
#define I(c, d, s, o, i) ((struct bpf_insn){ .code = c, .dst_reg = d, .src_reg = s, .off = o, .imm = i })

/* Gives `listener` every new TCP connection to an address that is not the guest's own. */
static int claim_connections(int listener) {
  union bpf_attr m = { .map_type = BPF_MAP_TYPE_SOCKMAP, .key_size = 4, .value_size = 4, .max_entries = 1 };
  int map = bpf(BPF_MAP_CREATE, &m); if (map < 0) return -1;
  uint32_t zero = 0; union bpf_attr u = { .map_fd = map, .key = (uintptr_t)&zero, .value = (uintptr_t)&listener };
  if (bpf(BPF_MAP_UPDATE_ELEM, &u)) return -1;
  enum { LOAD = BPF_LDX | BPF_MEM | BPF_W, MOV = BPF_ALU64 | BPF_MOV | BPF_X, SET = BPF_ALU64 | BPF_MOV | BPF_K, NE = BPF_JMP32 | BPF_JNE | BPF_K, EQ = BPF_JMP32 | BPF_JEQ | BPF_K, CALL = BPF_JMP | BPF_CALL };
  struct bpf_insn p[] = {
    I(MOV, 6, 1, 0, 0),
    I(LOAD, 2, 6, offsetof(struct bpf_sk_lookup, family), 0), I(NE, 2, 0, 19, AF_INET),
    I(LOAD, 2, 6, offsetof(struct bpf_sk_lookup, protocol), 0), I(NE, 2, 0, 17, IPPROTO_TCP),
    I(LOAD, 2, 6, offsetof(struct bpf_sk_lookup, local_ip4), 0), I(EQ, 2, 0, 15, (int)htonl(SELF_IP)),
    I(BPF_ALU64 | BPF_AND | BPF_K, 2, 0, 0, 0xff), I(EQ, 2, 0, 13, 127),
    I(BPF_ST | BPF_MEM | BPF_W, 10, 0, -4, 0), I(MOV, 2, 10, 0, 0), I(BPF_ALU64 | BPF_ADD | BPF_K, 2, 0, 0, -4),
    I(BPF_LD | BPF_IMM | BPF_DW, 1, BPF_PSEUDO_MAP_FD, 0, map), I(0, 0, 0, 0, 0),
    I(CALL, 0, 0, 0, BPF_FUNC_map_lookup_elem), I(BPF_JMP | BPF_JEQ | BPF_K, 0, 0, 6, 0),
    I(MOV, 7, 0, 0, 0), I(MOV, 1, 6, 0, 0), I(MOV, 2, 7, 0, 0), I(SET, 3, 0, 0, 0), I(CALL, 0, 0, 0, BPF_FUNC_sk_assign),
    I(MOV, 1, 7, 0, 0), I(CALL, 0, 0, 0, BPF_FUNC_sk_release),
    I(SET, 0, 0, 0, SK_PASS), I(BPF_JMP | BPF_EXIT, 0, 0, 0, 0) };
  int count = sizeof p / sizeof *p, out = count - 2;
  for (int i = 0; i < count; i++) if (BPF_CLASS(p[i].code) == BPF_JMP32 || p[i].code == (BPF_JMP | BPF_JEQ | BPF_K)) p[i].off = out - i - 1;
  static char log[8192];
  union bpf_attr l = { .prog_type = BPF_PROG_TYPE_SK_LOOKUP, .insns = (uintptr_t)p, .insn_cnt = count, .license = (uintptr_t)"GPL", .expected_attach_type = BPF_SK_LOOKUP, .log_buf = (uintptr_t)log, .log_size = sizeof log, .log_level = 1 };
  int prog = bpf(BPF_PROG_LOAD, &l); if (prog < 0) return -1;
  union bpf_attr k = { .link_create = { .prog_fd = prog, .target_fd = open("/proc/self/ns/net", O_RDONLY | O_CLOEXEC), .attach_type = BPF_SK_LOOKUP } };
  return bpf(BPF_LINK_CREATE, &k); /* Held open by the relay process for as long as the guest lives. */
}

/* Adds or removes the route that makes every address local. Without it nothing leaves the guest. */
int net_route(int add) {
  struct { struct nlmsghdr h; struct rtmsg r; struct rtattr oa; int oif; struct rtattr sa; uint32_t src; } q = {
    { sizeof q, add ? RTM_NEWROUTE : RTM_DELROUTE, NLM_F_REQUEST | NLM_F_ACK | (add ? NLM_F_CREATE | NLM_F_REPLACE : 0), 1, 0 },
    { .rtm_family = AF_INET, .rtm_table = RT_TABLE_LOCAL, .rtm_protocol = RTPROT_STATIC, .rtm_scope = RT_SCOPE_HOST, .rtm_type = RTN_LOCAL },
    { 8, RTA_OIF }, if_nametoindex("lo"), { 8, RTA_PREFSRC }, htonl(SELF_IP) };
  int s = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_ROUTE); struct { struct nlmsghdr h; struct nlmsgerr e; char more[256]; } a = { 0 };
  int bad = s < 0 || send(s, &q, sizeof q, 0) < 0 || recv(s, &a, sizeof a, 0) < 0 || a.e.error;
  if (a.e.error) errno = -a.e.error;
  if (s >= 0) close(s);
  return bad ? -1 : 0;
}

/* Turns the spare dummy device into eth0, because programs look for one to learn their address. */
static int name_device(void) {
  int s = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0); struct ifreq r = { .ifr_name = "dummy0" };
  strcpy(r.ifr_newname, "eth0"); if (ioctl(s, SIOCSIFNAME, &r)) return -1;
  int fd = open("/proc/sys/net/ipv6/conf/eth0/disable_ipv6", O_WRONLY | O_CLOEXEC); if (fd >= 0) { if (write(fd, "1", 1)) { } close(fd); }
  r = (struct ifreq){ .ifr_name = "eth0" };
  struct sockaddr_in ip = at_ip(SELF_IP, 0), mask = at_ip(0xffffffffu, 0); /* A wider mask would add a route that beats "every address is local". */
  memcpy(&r.ifr_addr, &ip, sizeof ip); if (ioctl(s, SIOCSIFADDR, &r)) return -1;
  memcpy(&r.ifr_netmask, &mask, sizeof mask); if (ioctl(s, SIOCSIFNETMASK, &r)) return -1;
  r.ifr_flags = IFF_UP | IFF_RUNNING; if (ioctl(s, SIOCSIFFLAGS, &r)) return -1;
  close(s); return 0;
}

const char *net_start(uint8_t *out, uint8_t *in, struct net_link **answer) {
  struct net_link *link = mmap(0, 4096, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  link->drain = eventfd(0, EFD_CLOEXEC); link->drained = eventfd(0, EFD_CLOEXEC); *answer = link;
  int ends[2]; if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, ends)) return "exec sockets";
  door = ends[0]; link->door = ends[1];
  to_host = out; from_host = in;
  int irq = open("/dev/uio1", O_RDWR | O_CLOEXEC); if (irq < 0) return "network device";
  regs = mmap(0, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, irq, 0); if (regs == MAP_FAILED) return "network registers";
  if (name_device()) return "eth0";
  if (net_route(1)) return "route";
  int listener = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0), dns = socket(AF_INET, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  struct sockaddr_in a = at_ip(GATE_IP, 1), d = at_ip(GATE_IP, 53);
  if (bind(listener, (void *)&a, sizeof a) || listen(listener, 1024)) return "relay socket";
  if (bind(dns, (void *)&d, sizeof d)) return "name socket";
  int claim = claim_connections(listener); if (claim < 0) return "connection filter";
  if (!fork()) { close(ends[1]); relay(irq, listener, dns, link); _exit(1); }
  close(door); close(claim); close(listener); close(dns); close(irq); munmap((void *)regs, 4096);
  return 0;
}
